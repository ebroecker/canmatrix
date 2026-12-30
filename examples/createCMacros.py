#!/usr/bin/env python3
# Copyright (c) 2016, Eduard Broecker
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without modification, are permitted provided that
# the following conditions are met:
#
#    Redistributions of source code must retain the above copyright notice, this list of conditions and the
#    following disclaimer.
#    Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the
#    following disclaimer in the documentation and/or other materials provided with the distribution.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED
# WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A
# PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY
# DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO,
# PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
# CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR
# OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH
# DAMAGE.

"""Generate stateless C signal access macros out of a CAN matrix.

Usage:
    python3 examples/createCMacros.py <matrix-file> <out.h> [options]

The generator reads the matrix with canmatrix (any supported format),
selects frames (all, or filtered by --frame / --ecu) and renders a single
header with per-signal macros from the Jinja2 template in
``examples/templates/cmacros/``:

  * ``CM_GET_<Frame>_<Signal>(data)`` - decode a physical value from a
    payload buffer
  * ``CM_STORE_<Frame>_<Signal>(data, value)`` - encode a physical value
    into a payload buffer, preserving the surrounding bits (keep masks)

Generated code properties:
  * no state, no malloc, no function calls - pure compile-time macros
  * factor/offset scaling, signed signals, Intel and Motorola byte order,
    signal lengths up to 64 bit, CAN FD frames (up to 64 byte)
  * optional integer scaling (--no-floating-point) with int64 values
    holding physical value * CM_SCALE_<Frame>_<Signal>
  * IEEE 754 float signals (32/64 bit) in the default float mode

Limitations (rejected with a clear error):
  * multiplexed frames (macros are stateless, mux conditions cannot be
    checked - use the CCL generator ``createccl.py`` for those)
  * float signals in --no-floating-point mode, PDU containers, ASCII
    signals

WARNING for users of the generated header: the macros evaluate their
arguments multiple times; never pass expressions with side effects.

Exit codes:
    0  success
    1  input/validation/generation error (message on stderr)
    2  command line usage error (argparse)

Requirements: canmatrix (``pip install -e .`` from the repository root) and
jinja2 (``pip install jinja2`` or ``pip install -e .[ccl]``).
"""

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

import canmatrix.formats
from canmatrix.ArbitrationId import ArbitrationId

# shared helpers (bit layout, sanitizing, scaling, validation) live next to
# this script; add its directory so the import works both when run as a
# script and when loaded as a module (e.g. by the tests)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _codegen_common as common

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates" / "cmacros"

#: can_id bit marking extended (29 bit) frames, SocketCAN CAN_EFF_FLAG convention
EFF_FLAG = 0x80000000

CmacrosError = common.CodegenError

# backwards-compatible alias for tests and users of the old module
compute_runs = common.compute_runs


@dataclass
class MacroSignalView:
    """Everything the template needs to know about one signal."""

    name: str
    doc_lines: list
    size: int
    is_signed: bool
    is_float: bool
    runs: list
    # float mode
    factor_c: str = "1.0"
    offset_c: str = "0.0"
    # integer mode (macro value unit is 1/scale of the physical unit)
    factor_int: int = 1
    offset_int: int = 0
    scale: int = 1

    @property
    def mask_int(self):
        """Bit mask covering the whole signal (as int, for C literal formatting)."""
        return (1 << self.size) - 1

    @property
    def sign_int(self):
        """Sign bit of the signal (as int, for C literal formatting)."""
        return 1 << (self.size - 1)


@dataclass
class MacroFrameView:
    """Everything the template needs to know about one frame."""

    name: str
    doc_lines: list
    can_id: int
    extended: bool
    size: int
    is_fd: bool
    signals: list


@dataclass
class CmacrosModel:
    """Root object passed to the template."""

    source: str
    use_float: bool
    frames: list
    needs_div_round: bool
    has_float32: bool = False
    has_float64: bool = False
    #: unique (frame_name, signal_name, scale) triples for integer mode
    scale_defines: list = field(default_factory=list)

    @property
    def has_float_signals(self):
        return self.has_float32 or self.has_float64


# ---------------------------------------------------------------------------
# model building
# ---------------------------------------------------------------------------

def _frame_is_multiplexed(frame):
    """True if the frame uses any form of multiplexing."""
    if frame.is_complex_multiplexed:
        return True
    for sig in frame.signals:
        if (sig.is_multiplexer or sig.mux_val is not None
                or sig.get_multiplexer_conditions()):
            return True
    return False


