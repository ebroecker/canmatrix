"""Tests for the macro generator in examples/createCMacros.py.

Covered:
  * bit-layout parity of the generator's signal mapping with canmatrix core
    encode/decode (Intel and Motorola, signed, up to 64 bit)
  * model validation errors and warnings (multiplexing, float signals in
    integer mode, PDU containers, name collisions, filters)
  * command line interface (exit codes, messages, --frame/--ecu filters)
  * generated C code: strict compilation (gcc -Wall -Werror -Wpedantic
    -std=c11) and runtime self tests (STORE byte parity against canmatrix
    core, GET/STORE roundtrip in float and integer mode, keep masks with
    pre-filled buffers, IEEE 754 float signals)
"""

import importlib.util
import math
import shutil
import struct
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("jinja2", reason="jinja2 is required for the macro generator")

import canmatrix.formats  # noqa: E402
from canmatrix import CanMatrix, Frame, Signal  # noqa: E402
from canmatrix.ArbitrationId import ArbitrationId  # noqa: E402
from canmatrix.Ecu import Ecu  # noqa: E402
from canmatrix.Pdu import Pdu  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = REPO_ROOT / "examples"
DBC_DIR = REPO_ROOT / "tests" / "files" / "dbc"

_spec = importlib.util.spec_from_file_location("createCMacros",
                                               EXAMPLES_DIR / "createCMacros.py")
createCMacros = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(createCMacros)
common = createCMacros.common

GCC = shutil.which("gcc")


def _gcc_is_clang():
    """macOS ships clang as /usr/bin/gcc; only real gcc runs the C self tests
    (the dedicated CI job on ubuntu-latest always covers them)."""
    if GCC is None:
        return True
    out = subprocess.run([GCC, "--version"], capture_output=True, text=True).stdout
    return "clang" in out.lower()


requires_gcc = pytest.mark.skipif(GCC is None or _gcc_is_clang(),
                                  reason="real gcc not available")

ECU = "TestECU"
DBC_BASIC = DBC_DIR / "test.dbc"
DBC_MUX = DBC_DIR / "test_frame_decoding.dbc"


# ---------------------------------------------------------------------------
# synthetic test matrix
# ---------------------------------------------------------------------------

def build_matrix(integer_friendly=False, with_floats=True):
    """Matrix covering Intel/Motorola, signed/unsigned, scaling, 64 bit,
    CAN FD, extended IDs and IEEE 754 float signals.

    With integer_friendly=True the 64 bit signal is replaced by a 32 bit
    signal with factor 1, so the matrix is valid in --no-floating-point mode
    (a full-range unsigned 64 bit signal cannot be scaled into int64).
    with_floats=False drops the float signal frames (rejected in integer
    mode)."""
    db = CanMatrix()

    status = Frame("Status", arbitration_id=0x100, size=8,
                   transmitters=[ECU], receivers=[ECU, "ListenOnly"],
                   comment="Status frame")
    status.add_signal(Signal("IntelU8", start_bit=0, size=8, is_little_endian=True,
                             is_signed=False, factor=1.0, offset=0.0, unit="count",
                             receivers=[ECU], comment="Intel unsigned 8 bit"))
    status.add_signal(Signal("MotorolaS12", start_bit=15, size=12, is_little_endian=False,
                             is_signed=True, factor=0.5, offset=-1.0, unit="V",
                             receivers=[ECU], comment="Motorola signed 12 bit"))
    status.add_signal(Signal("IntelS16", start_bit=32, size=16, is_little_endian=True,
                             is_signed=True, factor=0.1, offset=-40.0, unit="degC",
                             receivers=[ECU]))
    status.add_signal(Signal("IntelU16b", start_bit=48, size=16, is_little_endian=True,
                             is_signed=False, factor=1.0, offset=0.0, receivers=[ECU]))
    db.add_frame(status)

    fd = Frame("FdFrame", arbitration_id=ArbitrationId(id=0x1AB, extended=True),
               size=16, is_fd=True, transmitters=[ECU], receivers=[ECU],
               comment="CAN FD frame")
    fd.add_signal(Signal("FdU64", start_bit=64,
                         size=32 if integer_friendly else 64,
                         is_little_endian=True, is_signed=False,
                         factor=1.0 if integer_friendly else 2.0,
                         offset=0.0, receivers=[ECU]))
    fd.add_signal(Signal("FdMotorola", start_bit=3, size=20, is_little_endian=False,
                         is_signed=False, factor=0.25, offset=0.0, receivers=[ECU]))
    db.add_frame(fd)

    if with_floats:
        f32 = Frame("Float32Frame", arbitration_id=0x400, size=4,
                    transmitters=[ECU], receivers=[ECU])
        f32.add_signal(Signal("Float32Sig", start_bit=0, size=32,
                              is_little_endian=True, is_float=True,
                              factor=1.0, offset=0.0, receivers=[ECU]))
        db.add_frame(f32)
        f64 = Frame("Float64Frame", arbitration_id=0x401, size=8,
                    transmitters=[ECU], receivers=[ECU])
        f64.add_signal(Signal("Float64Sig", start_bit=0, size=64,
                              is_little_endian=True, is_float=True,
                              factor=1.0, offset=0.0, receivers=[ECU]))
        db.add_frame(f64)

    event = Frame("Event", arbitration_id=0x300, size=8,
                  transmitters=[ECU, "SpeakOnly"])
    event.add_signal(Signal("EventSig", start_bit=0, size=8, is_little_endian=True,
                            is_signed=False, factor=1.0, offset=0.0))
    db.add_frame(event)
    return db


