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

"""Generate a small C communication layer (CCL) for one dedicated ECU out of a CAN matrix.

Usage:
    python3 examples/createccl.py <matrix-file> <ECU-Name> [options]

The generator reads the matrix with canmatrix (any supported format), selects the
frames the given ECU transmits and/or receives and renders ``ccl.h`` / ``ccl.c``
from the Jinja2 templates in ``examples/templates/ccl/``.

Generated code properties:
  * no malloc, no floating point requirement (optional, see --no-floating-point)
  * encode and decode with factor/offset, signed signals, Intel and Motorola
    byte order, signal lengths up to 64 bit
  * CAN FD frames (DLC > 8, up to 64 byte)
  * classic multiplexing (multiplexed and simple multiplexed signals)
  * cyclic transmit table with scheduler function ``ccl_cyclic_tx(uint32_t now_ms)``
  * receive dispatch ``processFrame(can_id, data, dlc)`` decoding directly into
    per-frame signal structs
  * optional signal change callbacks (--on-change)

Exit codes:
    0  success
    1  input/validation/generation error (message on stderr)
    2  command line usage error (argparse)

Requirements: canmatrix (``pip install -e .`` from the repository root) and
jinja2 (``pip install jinja2`` or ``pip install -e .[ccl]``).
"""

import argparse
import re
import sys
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import canmatrix.formats

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates" / "ccl"

#: can_id bit marking extended (29 bit) frames, SocketCAN CAN_EFF_FLAG convention
EFF_FLAG = 0x80000000

#: maximum number of decimal places of factor/offset supported in integer mode
MAX_INT_DECIMALS = 9

C_KEYWORDS = frozenset(
    "auto break case char const continue default do double else enum extern "
    "float for goto if inline int long register restrict return short signed "
    "sizeof static struct switch typedef union unsigned void volatile while "
    "bool true false "
    "uint8_t uint16_t uint32_t uint64_t int8_t int16_t int32_t int64_t".split()
)