def _build_signal_view(frame, signal, c_name, use_float, problems):
    """Create the MacroSignalView for one signal, validating size and scaling."""
    prefix = "frame %r signal %r" % (frame.name, signal.name)

    common.validate_signal(signal, use_float, problems, prefix)

    runs, entries = common.compute_runs(frame, signal)
    for _, byte, _ in entries:
        if byte < 0 or byte >= frame.size:
            problems.append(
                "%s: signal bits lie outside the frame (%d byte)"
                % (prefix, frame.size))
            break

    scaling = common.compute_scaling(signal, use_float, problems, prefix)

    view = MacroSignalView(
        name=c_name,
        doc_lines=[],
        size=int(signal.size),
        is_signed=bool(signal.is_signed) and not signal.is_float,
        is_float=bool(signal.is_float),
        runs=runs,
        factor_c=scaling.factor_c,
        offset_c=scaling.offset_c,
        factor_int=scaling.factor_int,
        offset_int=scaling.offset_int,
        scale=scaling.scale,
    )

    # documentation
    view.doc_lines = common.doxy_lines(signal.comment)
    if signal.unit:
        view.doc_lines.append("Unit: %s" % signal.unit)
    if not use_float and not signal.is_float:
        view.doc_lines.append(
            "Integer mode: macro value = physical value * %d" % view.scale)
    return view


def _build_frame_view(frame, c_name, sig_names, use_float, problems, warnings):
    """Create the MacroFrameView for one frame."""
    common.validate_frame(frame, problems, warnings)

    if _frame_is_multiplexed(frame):
        problems.append(
            "frame %r: multiplexed frames are not supported by the macro "
            "generator (macros are stateless, mux conditions cannot be "
            "checked); use the CCL generator (examples/createccl.py) "
            "instead" % frame.name)

    if not frame.signals:
        warnings.append("frame %r: frame has no signals, no macros "
                        "generated" % frame.name)

    signals = []
    for sig in frame.signals:
        signals.append(_build_signal_view(
            frame, sig, sig_names[id(sig)], use_float, problems))

    # documentation
    doc_lines = common.doxy_lines(frame.comment)
    id_text = "0x%X" % frame.arbitration_id.id
    info = "CAN ID %s%s, DLC %d%s" % (
        id_text, " (extended)" if frame.arbitration_id.extended else "",
        frame.size, " (CAN FD)" if frame.is_fd else "")
    doc_lines.append(info)

    can_id = frame.arbitration_id.id
    if frame.arbitration_id.extended:
        can_id |= EFF_FLAG

    return MacroFrameView(
        name=c_name,
        doc_lines=doc_lines,
        can_id=can_id,
        extended=bool(frame.arbitration_id.extended),
        size=int(frame.size),
        is_fd=bool(frame.is_fd),
        signals=signals,
    )


def _known_ecus(db):
    """All ECU names referenced anywhere in the matrix."""
    known = set()
    for ecu_obj in getattr(db, "ecus", []):
        known.add(getattr(ecu_obj, "name", ecu_obj))
    for frame in db.frames:
        known.update(frame.transmitters)
        known.update(frame.receivers)
        for sig in frame.signals:
            known.update(sig.receivers)
    return known


def _select_frames(db, frame_filters, ecu_filters, problems):
    """Apply the --frame / --ecu filters; returns the selected frames."""
    if frame_filters is not None:
        selected = []
        for token in frame_filters:
            frame = db.frame_by_name(token)
            if frame is None:
                try:
                    frame = db.frame_by_id(ArbitrationId(int(token, 0)))
                except ValueError:
                    frame = None
            if frame is None:
                problems.append("frame %r not found in matrix" % token)
            elif frame not in selected:
                selected.append(frame)
        return selected

    if ecu_filters is not None:
        known = _known_ecus(db)
        for ecu in ecu_filters:
            if ecu not in known:
                problems.append(
                    "ECU %r not found in matrix (known ECUs: %s)"
                    % (ecu, ", ".join(sorted(map(str, known))) or "none"))
        wanted = set(ecu_filters)
        selected = []
        for frame in db.frames:
            participants = set(frame.transmitters) | set(frame.receivers)
            for sig in frame.signals:
                participants.update(sig.receivers)
            if participants & wanted:
                selected.append(frame)
        return selected

    return list(db.frames)