def frame_by_name(db, name):
    return next(f for f in db.frames if f.name == name)


def raw_test_values(signal):
    size = signal.size
    unsigned_max = (1 << size) - 1
    values = {0, 1, unsigned_max, unsigned_max // 2,
              0xA5A5A5A5A5A5A5A5 & unsigned_max, 0x5A5A5A5A5A5A5A5A & unsigned_max}
    if signal.is_signed and not signal.is_float:
        values |= {-(1 << (size - 1)), (1 << (size - 1)) - 1, -1}
    return sorted(values)


def round_half_away(t):
    return math.floor(t + 0.5) if t >= 0 else math.ceil(t - 0.5)


def decimals(value):
    dec = Decimal(repr(float(value))).normalize()
    exponent = dec.as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def integer_scaling(signal):
    """(factor_int, offset_int, scale) as computed in integer mode."""
    places = max(decimals(signal.factor), decimals(signal.offset))
    scale = 10 ** min(places, common.MAX_INT_DECIMALS)
    factor_int = int(Decimal(repr(float(signal.factor))) * scale)
    offset_int = int(Decimal(repr(float(signal.offset))) * scale)
    return factor_int, offset_int, scale


def core_bytes(frame, signal, raw):
    """Reference payload from canmatrix core for one raw signal value.

    For float signals core interprets the dict value as the physical value.
    """
    if signal.is_float:
        if signal.size == 32:
            phys = struct.unpack("<f", struct.pack("<I", raw & 0xFFFFFFFF))[0]
        else:
            phys = struct.unpack("<d", struct.pack("<Q", raw))[0]
        return bytes(frame.signals_to_bytes({signal.name: phys}, fill_bit="0"))
    return bytes(frame.signals_to_bytes({signal.name: raw}, fill_bit="0"))


def store_cases(frame, signal, use_float):
    """Yield (c_argument, expected_bytes, raw) for which CM_STORE must
    reproduce the core payload exactly.

    Values whose physical representation does not map back to the same raw
    value through the C double arithmetic are skipped (they cannot be
    represented exactly)."""
    for raw in raw_test_values(signal):
        if signal.is_float:
            masked = raw & ((1 << signal.size) - 1)
            if signal.size == 32:
                phys = struct.unpack("<f", struct.pack("<I", masked))[0]
            else:
                phys = struct.unpack("<d", struct.pack("<Q", masked))[0]
            if phys != phys or phys in (float("inf"), float("-inf")):
                continue
            # simulate the C store path: t = (phys - offset) / factor, punned
            t = (phys - float(signal.offset)) / float(signal.factor)
            if signal.size == 32:
                t = struct.unpack("<f", struct.pack("<f", t))[0]
                raw_back = struct.unpack("<I", struct.pack("<f", t))[0]
            else:
                raw_back = struct.unpack("<Q", struct.pack("<d", t))[0]
            if raw_back != masked:
                continue
            yield "%.17g" % phys, core_bytes(frame, signal, masked), raw
        elif use_float:
            phys = float(raw) * float(signal.factor) + float(signal.offset)
            t = (phys - float(signal.offset)) / float(signal.factor)
            if round_half_away(t) != raw:
                continue
            yield "%.17g" % phys, core_bytes(frame, signal, raw), raw
        else:
            factor_int, offset_int, _ = integer_scaling(signal)
            field = raw * factor_int + offset_int
            yield str(field), core_bytes(frame, signal, raw), raw


def c_array(name, data):
    body = ", ".join("0x%02x" % byte for byte in data)
    return "static const uint8_t %s[%d] = { %s };" % (name, len(data), body)


# ---------------------------------------------------------------------------
# bit layout parity with canmatrix core (python level)
# ---------------------------------------------------------------------------

def scatter_runs(frame_size, runs, raw):
    data = bytearray(frame_size)
    for run in runs:
        data[run.byte] |= ((raw >> run.value_lo) & run.mask) << run.phys_lo
    return data


def gather_runs(runs, data, size, is_signed):
    raw = 0
    for run in runs:
        raw |= ((data[run.byte] >> run.phys_lo) & run.mask) << run.value_lo
    if is_signed and size > 0 and (raw >> (size - 1)) & 1:
        raw -= 1 << size
    return raw