class CclError(Exception):
    """Collection of validation/generation problems."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("\n".join(self.problems))


@dataclass
class BitRun:
    """Continuous bits of one signal inside one frame byte.

    Physical bits phys_lo .. phys_lo+width-1 of frame byte ``byte`` hold the
    signal value bits value_lo .. value_lo+width-1 (same direction, verified
    against canmatrix core packing).
    """

    byte: int
    phys_lo: int
    value_lo: int
    width: int

    @property
    def mask(self):
        return (1 << self.width) - 1

    @property
    def phys_mask(self):
        return self.mask << self.phys_lo

    @property
    def keep_mask(self):
        return (~self.phys_mask) & 0xFF


@dataclass
class SignalView:
    """Everything the templates need to know about one signal."""

    name: str
    doc_lines: list
    size: int
    is_signed: bool
    is_little_endian: bool
    runs: list
    field_type: str
    is_float: bool = False
    #: None = always active, otherwise list of terms
    #: ({"op": "eq", "value": v} or {"op": "range", "lo": a, "hi": b})
    mux_condition: object = None
    is_multiplexer: bool = False
    # float mode
    factor_c: str = "1.0"
    offset_c: str = "0.0"
    # integer mode (field unit is 1/scale of the physical unit)
    factor_int: int = 1
    offset_int: int = 0
    scale: int = 1
    callback: str = ""
    first_flag: str = ""

    @property
    def mask_int(self):
        """Bit mask covering the whole signal (as int, for C literal formatting)."""
        return (1 << self.size) - 1

    @property
    def sign_int(self):
        """Sign bit of the signal (as int, for C literal formatting)."""
        return 1 << (self.size - 1)


@dataclass
class FrameView:
    """Everything the templates need to know about one frame."""

    name: str
    doc_lines: list
    can_id: int
    can_id_c: str
    extended: bool
    size: int
    is_fd: bool
    cycle_time: int
    signals: list
    mux: object = None
    #: decode order: multiplexer first (if any), then frame order
    decode_sequence: list = field(default_factory=list)
    #: encode order: big endian signals first, then little endian (core parity
    #: for overlapping signals), frame order within each class
    encode_sequence: list = field(default_factory=list)
    #: True if a local mux_raw variable is required
    needs_mux_raw: bool = False


@dataclass
class CclModel:
    """Root object passed to the templates."""

    ecu: str
    source: str
    use_float: bool
    on_change: bool
    rx_frames: list
    tx_frames: list
    cyclic_frames: list
    max_dlc: int
    needs_div_round: bool
    #: unique (frame_name, signal_name, scale) triples for integer mode
    scale_defines: list = field(default_factory=list)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _doxy_lines(text):
    """Normalize a comment to doxygen-safe lines."""
    if not text:
        return []
    lines = []
    for line in str(text).splitlines():
        line = line.replace("*/", "* /").rstrip()
        lines.append(line)
    return lines


def _sanitize(name, used, problems, what):
    """Turn an arbitrary matrix name into a unique C identifier."""
    ident = re.sub(r"[^0-9A-Za-z_]", "_", name)
    if not ident:
        ident = "_"
    if ident[0].isdigit():
        ident = "_" + ident
    if ident in C_KEYWORDS:
        ident = "_" + ident
    if ident in used:
        problems.append(
            "%s name %r collides with another name after C identifier "
            "sanitization (%r)" % (what, name, ident))
    used.add(ident)
    return ident


def _c_double(value):
    """C double literal with round-trip precision."""
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError("non-finite value %r" % (value,))
    text = repr(number)
    if "." not in text and "e" not in text and "E" not in text:
        text += ".0"
    return text


def _to_decimal(value):
    """Decimal representation with the intended decimal value.

    canmatrix stores factors/offsets as Decimal; a Decimal constructed from
    a binary float carries its full binary expansion (Decimal(0.1) is
    0.1000000000000000055511151231257827...). Going through the shortest
    float roundtrip recovers the intended decimal value (0.1). Ints stay
    exact.
    """
    if isinstance(value, int):
        return Decimal(value)
    return Decimal(repr(float(value)))


def _decimals(value):
    """Number of decimal places of a factor/offset value (trailing zeros
    removed, so 1.0 needs 0 and 0.50 needs 1)."""
    dec = _to_decimal(value)
    if not dec.is_finite():
        raise ValueError("non-finite value %r" % (value,))
    dec = dec.normalize()
    exponent = dec.as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def compute_runs(frame, signal):
    """Map signal value bits to physical frame bits.

    Replicates the bit layout of canmatrix core (Frame.signals_to_bytes /
    Frame.bitstring_to_signal_list) exactly; verified against core encode and
    decode for all signals of the test matrices. Returns a list of BitRun.
    """
    size_bytes = frame.size
    entries = []  # (value_bit, byte, bit_in_byte)
    if signal.is_little_endian:
        least = size_bytes * 8 - signal.start_bit
        most = least - signal.size
        for j in range(signal.size):
            index = most + j
            chunk, bit_in_chunk = divmod(index, 8)
            entries.append((signal.size - 1 - j,
                            (size_bytes - 1) - chunk,
                            7 - bit_in_chunk))
    else:
        for j in range(signal.size):
            index = signal.start_bit + j
            byte, bit_in_byte = divmod(index, 8)
            entries.append((signal.size - 1 - j, byte, 7 - bit_in_byte))

    runs = []
    by_byte = {}
    for value_bit, byte, bit in entries:
        by_byte.setdefault(byte, []).append((bit, value_bit))
    for byte, items in by_byte.items():
        items.sort()
        start = 0
        for index in range(1, len(items) + 1):
            if (index == len(items)
                    or items[index][0] != items[index - 1][0] + 1
                    or items[index][1] != items[index - 1][1] + 1):
                chunk = items[start:index]
                runs.append(BitRun(
                    byte=byte,
                    phys_lo=min(b for b, _ in chunk),
                    value_lo=min(v for _, v in chunk),
                    width=len(chunk)))
                start = index
    runs.sort(key=lambda run: (run.byte, run.phys_lo))
    return runs, entries


# ---------------------------------------------------------------------------
# model building
# ---------------------------------------------------------------------------

def _multiplex_info(frame, problems):
    """Classify the multiplexing of a frame.

    Returns (muxer, condition_per_signal) where condition_per_signal maps
    signal -> None (always active) or a list of condition terms.
    Raises nothing; appends problems for unsupported multiplexing.
    """
    muxers = [s for s in frame.signals if s.is_multiplexer]
    conditions = {}

    if frame.is_complex_multiplexed or len(muxers) > 1:
        problems.append(
            "frame %r: complex/extended multiplexing (multiple multiplexers "
            "or is_complex_multiplexed) is not supported" % frame.name)
        return None, conditions
    if not muxers:
        for sig in frame.signals:
            if sig.mux_val is not None or sig.get_multiplexer_conditions():
                problems.append(
                    "frame %r: signal %r is multiplexed but the frame has no "
                    "multiplexer signal" % (frame.name, sig.name))
        return None, conditions

    muxer = muxers[0]
    if muxer.mux_val is not None or muxer.get_multiplexer_conditions():
        problems.append(
            "frame %r: nested multiplexers (multiplexer %r itself is "
            "multiplexed) are not supported" % (frame.name, muxer.name))
        return muxer, conditions

    for sig in frame.signals:
        if sig is muxer:
            continue
        conds = sig.get_multiplexer_conditions()
        if not conds:
            if sig.mux_val is not None:
                conditions[sig] = [{"op": "eq", "value": int(sig.mux_val)}]
            else:
                conditions[sig] = None
            continue
        if len(conds) != 1 or conds[0].parent != muxer.name:
            problems.append(
                "frame %r: signal %r has unsupported multiplexer conditions "
                "(multiple parents or parent other than %r)"
                % (frame.name, sig.name, muxer.name))
            continue
        terms = []
        for lo, hi in conds[0].value_ranges:
            if lo == hi:
                terms.append({"op": "eq", "value": int(lo)})
            else:
                terms.append({"op": "range", "lo": int(lo), "hi": int(hi)})
        conditions[sig] = terms
    return muxer, conditions


def _may_be_simultaneous(cond_a, cond_b):
    """Conservative check whether two mux conditions can be active at once."""
    if cond_a is None or cond_b is None:
        return True
    values_a = {t["value"] for t in cond_a if t["op"] == "eq"}
    values_b = {t["value"] for t in cond_b if t["op"] == "eq"}
    if any(t["op"] == "range" for t in cond_a + cond_b):
        return True
    return bool(values_a & values_b)


def _check_overlaps(frame, signals, conditions, warnings):
    """Warn about bit overlaps between simultaneously active signals.

    Overlaps are tolerated (canmatrix core keeps legacy simple-mux packing and
    gives little endian signals priority); the generated encoder reproduces
    that semantics. Users should still know about them.
    """
    bit_sets = {}
    for sig in signals:
        _, entries = compute_runs(frame, sig)
        bit_sets[sig] = {(byte, bit) for _, byte, bit in entries}
    for i, sig_a in enumerate(signals):
        for sig_b in signals[i + 1:]:
            if sig_a.is_multiplexer or sig_b.is_multiplexer:
                continue
            if not _may_be_simultaneous(conditions.get(sig_a),
                                        conditions.get(sig_b)):
                continue
            overlap = bit_sets[sig_a] & bit_sets[sig_b]
            if overlap:
                warnings.append(
                    "frame %r: signals %r and %r overlap on %d bit(s); "
                    "encode order follows canmatrix core semantics "
                    "(little endian wins)"
                    % (frame.name, sig_a.name, sig_b.name, len(overlap)))


def _build_signal_view(frame, signal, c_name, model_use_float, problems):
    """Create the SignalView for one signal, validating size and scaling."""
    prefix = "frame %r signal %r" % (frame.name, signal.name)

    if signal.is_ascii:
        problems.append("%s: ASCII signals are not supported" % prefix)
    if signal.is_float:
        if signal.size not in (32, 64):
            problems.append(
                "%s: float (IEEE 754) signal with unsupported size %d "
                "(allowed: 32/64 bit)" % (prefix, signal.size))
        if not model_use_float:
            problems.append(
                "%s: float (IEEE 754) signals are not supported in "
                "--no-floating-point mode" % prefix)
    elif signal.size <= 0 or signal.size > 64:
        problems.append("%s: unsupported signal size %d (allowed: 1..64 bit)"
                        % (prefix, signal.size))

    runs, entries = compute_runs(frame, signal)
    for _, byte, _ in entries:
        if byte < 0 or byte >= frame.size:
            problems.append(
                "%s: signal bits lie outside the frame (%d byte)"
                % (prefix, frame.size))
            break

    view = SignalView(
        name=c_name,
        doc_lines=[],
        size=int(signal.size),
        is_signed=bool(signal.is_signed) and not signal.is_float,
        is_little_endian=bool(signal.is_little_endian),
        runs=runs,
        field_type="double" if model_use_float else "int64_t",
        is_float=bool(signal.is_float),
        is_multiplexer=bool(signal.is_multiplexer),
    )

    # scaling
    try:
        if model_use_float or signal.is_float:
            view.factor_c = _c_double(signal.factor)
            view.offset_c = _c_double(signal.offset)
        if not model_use_float and not signal.is_float:
            decimals = max(_decimals(signal.factor), _decimals(signal.offset))
            if decimals > MAX_INT_DECIMALS:
                problems.append(
                    "%s: factor/offset need %d decimal places, integer mode "
                    "supports at most %d (--no-floating-point)"
                    % (prefix, decimals, MAX_INT_DECIMALS))
            scale = 10 ** min(decimals, MAX_INT_DECIMALS)
            view.scale = scale
            view.factor_int = int(_to_decimal(signal.factor) * scale)
            view.offset_int = int(_to_decimal(signal.offset) * scale)
            if view.factor_int == 0:
                problems.append("%s: factor rounds to 0 in integer mode" % prefix)
            raw_min, raw_max = signal.calculate_raw_range()
            ends = (int(raw_min) * view.factor_int + view.offset_int,
                    int(raw_max) * view.factor_int + view.offset_int)
            if min(ends) < -(2 ** 63) or max(ends) > 2 ** 63 - 1:
                problems.append(
                    "%s: integer mode scaling overflows int64 "
                    "(raw range %s..%s, factor %d, offset %d)"
                    % (prefix, raw_min, raw_max, view.factor_int, view.offset_int))
    except ValueError as error:
        problems.append("%s: %s" % (prefix, error))

    # documentation
    view.doc_lines = _doxy_lines(signal.comment)
    if signal.unit:
        view.doc_lines.append("Unit: %s" % signal.unit)
    if not model_use_float:
        view.doc_lines.append(
            "Integer mode: field value = physical value * %d" % view.scale)
    return view


def _build_frame_view(frame, direction, ecu, use_float, on_change,
                      c_name, sig_names, problems, warnings):
    """Create the FrameView for one frame in one direction ('rx' or 'tx')."""
    if frame.is_pdu_container:
        problems.append("frame %r: PDU containers are not supported" % frame.name)
    if frame.size <= 0:
        problems.append("frame %r: invalid frame size %d" % (frame.name, frame.size))
    if not frame.is_fd and frame.size > 8:
        problems.append(
            "frame %r: classic CAN frame with size %d > 8 byte "
            "(set is_fd for CAN FD)" % (frame.name, frame.size))
    if frame.is_fd and frame.size > 64:
        problems.append(
            "frame %r: CAN FD frame with size %d > 64 byte" % (frame.name, frame.size))
    if frame.is_fd and frame.size not in (list(range(0, 9)) + [12, 16, 20, 24, 32, 48, 64]):
        warnings.append(
            "frame %r: CAN FD size %d is not a valid DLC length "
            "(use frame.fit_dlc())" % (frame.name, frame.size))
    if not frame.signals:
        warnings.append("frame %r: frame has no signals (generated with a "
                        "dummy field)" % frame.name)

    # signal selection
    if direction == "rx":
        selected = [s for s in frame.signals if ecu in s.receivers]
        if not selected:
            selected = list(frame.signals)
    else:
        selected = list(frame.signals)

    muxer, conditions = _multiplex_info(frame, problems)
    if muxer is not None and muxer.is_float:
        problems.append(
            "frame %r: multiplexer signal %r must not be a float signal"
            % (frame.name, muxer.name))

    # the multiplexer signal is required for dispatch whenever any selected
    # signal is multiplexed, even if the receiver filter excluded it
    if (direction == "rx" and muxer is not None and muxer not in selected
            and any(conditions.get(s) for s in selected)):
        selected = [s for s in frame.signals
                    if s in selected or s is muxer]

    _check_overlaps(frame, selected, conditions, warnings)

    views = {}
    for sig in selected:
        view = _build_signal_view(frame, sig, sig_names[id(sig)], use_float, problems)
        view.mux_condition = conditions.get(sig)
        if on_change and direction == "rx":
            view.callback = "CCL_ON_CHANGE_%s_%s" % (c_name, sig_names[id(sig)])
            view.first_flag = "ccl_first_%s_%s" % (c_name, sig_names[id(sig)])
        views[sig] = view

    # documentation
    doc_lines = _doxy_lines(frame.comment)
    id_text = "0x%X" % frame.arbitration_id.id
    info = "CAN ID %s%s, DLC %d%s" % (
        id_text, " (extended)" if frame.arbitration_id.extended else "",
        frame.size, " (CAN FD)" if frame.is_fd else "")
    if frame.cycle_time:
        info += ", cycle time %d ms" % frame.cycle_time
    doc_lines.append(info)
    for sig in selected:
        view = views[sig]
        if view.is_multiplexer:
            view.doc_lines.append("Multiplexer switch of this frame")
        elif view.mux_condition:
            terms = []
            for term in view.mux_condition:
                if term["op"] == "eq":
                    terms.append("%s == %d" % (muxer.name, term["value"]))
                else:
                    terms.append("%d <= %s <= %d" % (term["lo"], muxer.name, term["hi"]))
            view.doc_lines.append("Active when " + " or ".join(terms))

    can_id = frame.arbitration_id.id
    if frame.arbitration_id.extended:
        can_id |= EFF_FLAG

    view = FrameView(
        name=c_name,
        doc_lines=doc_lines,
        can_id=can_id,
        can_id_c="0x%Xu" % can_id,
        extended=bool(frame.arbitration_id.extended),
        size=int(frame.size),
        is_fd=bool(frame.is_fd),
        cycle_time=int(frame.cycle_time or 0),
        signals=[views[s] for s in selected],
        mux=views.get(muxer) if muxer is not None else None,
    )

    # decode order: multiplexer first, then frame order
    decode_sequence = []
    if view.mux is not None:
        decode_sequence.append(view.mux)
    decode_sequence.extend(v for s, v in views.items() if v is not view.mux)
    view.decode_sequence = decode_sequence

    # encode order: big endian first (core parity for overlaps)
    ordered = sorted(views.items(),
                     key=lambda item: (item[1].is_little_endian,
                                       selected.index(item[0])))
    view.encode_sequence = [v for _, v in ordered]

    view.needs_mux_raw = (view.mux is not None
                          and any(v.mux_condition for v in views.values()
                                  if v is not view.mux))
    return view


def build_model(db, ecu, source, use_float=True, on_change=False):
    """Build the template model for one ECU out of a canmatrix matrix.

    Raises CclError with all detected problems.
    """
    problems = []
    warnings = []

    known_ecus = set()
    for ecu_obj in getattr(db, "ecus", []):
        known_ecus.add(getattr(ecu_obj, "name", ecu_obj))
    for frame in db.frames:
        known_ecus.update(frame.transmitters)
        known_ecus.update(frame.receivers)
        for sig in frame.signals:
            known_ecus.update(sig.receivers)
    if ecu not in known_ecus:
        problems.append("ECU %r not found in matrix (known ECUs: %s)"
                        % (ecu, ", ".join(sorted(map(str, known_ecus))) or "none"))

    rx_frames = []
    tx_frames = []

    # sanitize all names once, so both directions of a frame agree and
    # collisions are reported only once
    used_frame_names = set()
    frame_names = {}
    sig_names = {}
    for frame in db.frames:
        frame_names[id(frame)] = _sanitize(
            frame.name, used_frame_names, problems, "frame")
        used_signal_names = set()
        sig_names[id(frame)] = {}
        for sig in frame.signals:
            sig_names[id(frame)][id(sig)] = _sanitize(
                sig.name, used_signal_names, problems,
                "signal in frame %r" % frame.name)

    for frame in db.frames:
        is_rx = (ecu in frame.receivers
                 or any(ecu in s.receivers for s in frame.signals))
        is_tx = ecu in frame.transmitters
        if is_rx:
            rx_frames.append(_build_frame_view(
                frame, "rx", ecu, use_float, on_change,
                frame_names[id(frame)], sig_names[id(frame)],
                problems, warnings))
        if is_tx:
            tx_frames.append(_build_frame_view(
                frame, "tx", ecu, use_float, on_change,
                frame_names[id(frame)], sig_names[id(frame)],
                problems, warnings))

    if not problems and not rx_frames and not tx_frames:
        problems.append("no frames found for ECU %r" % ecu)

    all_frames = rx_frames + tx_frames
    scale_defines = []
    seen_scales = set()
    for frame_view in all_frames:
        for sig_view in frame_view.signals:
            key = (frame_view.name, sig_view.name)
            if key not in seen_scales:
                seen_scales.add(key)
                scale_defines.append((frame_view.name, sig_view.name,
                                      sig_view.scale))
    model = CclModel(
        ecu=ecu,
        source=source,
        use_float=use_float,
        on_change=on_change,
        rx_frames=rx_frames,
        tx_frames=tx_frames,
        cyclic_frames=[f for f in tx_frames if f.cycle_time > 0],
        max_dlc=max((f.size for f in all_frames), default=8),
        needs_div_round=(not use_float
                         and any(f.signals for f in tx_frames)),
        scale_defines=scale_defines,
    )
    if problems:
        raise CclError(problems)
    for warning in warnings:
        print("createccl: warning: %s" % warning, file=sys.stderr)
    return model


# ---------------------------------------------------------------------------
# rendering and file generation
# ---------------------------------------------------------------------------

def render(model, template_dir=TEMPLATE_DIR):
    """Render the model to (header_text, source_text) via Jinja2 templates."""
    try:
        from jinja2 import Environment, FileSystemLoader, StrictUndefined
    except ImportError:
        raise CclError(
            ["jinja2 is required to render the CCL templates "
             "(pip install jinja2 or pip install -e .[ccl])"])
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    header = env.get_template("ccl.h.j2").render(model=model)
    source = env.get_template("ccl.c.j2").render(model=model)
    return header, source


def generate(matrix_path, ecu, out_dir=".", use_float=True, on_change=False):
    """Generate ccl.h/ccl.c for ``ecu`` from ``matrix_path`` into ``out_dir``.

    Returns (header_path, source_path). Raises CclError on any problem.
    """
    matrix_path = Path(matrix_path)
    if not matrix_path.is_file():
        raise CclError(["matrix file not found: %s" % matrix_path])
    try:
        databases = canmatrix.formats.loadp(str(matrix_path))
    except Exception as error:
        raise CclError(["failed to load matrix %s: %s" % (matrix_path, error)])
    if not databases:
        raise CclError(["no matrix found in %s" % matrix_path])
    if len(databases) > 1:
        print("createccl: warning: file contains %d matrices, using the first "
              "one" % len(databases), file=sys.stderr)
    db = next(iter(databases.values()))
    if not db.frames:
        raise CclError(["matrix %s contains no frames" % matrix_path])

    model = build_model(db, ecu, matrix_path.name,
                        use_float=use_float, on_change=on_change)
    header, source = render(model)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    header_path = out_dir / "ccl.h"
    source_path = out_dir / "ccl.c"
    header_path.write_text(header, encoding="utf-8")
    source_path.write_text(source, encoding="utf-8")
    return header_path, source_path


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="createccl.py",
        description="Generate a C communication layer (ccl.h/ccl.c) for one "
                    "dedicated ECU out of a CAN matrix.",
        epilog="Exit codes: 0 success, 1 input/validation error, "
               "2 usage error.")
    parser.add_argument("matrix", help="CAN matrix file (any format canmatrix supports)")
    parser.add_argument("ecu", help="name of the ECU to generate the CCL for")
    parser.add_argument("-o", "--output-dir", default=".",
                        help="output directory for ccl.h/ccl.c (default: current directory)")
    parser.add_argument("--no-floating-point", action="store_true",
                        help="integer scaling instead of double: struct fields become "
                             "int64_t with per-signal scale CCL_SCALE_<Frame>_<Signal> "
                             "(field = physical * scale)")
    parser.add_argument("--on-change", action="store_true",
                        help="generate CCL_ON_CHANGE_<Frame>_<Signal> callbacks for "
                             "received signals (application must implement them)")
    args = parser.parse_args(argv)

    try:
        header_path, source_path = generate(
            args.matrix, args.ecu, out_dir=args.output_dir,
            use_float=not args.no_floating_point, on_change=args.on_change)
    except CclError as error:
        for problem in error.problems:
            print("createccl: error: %s" % problem, file=sys.stderr)
        return 1
    except OSError as error:
        print("createccl: error: %s" % error, file=sys.stderr)
        return 1

    print("generated %s and %s for ECU %r" % (header_path, source_path, args.ecu))
    return 0


if __name__ == "__main__":
    sys.exit(main())