def build_model(db, source, use_float=True, frame_filters=None,
                ecu_filters=None):
    """Build the template model out of a canmatrix matrix.

    Raises CmacrosError with all detected problems.
    """
    problems = []
    warnings = []

    selected = _select_frames(db, frame_filters, ecu_filters, problems)
    if not problems and not selected:
        problems.append("no frames selected")

    # sanitize names once; collisions are reported only once
    used_frame_names = set()
    frame_names = {}
    sig_names = {}
    for frame in selected:
        frame_names[id(frame)] = common.sanitize_identifier(
            frame.name, used_frame_names, problems, "frame")
        used_signal_names = set()
        sig_names[id(frame)] = {}
        for sig in frame.signals:
            sig_names[id(frame)][id(sig)] = common.sanitize_identifier(
                sig.name, used_signal_names, problems,
                "signal in frame %r" % frame.name)

    # macro names are global in the generated header: check the combined
    # <frame>_<signal> names for collisions across frames
    used_macro_names = set()
    for frame in selected:
        for sig in frame.signals:
            for kind in ("CM_GET", "CM_STORE"):
                macro = "%s_%s_%s" % (kind, frame_names[id(frame)],
                                       sig_names[id(frame)][id(sig)])
                if macro in used_macro_names:
                    problems.append(
                        "macro name %r collides with another macro after C "
                        "identifier sanitization" % macro)
                used_macro_names.add(macro)

    frames = []
    for frame in selected:
        frames.append(_build_frame_view(
            frame, frame_names[id(frame)], sig_names[id(frame)],
            use_float, problems, warnings))

    scale_defines = []
    seen_scales = set()
    has_float32 = False
    has_float64 = False
    signal_count = 0
    for frame_view in frames:
        for sig_view in frame_view.signals:
            signal_count += 1
            if sig_view.is_float:
                if sig_view.size == 32:
                    has_float32 = True
                else:
                    has_float64 = True
            key = (frame_view.name, sig_view.name)
            if key not in seen_scales:
                seen_scales.add(key)
                scale_defines.append((frame_view.name, sig_view.name,
                                      sig_view.scale))

    model = CmacrosModel(
        source=source,
        use_float=use_float,
        frames=frames,
        needs_div_round=(not use_float and signal_count > 0),
        has_float32=has_float32 and use_float,
        has_float64=has_float64 and use_float,
        scale_defines=scale_defines,
    )
    if problems:
        raise CmacrosError(problems)
    for warning in warnings:
        print("createCMacros: warning: %s" % warning, file=sys.stderr)
    return model


# ---------------------------------------------------------------------------
# rendering and file generation
# ---------------------------------------------------------------------------

def render(model, template_dir=TEMPLATE_DIR):
    """Render the model to the header text via the Jinja2 template."""
    env = common.jinja_env(template_dir, "the cmacros template")
    return env.get_template("cmacros.h.j2").render(model=model)


def generate(matrix_path, output_path, use_float=True, frame_filters=None,
             ecu_filters=None):
    """Generate the macro header from ``matrix_path`` into ``output_path``.

    Returns the output path. Raises CmacrosError on any problem.
    """
    matrix_path = Path(matrix_path)
    if not matrix_path.is_file():
        raise CmacrosError(["matrix file not found: %s" % matrix_path])
    try:
        databases = canmatrix.formats.loadp(str(matrix_path))
    except Exception as error:
        raise CmacrosError(["failed to load matrix %s: %s" % (matrix_path, error)])
    if not databases:
        raise CmacrosError(["no matrix found in %s" % matrix_path])
    if len(databases) > 1:
        print("createCMacros: warning: file contains %d matrices, using the "
              "first one" % len(databases), file=sys.stderr)
    db = next(iter(databases.values()))
    if not db.frames:
        raise CmacrosError(["matrix %s contains no frames" % matrix_path])

    model = build_model(db, matrix_path.name, use_float=use_float,
                        frame_filters=frame_filters, ecu_filters=ecu_filters)
    header = render(model)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(header, encoding="utf-8")
    return output_path


def _comma_list(text):
    """Split a comma-separated option value into a list of tokens."""
    if text is None:
        return None
    return [token.strip() for token in text.split(",") if token.strip()]


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="createCMacros.py",
        description="Generate stateless C signal access macros "
                    "(CM_GET_/CM_STORE_) out of a CAN matrix.",
        epilog="Exit codes: 0 success, 1 input/validation error, "
               "2 usage error.")
    parser.add_argument("matrix",
                        help="CAN matrix file (any format canmatrix supports)")
    parser.add_argument("output", nargs="?",
                        help="target header file")
    parser.add_argument("-o", "--output", dest="output_opt",
                        help="target header file (alternative to the "
                             "positional argument)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--frame",
                       help="comma-separated list of frame names (or CAN IDs) "
                            "to generate macros for (default: all frames)")
    group.add_argument("--ecu",
                       help="comma-separated list of ECU names; frames the "
                            "ECUs transmit or receive are selected")
    parser.add_argument("--no-floating-point", action="store_true",
                        help="integer scaling instead of double: macro values "
                             "become int64_t holding physical value * "
                             "CM_SCALE_<Frame>_<Signal>")
    args = parser.parse_args(argv)

    if args.output and args.output_opt:
        parser.error("give the output file either positionally or via "
                     "--output, not both")
    output = args.output_opt or args.output
    if not output:
        parser.error("missing output header file")

    try:
        out_path = generate(
            args.matrix, output,
            use_float=not args.no_floating_point,
            frame_filters=_comma_list(args.frame),
            ecu_filters=_comma_list(args.ecu))
    except CmacrosError as error:
        for problem in error.problems:
            print("createCMacros: error: %s" % problem, file=sys.stderr)
        return 1
    except OSError as error:
        print("createCMacros: error: %s" % error, file=sys.stderr)
        return 1

    print("generated %s" % out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