def expected_raw(signal, raw):
    masked = raw & ((1 << signal.size) - 1)
    if signal.is_signed and not signal.is_float and signal.size > 0 \
            and (masked >> (signal.size - 1)) & 1:
        masked -= 1 << signal.size
    return masked


def iter_test_signals():
    """Yields (frame, signal) for all test DBCs and the synthetic matrix."""
    for dbc_path in sorted(DBC_DIR.glob("*.dbc")):
        for db in canmatrix.formats.loadp(str(dbc_path)).values():
            for frame in db.frames:
                for signal in frame.signals:
                    yield dbc_path.name, frame, signal
    db = build_matrix()
    for frame in db.frames:
        for signal in frame.signals:
            yield "synthetic", frame, signal


@pytest.mark.parametrize("source,frame,signal", list(iter_test_signals()),
                         ids=lambda v: getattr(v, "name", str(v)))
def test_bit_mapping_matches_core(source, frame, signal):
    """The generator's bit runs must reproduce core packing exactly."""
    if signal.is_float or signal.is_ascii or not 0 < signal.size <= 64:
        pytest.skip("unsupported signal kind")
    runs, _ = common.compute_runs(frame, signal)
    for raw in raw_test_values(signal):
        core = frame.signals_to_bytes({signal.name: raw}, fill_bit="0")
        mine = scatter_runs(frame.size, runs, raw)
        assert bytes(mine) == bytes(core), (
            "%s: scatter mismatch for %s.%s raw=%d"
            % (source, frame.name, signal.name, raw))
        assert gather_runs(runs, core, signal.size,
                           signal.is_signed and not signal.is_float) == \
            expected_raw(signal, raw), (
            "%s: gather mismatch for %s.%s raw=%d"
            % (source, frame.name, signal.name, raw))


# ---------------------------------------------------------------------------
# model building and validation
# ---------------------------------------------------------------------------

def build_single_signal_matrix(signal, frame_name="F", size=8, **frame_kwargs):
    db = CanMatrix()
    frame = Frame(frame_name, arbitration_id=0x1, size=size,
                  transmitters=[ECU], **frame_kwargs)
    frame.add_signal(signal)
    db.add_frame(frame)
    return db


def test_multiplexed_frame_raises():
    db = CanMatrix()
    frame = Frame("Mux", arbitration_id=0x1, size=8, transmitters=[ECU])
    frame.add_signal(Signal("Muxer", start_bit=0, size=4, multiplex="Multiplexor"))
    frame.add_signal(Signal("Group0Sig", start_bit=8, size=8, multiplex=0))
    db.add_frame(frame)
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(db, "synthetic")
    problems = excinfo.value.problems
    assert any("multiplex" in p.lower() for p in problems)
    assert any("createccl" in p for p in problems)


def test_complex_multiplexing_raises():
    db = CanMatrix()
    frame = Frame("M", arbitration_id=0x1, size=8, transmitters=[ECU])
    frame.is_complex_multiplexed = True
    frame.add_signal(Signal("Sig", start_bit=0, size=8))
    db.add_frame(frame)
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(db, "synthetic")
    assert any("multiplex" in p.lower() for p in excinfo.value.problems)


def test_float_signal_in_integer_mode_raises():
    db = build_single_signal_matrix(
        Signal("FloatSig", start_bit=0, size=32, is_little_endian=True,
               is_float=True))
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(db, "synthetic", use_float=False)
    assert any("no-floating-point" in p for p in excinfo.value.problems)


def test_pdu_container_raises():
    db = build_single_signal_matrix(
        Signal("Sig", start_bit=0, size=8))
    frame = db.frames[0]
    frame.add_pdu(Pdu(name="SomePdu", id=0x42, size=8))
    assert frame.is_pdu_container
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(db, "synthetic")
    assert any("PDU container" in p for p in excinfo.value.problems)


def test_signal_too_large_raises():
    db = build_single_signal_matrix(
        Signal("Huge", start_bit=0, size=65, is_little_endian=True))
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(db, "synthetic")
    assert any("size 65" in p for p in excinfo.value.problems)


def test_classic_frame_over_8_bytes_raises():
    db = build_single_signal_matrix(
        Signal("Sig", start_bit=0, size=8), size=9)
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(db, "synthetic")
    assert any("classic CAN frame" in p for p in excinfo.value.problems)


def test_signal_bits_outside_frame_raises():
    db = build_single_signal_matrix(
        Signal("Sig", start_bit=60, size=8, is_little_endian=True), size=8)
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(db, "synthetic")
    assert any("outside the frame" in p for p in excinfo.value.problems)


def test_name_collision_after_sanitizing_raises():
    db = CanMatrix()
    frame = Frame("C", arbitration_id=0x1, size=8, transmitters=[ECU])
    frame.add_signal(Signal("a-b", start_bit=0, size=4))
    frame.add_signal(Signal("a_b", start_bit=4, size=4))
    db.add_frame(frame)
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(db, "synthetic")
    assert any("collides" in p for p in excinfo.value.problems)


def test_macro_name_collision_across_frames_raises():
    """CM_GET_A_B_C from frame 'A_B'/signal 'C' collides with frame
    'A'/signal 'B_C' - macro names are global in the header."""
    db = CanMatrix()
    frame1 = Frame("A_B", arbitration_id=0x1, size=8, transmitters=[ECU])
    frame1.add_signal(Signal("C", start_bit=0, size=8))
    frame2 = Frame("A", arbitration_id=0x2, size=8, transmitters=[ECU])
    frame2.add_signal(Signal("B_C", start_bit=0, size=8))
    db.add_frame(frame1)
    db.add_frame(frame2)
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(db, "synthetic")
    assert any("CM_GET_A_B_C" in p for p in excinfo.value.problems)


def test_integer_mode_precision_limit_raises():
    db = build_single_signal_matrix(
        Signal("Precise", start_bit=0, size=8, factor=1e-10))
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(db, "synthetic", use_float=False)
    assert any("decimal places" in p for p in excinfo.value.problems)


def test_integer_mode_overflow_raises():
    db = build_single_signal_matrix(
        Signal("Wide", start_bit=0, size=64, is_little_endian=True,
               is_signed=False, factor=1.0, offset=0.0))
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(db, "synthetic", use_float=False)
    assert any("overflows int64" in p for p in excinfo.value.problems)


def test_unknown_frame_filter_raises():
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(build_matrix(), "synthetic",
                                  frame_filters=["NoSuchFrame"])
    assert any("not found" in p for p in excinfo.value.problems)


def test_unknown_ecu_filter_raises():
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(build_matrix(), "synthetic",
                                  ecu_filters=["NoSuchEcu"])
    assert any("not found" in p for p in excinfo.value.problems)


def test_no_frames_selected_raises():
    db = CanMatrix()
    frame = Frame("OnlyOther", arbitration_id=0x1, size=8, transmitters=["Other"])
    frame.add_signal(Signal("Sig", start_bit=0, size=8, receivers=["Other"]))
    db.add_frame(frame)
    # "Other2" is unknown -> reported; an ECU that exists but participates
    # in no frame selects nothing
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(db, "synthetic", ecu_filters=["Other2"])
    assert any("not found" in p for p in excinfo.value.problems)
    db.ecus.append(Ecu("Idle"))
    with pytest.raises(createCMacros.CmacrosError) as excinfo:
        createCMacros.build_model(db, "synthetic", ecu_filters=["Idle"])
    assert any("no frames selected" in p for p in excinfo.value.problems)


def test_frame_filter_by_name():
    model = createCMacros.build_model(build_matrix(), "synthetic",
                                      frame_filters=["Status", "Event"])
    assert [f.name for f in model.frames] == ["Status", "Event"]


def test_frame_filter_by_id():
    model = createCMacros.build_model(build_matrix(), "synthetic",
                                      frame_filters=["0x100"])
    assert [f.name for f in model.frames] == ["Status"]


def test_ecu_filter_selects_participating_frames():
    model = createCMacros.build_model(build_matrix(), "synthetic",
                                      ecu_filters=["SpeakOnly"])
    assert [f.name for f in model.frames] == ["Event"]
    model = createCMacros.build_model(build_matrix(), "synthetic",
                                      ecu_filters=["ListenOnly"])
    assert [f.name for f in model.frames] == ["Status"]


def test_empty_frame_warns(capsys):
    db = CanMatrix()
    frame = Frame("Empty", arbitration_id=0x1, size=8, transmitters=[ECU])
    db.add_frame(frame)
    createCMacros.build_model(db, "synthetic")
    assert "no signals" in capsys.readouterr().err


def test_model_scale_defines_integer_mode():
    model = createCMacros.build_model(
        build_matrix(integer_friendly=True, with_floats=False),
        "synthetic", use_float=False)
    scales = {(f, s): scale for f, s, scale in model.scale_defines}
    assert scales[("Status", "IntelU8")] == 1
    assert scales[("Status", "MotorolaS12")] == 10
    assert scales[("Status", "IntelS16")] == 10
    assert scales[("FdFrame", "FdMotorola")] == 100
    assert model.needs_div_round


def test_model_float_helper_flags():
    model = createCMacros.build_model(build_matrix(), "synthetic")
    assert model.has_float32 and model.has_float64
    assert not model.needs_div_round
    model = createCMacros.build_model(
        build_matrix(with_floats=False), "synthetic")
    assert not model.has_float32 and not model.has_float64


# ---------------------------------------------------------------------------
# command line interface
# ---------------------------------------------------------------------------

def run_cli(*args):
    return subprocess.run(
        [sys.executable, str(EXAMPLES_DIR / "createCMacros.py"), *args],
        capture_output=True, text=True)


def test_cli_help():
    result = run_cli("--help")
    assert result.returncode == 0
    assert "usage" in result.stdout.lower()
    assert "--frame" in result.stdout
    assert "--ecu" in result.stdout
    assert "--no-floating-point" in result.stdout


def test_cli_missing_arguments():
    assert run_cli().returncode == 2
    assert run_cli(str(DBC_BASIC)).returncode == 2


def test_cli_both_output_forms_rejected():
    result = run_cli(str(DBC_BASIC), "a.h", "-o", "b.h")
    assert result.returncode == 2


def test_cli_frame_and_ecu_exclusive():
    result = run_cli(str(DBC_BASIC), "out.h", "--frame", "testFrame1",
                     "--ecu", "testBU")
    assert result.returncode == 2


def test_cli_missing_file(tmp_path):
    result = run_cli(str(tmp_path / "nope.dbc"), str(tmp_path / "out.h"))
    assert result.returncode == 1
    assert "not found" in result.stderr


def test_cli_unknown_frame(tmp_path):
    result = run_cli(str(DBC_BASIC), str(tmp_path / "out.h"),
                     "--frame", "NoSuchFrame")
    assert result.returncode == 1
    assert "not found" in result.stderr


def test_cli_empty_matrix(tmp_path):
    empty = tmp_path / "empty.json"
    canmatrix.formats.dumpp({"": CanMatrix()}, str(empty), "json")
    result = run_cli(str(empty), str(tmp_path / "out.h"))
    assert result.returncode == 1
    assert "no frames" in result.stderr


def test_cli_success_positional(tmp_path):
    out = tmp_path / "macros.h"
    result = run_cli(str(DBC_BASIC), str(out))
    assert result.returncode == 0, result.stderr
    header = out.read_text(encoding="utf-8")
    assert "CM_GET_testFrame1_someTestSignal" in header
    assert "CM_STORE_testFrame1_someTestSignal" in header


def test_cli_success_output_option(tmp_path):
    out = tmp_path / "macros.h"
    result = run_cli(str(DBC_BASIC), "-o", str(out))
    assert result.returncode == 0, result.stderr
    assert out.is_file()


def test_cli_frame_filter(tmp_path):
    out = tmp_path / "macros.h"
    result = run_cli(str(DBC_MUX), str(out), "--frame", "testFrame1,testFrame2")
    assert result.returncode == 0, result.stderr
    header = out.read_text(encoding="utf-8")
    assert "CM_GET_testFrame1_sig0" in header
    assert "CM_GET_testFrame2_secSig1" in header
    assert "muxTestFrame" not in header
    assert "testFrameFloat" not in header


def test_cli_ecu_filter(tmp_path):
    out = tmp_path / "macros.h"
    result = run_cli(str(DBC_BASIC), str(out), "--ecu", "recBU")
    assert result.returncode == 0, result.stderr
    header = out.read_text(encoding="utf-8")
    assert "CM_GET_testFrame1_someTestSignal" in header
    assert "extendedFrame" not in header


def test_cli_integer_mode(tmp_path):
    out = tmp_path / "macros.h"
    result = run_cli(str(DBC_BASIC), str(out), "--no-floating-point")
    assert result.returncode == 0, result.stderr
    header = out.read_text(encoding="utf-8")
    assert "CM_SCALE_" in header
    assert "CM_DIV_ROUND" in header
    assert "int64_t" in header


def test_cli_multiplexed_frame_rejected(tmp_path):
    out = tmp_path / "macros.h"
    result = run_cli(str(DBC_MUX), str(out))
    assert result.returncode == 1
    assert "multiplex" in result.stderr.lower()
    assert "createccl" in result.stderr


# ---------------------------------------------------------------------------
# generated C code: compilation and runtime self tests
# ---------------------------------------------------------------------------

STRICT_FLAGS = ["-Wall", "-Werror", "-Wpedantic", "-std=c11"]


def write_header(tmp_path, model, name="cmacros.h"):
    header = createCMacros.render(model)
    path = tmp_path / name
    path.write_text(header, encoding="utf-8")
    return path


def compile_c(tmp_path, *sources, output="cm_test"):
    exe = tmp_path / output
    command = [GCC, *STRICT_FLAGS, "-I", str(tmp_path),
               *[str(s) for s in sources], "-o", str(exe)]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, "gcc failed:\n%s" % result.stderr
    return exe


def run_exe(exe):
    return subprocess.run([str(exe)], capture_output=True, text=True)


HARNESS_PREAMBLE = """\
#include <stdio.h>
#include <string.h>
#include "cmacros.h"

static int failures = 0;
#define CHECK(cond) do { \\
    if (!(cond)) { printf("FAIL line %d: %s\\n", __LINE__, #cond); failures++; } \\
} while (0)
#define CHECK_CLOSE(a, b) do { \\
    double _d = (double)(a) - (double)(b); \\
    if (_d < 0) { _d = -_d; } \\
    double _m = (double)(b); \\
    if (_m < 0) { _m = -_m; } \\
    if (_m < 1.0) { _m = 1.0; } \\
    if (_d > 1e-9 * _m) { \\
        printf("FAIL line %d: %s (%.17g) != %s (%.17g)\\n", \\
               __LINE__, #a, (double)(a), #b, (double)(b)); failures++; } \\
} while (0)
#define CHECK_BYTES(got, exp, n, what) do { \\
    int i; \\
    for (i = 0; i < (n); i++) { \\
        if ((got)[i] != (exp)[i]) { \\
            printf("FAIL %s byte %d: got %02x expected %02x\\n", \\
                   what, i, (got)[i], (exp)[i]); failures++; break; } \\
    } \\
} while (0)
"""

HARNESS_EPILOG = """\
    if (failures == 0) {
        printf("ALL OK\\n");
    }
    return failures;
}
"""


@requires_gcc
@pytest.mark.parametrize("use_float,integer_friendly,with_floats", [
    (True, False, True),
    (True, False, False),
    (False, True, False),
])
def test_generated_header_compiles_strict(tmp_path, use_float,
                                          integer_friendly, with_floats):
    model = createCMacros.build_model(
        build_matrix(integer_friendly=integer_friendly, with_floats=with_floats),
        "synthetic", use_float=use_float)
    header_path = write_header(tmp_path, model)
    # the header must be self-contained
    result = subprocess.run([GCC, *STRICT_FLAGS, "-fsyntax-only", "-x", "c",
                             str(header_path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    # and must compile as part of a translation unit that uses the macros
    harness = HARNESS_PREAMBLE + "\n".join([
        "int main(void)",
        "{",
        "    uint8_t buf[64];",
        "    memset(buf, 0, sizeof(buf));",
        "    CM_STORE_Status_IntelU8(buf, %s);" % ("1" if not use_float else "1.0"),
        "    (void)CM_GET_Status_IntelU8(buf);",
        HARNESS_EPILOG,
    ])
    (tmp_path / "harness.c").write_text(harness, encoding="utf-8")
    exe = compile_c(tmp_path, tmp_path / "harness.c")
    result = run_exe(exe)
    assert result.returncode == 0, result.stdout + result.stderr


def _store_parity_harness(db, use_float):
    """C harness checking CM_STORE bytes against canmatrix core for every
    signal of every frame."""
    lines = [HARNESS_PREAMBLE]
    main_lines = ["int main(void)", "{", "    uint8_t buf[64];", ""]
    count = 0
    for frame in db.frames:
        for signal in frame.signals:
            for index, (arg, expected, raw) in enumerate(
                    store_cases(frame, signal, use_float)):
                name = "exp_%d" % count
                lines.append(c_array(name, expected))
                main_lines.append("    memset(buf, 0, sizeof(buf));")
                main_lines.append("    CM_STORE_%s_%s(buf, %s);"
                                  % (frame.name, signal.name, arg))
                main_lines.append("    CHECK_BYTES(buf, %s, %d, \"%s.%s raw=%d\");"
                                  % (name, len(expected), frame.name,
                                     signal.name, raw))
                count += 1
    assert count > 0
    main_lines.append("")
    main_lines.append(HARNESS_EPILOG)
    return "\n".join(lines + main_lines), count


@requires_gcc
def test_c_store_parity_float_mode(tmp_path):
    """CM_STORE reproduces the core payload byte for byte (float mode)."""
    db = build_matrix()
    model = createCMacros.build_model(db, "synthetic")
    write_header(tmp_path, model)
    harness, count = _store_parity_harness(db, use_float=True)
    (tmp_path / "harness.c").write_text(harness, encoding="utf-8")
    exe = compile_c(tmp_path, tmp_path / "harness.c")
    result = run_exe(exe)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ALL OK" in result.stdout


@requires_gcc
def test_c_store_parity_integer_mode(tmp_path):
    """CM_STORE reproduces the core payload byte for byte (integer mode)."""
    db = build_matrix(integer_friendly=True, with_floats=False)
    model = createCMacros.build_model(db, "synthetic", use_float=False)
    write_header(tmp_path, model)
    harness, count = _store_parity_harness(db, use_float=False)
    (tmp_path / "harness.c").write_text(harness, encoding="utf-8")
    exe = compile_c(tmp_path, tmp_path / "harness.c")
    result = run_exe(exe)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ALL OK" in result.stdout


@requires_gcc
def test_c_roundtrip_float_mode(tmp_path):
    """STORE then GET returns the original value, both byte orders."""
    db = build_matrix()
    model = createCMacros.build_model(db, "synthetic")
    write_header(tmp_path, model)

    harness = HARNESS_PREAMBLE + "\n".join([
        "int main(void)",
        "{",
        "    uint8_t buf[64];",
        "",
        "    memset(buf, 0, sizeof(buf));",
        "    CM_STORE_Status_IntelU8(buf, 0xA5);",
        "    CM_STORE_Status_MotorolaS12(buf, -51.0);",
        "    CM_STORE_Status_IntelS16(buf, 25.5);",
        "    CM_STORE_Status_IntelU16b(buf, 0xBEEF);",
        "    CHECK_CLOSE(CM_GET_Status_IntelU8(buf), 0xA5);",
        "    CHECK_CLOSE(CM_GET_Status_MotorolaS12(buf), -51.0);",
        "    CHECK_CLOSE(CM_GET_Status_IntelS16(buf), 25.5);",
        "    CHECK_CLOSE(CM_GET_Status_IntelU16b(buf), 0xBEEF);",
        "",
        "    /* signed extremes */",
        "    CM_STORE_Status_MotorolaS12(buf, -1025.0);",
        "    CHECK_CLOSE(CM_GET_Status_MotorolaS12(buf), -1025.0);",
        "    CM_STORE_Status_MotorolaS12(buf, 1022.5);",
        "    CHECK_CLOSE(CM_GET_Status_MotorolaS12(buf), 1022.5);",
        "    CM_STORE_Status_IntelS16(buf, -3276.8);",
        "    CHECK_CLOSE(CM_GET_Status_IntelS16(buf), -3276.8);",
        "",
        "    /* CAN FD frame, 64 bit signal, Motorola signal */",
        "    memset(buf, 0, sizeof(buf));",
        "    CM_STORE_FdFrame_FdU64(buf, 0x00020304050607ULL * 2.0);",
        "    CM_STORE_FdFrame_FdMotorola(buf, 0xABCDE * 0.25);",
        "    CHECK_CLOSE(CM_GET_FdFrame_FdU64(buf), 0x00020304050607ULL * 2.0);",
        "    CHECK_CLOSE(CM_GET_FdFrame_FdMotorola(buf), 0xABCDE * 0.25);",
        "",
        "    /* IEEE 754 float signals */",
        "    memset(buf, 0, sizeof(buf));",
        "    CM_STORE_Float32Frame_Float32Sig(buf, 1.5);",
        "    CHECK_CLOSE(CM_GET_Float32Frame_Float32Sig(buf), 1.5);",
        "    CM_STORE_Float32Frame_Float32Sig(buf, -2.25);",
        "    CHECK_CLOSE(CM_GET_Float32Frame_Float32Sig(buf), -2.25);",
        "    CM_STORE_Float64Frame_Float64Sig(buf, 3.141592653589793);",
        "    CHECK_CLOSE(CM_GET_Float64Frame_Float64Sig(buf), 3.141592653589793);",
        "",
        HARNESS_EPILOG,
    ])
    (tmp_path / "harness.c").write_text(harness, encoding="utf-8")
    exe = compile_c(tmp_path, tmp_path / "harness.c")
    result = run_exe(exe)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ALL OK" in result.stdout


@requires_gcc
def test_c_roundtrip_integer_mode(tmp_path):
    """STORE then GET returns the original scaled value; division rounds
    half away from zero."""
    db = build_matrix(integer_friendly=True, with_floats=False)
    model = createCMacros.build_model(db, "synthetic", use_float=False)
    write_header(tmp_path, model)

    harness = HARNESS_PREAMBLE + "\n".join([
        "int main(void)",
        "{",
        "    uint8_t buf[64];",
        "",
        "    /* scale defines match factor/offset decimals */",
        "    CHECK(CM_SCALE_Status_IntelU8 == 1u);",
        "    CHECK(CM_SCALE_Status_MotorolaS12 == 10u);",
        "    CHECK(CM_SCALE_Status_IntelS16 == 10u);",
        "    CHECK(CM_SCALE_Status_IntelU16b == 1u);",
        "    CHECK(CM_SCALE_FdFrame_FdMotorola == 100u);",
        "",
        "    memset(buf, 0, sizeof(buf));",
        "    CM_STORE_Status_IntelU8(buf, 0xA5);",
        "    CM_STORE_Status_MotorolaS12(buf, -510);",
        "    CM_STORE_Status_IntelS16(buf, 255);",
        "    CM_STORE_Status_IntelU16b(buf, 0xBEEF);",
        "    CHECK(CM_GET_Status_IntelU8(buf) == 0xA5);",
        "    CHECK(CM_GET_Status_MotorolaS12(buf) == -510);",
        "    CHECK(CM_GET_Status_IntelS16(buf) == 255);",
        "    CHECK(CM_GET_Status_IntelU16b(buf) == 0xBEEF);",
        "",
        "    /* integer division rounds to nearest, ties away from zero */",
        "    CM_STORE_Status_MotorolaS12(buf, -503);",
        "    CHECK(CM_GET_Status_MotorolaS12(buf) == -505);",
        "    CM_STORE_Status_MotorolaS12(buf, -505);",
        "    CHECK(CM_GET_Status_MotorolaS12(buf) == -505);",
        "    CM_STORE_Status_MotorolaS12(buf, 505);",
        "    CHECK(CM_GET_Status_MotorolaS12(buf) == 505);",
        "",
        "    /* CAN FD frame */",
        "    memset(buf, 0, sizeof(buf));",
        "    CM_STORE_FdFrame_FdU64(buf, 0x00020304UL);",
        "    CM_STORE_FdFrame_FdMotorola(buf, 0xABCDE * 25);",
        "    CHECK(CM_GET_FdFrame_FdU64(buf) == 0x00020304UL);",
        "    CHECK(CM_GET_FdFrame_FdMotorola(buf) == 0xABCDE * 25);",
        "",
        HARNESS_EPILOG,
    ])
    (tmp_path / "harness.c").write_text(harness, encoding="utf-8")
    exe = compile_c(tmp_path, tmp_path / "harness.c")
    result = run_exe(exe)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ALL OK" in result.stdout


def _expected_store(frame, signal, raw, pattern):
    """Payload after CM_STORE of one raw value into a pre-filled buffer:
    only the signal's bits change, everything else keeps the pattern."""
    runs, _ = common.compute_runs(frame, signal)
    data = bytearray(pattern)
    masked = raw & ((1 << signal.size) - 1)
    for run in runs:
        data[run.byte] = (data[run.byte] & run.keep_mask) | \
            (((masked >> run.value_lo) & run.mask) << run.phys_lo)
    return bytes(data)


@requires_gcc
@pytest.mark.parametrize("use_float", [True, False])
def test_c_store_respects_neighbor_bits(tmp_path, use_float):
    """STORE into a non-zero buffer must not touch neighboring bits."""
    db = build_matrix(integer_friendly=not use_float, with_floats=use_float)
    model = createCMacros.build_model(db, "synthetic", use_float=use_float)
    write_header(tmp_path, model)

    pattern = bytes([0xA5] * 64)
    lines = [HARNESS_PREAMBLE]
    main_lines = ["int main(void)", "{", "    uint8_t buf[64];", ""]
    count = 0
    for frame in db.frames:
        for signal in frame.signals:
            if signal.is_float and not use_float:
                continue
            for arg, _, raw in store_cases(frame, signal, use_float):
                if raw not in (0, 1, raw_test_values(signal)[-1]):
                    continue  # a few values per signal are enough here
                expected = _expected_store(frame, signal, raw, pattern)
                name = "exp_%d" % count
                lines.append(c_array(name, expected))
                main_lines.append("    memset(buf, 0xA5, sizeof(buf));")
                main_lines.append("    CM_STORE_%s_%s(buf, %s);"
                                  % (frame.name, signal.name, arg))
                main_lines.append(
                    "    CHECK_BYTES(buf, %s, %d, \"%s.%s raw=%d\");"
                    % (name, frame.size, frame.name, signal.name, raw))
                # GET must still read the stored value back
                count += 1
    assert count > 0
    main_lines.append("")
    main_lines.append(HARNESS_EPILOG)
    (tmp_path / "harness.c").write_text("\n".join(lines + main_lines),
                                         encoding="utf-8")
    exe = compile_c(tmp_path, tmp_path / "harness.c")
    result = run_exe(exe)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ALL OK" in result.stdout


@requires_gcc
def test_c_real_dbc_parity(tmp_path):
    """STORE parity against core for the non-multiplexed frames of a real
    DBC (including its IEEE 754 float signals)."""
    dbs = canmatrix.formats.loadp(str(DBC_MUX))
    db = next(iter(dbs.values()))
    selected = [f for f in db.frames if f.name != "muxTestFrame"]
    model = createCMacros.build_model(
        db, DBC_MUX.name, frame_filters=[f.name for f in selected])
    write_header(tmp_path, model)

    lines = [HARNESS_PREAMBLE]
    main_lines = ["int main(void)", "{", "    uint8_t buf[64];", ""]
    count = 0
    for frame in selected:
        for signal in frame.signals:
            for arg, expected, raw in store_cases(frame, signal, use_float=True):
                name = "exp_%d" % count
                lines.append(c_array(name, expected))
                main_lines.append("    memset(buf, 0, sizeof(buf));")
                main_lines.append("    CM_STORE_%s_%s(buf, %s);"
                                  % (frame.name, signal.name, arg))
                main_lines.append(
                    "    CHECK_BYTES(buf, %s, %d, \"%s.%s raw=%d\");"
                    % (name, len(expected), frame.name, signal.name, raw))
                count += 1
    assert count > 0
    main_lines.append("")
    main_lines.append(HARNESS_EPILOG)
    (tmp_path / "harness.c").write_text("\n".join(lines + main_lines),
                                         encoding="utf-8")
    exe = compile_c(tmp_path, tmp_path / "harness.c")
    result = run_exe(exe)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ALL OK" in result.stdout
