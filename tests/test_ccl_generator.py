"""Tests for the CCL generator in examples/createccl.py.

Covered:
  * bit-layout parity of the generator's signal mapping with canmatrix core
    encode/decode (Intel and Motorola, signed, up to 64 bit, multiplexed)
  * model validation errors and warnings
  * command line interface (exit codes, messages)
  * golden (snapshot) comparisons of generated ccl.h / ccl.c
  * generated C code: strict compilation (gcc -Wall -Werror -Wpedantic -std=c11)
    and runtime self tests (encode/decode roundtrip against canmatrix core,
    multiplexing, CAN FD, cyclic scheduler with time warp, change callbacks,
    integer scaling mode)
"""

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("jinja2", reason="jinja2 is required for the CCL generator")

import canmatrix.formats  # noqa: E402
from canmatrix import CanMatrix, Frame, Signal  # noqa: E402
from canmatrix.ArbitrationId import ArbitrationId  # noqa: E402
from canmatrix.Ecu import Ecu  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = REPO_ROOT / "examples"
DBC_DIR = REPO_ROOT / "tests" / "files" / "dbc"
REFERENCE_DIR = REPO_ROOT / "tests" / "reference" / "ccl"

_spec = importlib.util.spec_from_file_location("createccl", EXAMPLES_DIR / "createccl.py")
createccl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(createccl)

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
EFF_FLAG = 0x80000000

DBC_MUX = DBC_DIR / "test_frame_decoding.dbc"
DBC_BASIC = DBC_DIR / "test.dbc"


# ---------------------------------------------------------------------------
# synthetic test matrix
# ---------------------------------------------------------------------------

def build_matrix(integer_friendly=False):
    """Matrix covering Intel/Motorola, signed/unsigned, scaling, 64 bit,
    CAN FD, extended IDs, classic multiplexing and cycle times.

    With integer_friendly=True the 64 bit signal is replaced by a 32 bit
    signal with factor 1, so the matrix is valid in --no-floating-point mode
    (a full-range unsigned 64 bit signal cannot be scaled into int64)."""
    db = CanMatrix()

    status = Frame("Status", arbitration_id=0x100, size=8,
                   transmitters=[ECU], receivers=[ECU, "ListenOnly"],
                   cycle_time=100, comment="Status frame\nsecond comment line")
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
               size=16, is_fd=True, transmitters=[ECU], receivers=[ECU], cycle_time=50,
               comment="CAN FD frame")
    fd.add_signal(Signal("FdU64", start_bit=64,
                         size=32 if integer_friendly else 64,
                         is_little_endian=True,
                         is_signed=False,
                         factor=1.0 if integer_friendly else 2.0,
                         offset=0.0, receivers=[ECU]))
    fd.add_signal(Signal("FdMotorola", start_bit=3, size=20, is_little_endian=False,
                         is_signed=False, factor=0.25, offset=0.0, receivers=[ECU]))
    db.add_frame(fd)

    mux = Frame("Mux", arbitration_id=0x200, size=8,
                transmitters=[ECU], receivers=[ECU], comment="multiplexed frame")
    mux.add_signal(Signal("Muxer", start_bit=0, size=4, is_little_endian=True,
                          is_signed=False, multiplex="Multiplexor", receivers=[ECU]))
    mux.add_signal(Signal("Group0Sig", start_bit=8, size=8, is_little_endian=True,
                          is_signed=False, multiplex=0, factor=1.0, offset=0.0,
                          receivers=[ECU]))
    # intentional overlap with Group0Sig, but in a different mux group
    mux.add_signal(Signal("Group1Sig", start_bit=8, size=8, is_little_endian=False,
                          is_signed=True, multiplex=1, factor=1.0, offset=0.0,
                          receivers=[ECU]))
    mux.add_signal(Signal("AlwaysSig", start_bit=16, size=8, is_little_endian=True,
                          is_signed=False, factor=1.0, offset=0.0, receivers=[ECU]))
    db.add_frame(mux)

    event = Frame("Event", arbitration_id=0x300, size=8,
                  transmitters=[ECU, "SpeakOnly"], cycle_time=0)
    event.add_signal(Signal("EventSig", start_bit=0, size=8, is_little_endian=True,
                            is_signed=False, factor=1.0, offset=0.0))
    db.add_frame(event)
    return db


def frame_by_name(db, name):
    return next(f for f in db.frames if f.name == name)


def core_bytes(frame, phys_dict):
    """Reference payload from canmatrix core for given physical values."""
    raw_dict = {name: frame.signal_by_name(name).phys2raw(value)
                for name, value in phys_dict.items()}
    return bytes(frame.encode(raw_dict))


def write_generated(tmp_path, model):
    header, source = createccl.render(model)
    (tmp_path / "ccl.h").write_text(header, encoding="utf-8")
    (tmp_path / "ccl.c").write_text(source, encoding="utf-8")
    return tmp_path


def c_array(name, data):
    body = ", ".join("0x%02x" % byte for byte in data)
    return "static const uint8_t %s[%d] = { %s };" % (name, len(data), body)


# ---------------------------------------------------------------------------
# bit layout parity with canmatrix core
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
    if signal.is_signed and signal.size > 0 and (masked >> (signal.size - 1)) & 1:
        masked -= 1 << signal.size
    return masked


def raw_test_values(signal):
    size = signal.size
    unsigned_max = (1 << size) - 1
    values = {0, 1, unsigned_max, unsigned_max // 2,
              0xA5A5A5A5A5A5A5A5 & unsigned_max, 0x5A5A5A5A5A5A5A5A & unsigned_max}
    if signal.is_signed:
        values |= {-(1 << (size - 1)), (1 << (size - 1)) - 1, -1}
    return sorted(values)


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
    runs, _ = createccl.compute_runs(frame, signal)
    for raw in raw_test_values(signal):
        core = frame.signals_to_bytes({signal.name: raw}, fill_bit="0")
        mine = scatter_runs(frame.size, runs, raw)
        assert bytes(mine) == bytes(core), (
            "%s: scatter mismatch for %s.%s raw=%d" % (source, frame.name, signal.name, raw))
        assert gather_runs(runs, core, signal.size, signal.is_signed) == \
            expected_raw(signal, raw), (
            "%s: gather mismatch for %s.%s raw=%d" % (source, frame.name, signal.name, raw))


# ---------------------------------------------------------------------------
# model building and validation
# ---------------------------------------------------------------------------

def test_unknown_ecu_raises():
    with pytest.raises(createccl.CclError) as excinfo:
        createccl.build_model(build_matrix(), "NoSuchEcu", "synthetic")
    assert any("not found" in problem for problem in excinfo.value.problems)


def test_ecu_without_frames_raises():
    db = CanMatrix()
    db.ecus.append(Ecu("IdleEcu"))
    frame = Frame("OnlyOther", arbitration_id=0x1, size=8, transmitters=["Other"])
    frame.add_signal(Signal("Sig", start_bit=0, size=8, receivers=["Other"]))
    db.add_frame(frame)
    with pytest.raises(createccl.CclError) as excinfo:
        createccl.build_model(db, "IdleEcu", "synthetic")
    assert any("no frames" in problem for problem in excinfo.value.problems)


def test_signal_too_large_raises():
    db = CanMatrix()
    frame = Frame("Big", arbitration_id=0x1, size=8, transmitters=[ECU])
    frame.add_signal(Signal("Huge", start_bit=0, size=65, is_little_endian=True))
    db.add_frame(frame)
    with pytest.raises(createccl.CclError) as excinfo:
        createccl.build_model(db, ECU, "synthetic")
    assert any("size 65" in problem for problem in excinfo.value.problems)


def test_classic_frame_over_8_bytes_raises():
    db = CanMatrix()
    frame = Frame("TooBig", arbitration_id=0x1, size=9, transmitters=[ECU])
    frame.add_signal(Signal("Sig", start_bit=0, size=8))
    db.add_frame(frame)
    with pytest.raises(createccl.CclError) as excinfo:
        createccl.build_model(db, ECU, "synthetic")
    assert any("classic CAN frame" in problem for problem in excinfo.value.problems)


def test_float_signal_in_integer_mode_raises():
    db = CanMatrix()
    frame = Frame("F", arbitration_id=0x1, size=8, transmitters=[ECU])
    frame.add_signal(Signal("FloatSig", start_bit=0, size=32, is_little_endian=True,
                            is_float=True))
    db.add_frame(frame)
    with pytest.raises(createccl.CclError) as excinfo:
        createccl.build_model(db, ECU, "synthetic", use_float=False)
    assert any("no-floating-point" in problem for problem in excinfo.value.problems)


def test_complex_multiplexing_raises():
    db = CanMatrix()
    frame = Frame("M", arbitration_id=0x1, size=8, transmitters=[ECU])
    frame.add_signal(Signal("MuxA", start_bit=0, size=4, multiplex="Multiplexor"))
    frame.add_signal(Signal("MuxB", start_bit=4, size=4, multiplex="Multiplexor"))
    db.add_frame(frame)
    with pytest.raises(createccl.CclError) as excinfo:
        createccl.build_model(db, ECU, "synthetic")
    assert any("multiplex" in problem.lower() for problem in excinfo.value.problems)


def test_name_collision_after_sanitizing_raises():
    db = CanMatrix()
    frame = Frame("C", arbitration_id=0x1, size=8, transmitters=[ECU])
    frame.add_signal(Signal("a-b", start_bit=0, size=4))
    frame.add_signal(Signal("a_b", start_bit=4, size=4))
    db.add_frame(frame)
    with pytest.raises(createccl.CclError) as excinfo:
        createccl.build_model(db, ECU, "synthetic")
    assert any("collides" in problem for problem in excinfo.value.problems)


def test_integer_mode_precision_limit_raises():
    db = CanMatrix()
    frame = Frame("P", arbitration_id=0x1, size=8, transmitters=[ECU])
    frame.add_signal(Signal("Precise", start_bit=0, size=8, factor=1e-10))
    db.add_frame(frame)
    with pytest.raises(createccl.CclError) as excinfo:
        createccl.build_model(db, ECU, "synthetic", use_float=False)
    assert any("decimal places" in problem for problem in excinfo.value.problems)


def test_overlapping_signals_warn(capsys):
    db = CanMatrix()
    frame = Frame("O", arbitration_id=0x1, size=8,
                  transmitters=[ECU], receivers=[ECU])
    frame.add_signal(Signal("A", start_bit=0, size=8, receivers=[ECU]))
    frame.add_signal(Signal("B", start_bit=4, size=8, receivers=[ECU]))
    db.add_frame(frame)
    createccl.build_model(db, ECU, "synthetic")
    assert "overlap" in capsys.readouterr().err


def test_rx_signal_filter_fallback():
    """ECU listed only in frame.receivers gets all signals of the frame."""
    model = createccl.build_model(build_matrix(), "ListenOnly", "synthetic")
    assert [f.name for f in model.rx_frames] == ["Status"]
    assert [s.name for s in model.rx_frames[0].signals] == \
        ["IntelU8", "MotorolaS12", "IntelS16", "IntelU16b"]
    assert not model.tx_frames


def test_tx_frame_selection():
    model = createccl.build_model(build_matrix(), "SpeakOnly", "synthetic")
    assert [f.name for f in model.tx_frames] == ["Event"]
    assert not model.rx_frames


def test_cyclic_frames_selection():
    model = createccl.build_model(build_matrix(), ECU, "synthetic")
    assert [f.name for f in model.cyclic_frames] == ["Status", "FdFrame"]


def test_extended_id_flag():
    model = createccl.build_model(build_matrix(), ECU, "synthetic")
    fd = next(f for f in model.tx_frames if f.name == "FdFrame")
    assert fd.can_id == (EFF_FLAG | 0x1AB)
    assert fd.extended


# ---------------------------------------------------------------------------
# command line interface
# ---------------------------------------------------------------------------

def run_cli(*args):
    return subprocess.run([sys.executable, str(EXAMPLES_DIR / "createccl.py"), *args],
                          capture_output=True, text=True)


def test_cli_help():
    result = run_cli("--help")
    assert result.returncode == 0
    assert "usage" in result.stdout.lower()
    assert "--no-floating-point" in result.stdout
    assert "--on-change" in result.stdout


def test_cli_missing_arguments():
    assert run_cli().returncode == 2
    assert run_cli(str(DBC_BASIC)).returncode == 2


def test_cli_missing_file(tmp_path):
    result = run_cli(str(tmp_path / "nope.dbc"), ECU, "-o", str(tmp_path))
    assert result.returncode == 1
    assert "not found" in result.stderr


def test_cli_unknown_ecu(tmp_path):
    result = run_cli(str(DBC_BASIC), "NoSuchEcu", "-o", str(tmp_path))
    assert result.returncode == 1
    assert "not found" in result.stderr


def test_cli_empty_matrix(tmp_path):
    empty = tmp_path / "empty.json"
    canmatrix.formats.dumpp({"": CanMatrix()}, str(empty), "json")
    result = run_cli(str(empty), ECU, "-o", str(tmp_path))
    assert result.returncode == 1
    assert "no frames" in result.stderr


def test_cli_success(tmp_path):
    result = run_cli(str(DBC_MUX), "CCL_TEST", "-o", str(tmp_path))
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "ccl.h").is_file()
    assert (tmp_path / "ccl.c").is_file()


def test_cli_integer_mode_and_callbacks(tmp_path):
    result = run_cli(str(DBC_BASIC), "testBU", "-o", str(tmp_path),
                     "--no-floating-point", "--on-change")
    assert result.returncode == 0, result.stderr
    header = (tmp_path / "ccl.h").read_text(encoding="utf-8")
    assert "CCL_SCALE_" in header
    assert "int64_t" in header


# ---------------------------------------------------------------------------
# golden (snapshot) tests
# ---------------------------------------------------------------------------

def test_golden_mux_float(tmp_path):
    createccl.generate(DBC_MUX, "CCL_TEST", out_dir=tmp_path)
    reference = REFERENCE_DIR / "mux_float"
    assert (tmp_path / "ccl.h").read_text(encoding="utf-8") == \
        (reference / "ccl.h").read_text(encoding="utf-8")
    assert (tmp_path / "ccl.c").read_text(encoding="utf-8") == \
        (reference / "ccl.c").read_text(encoding="utf-8")


def test_golden_basic_integer(tmp_path):
    createccl.generate(DBC_BASIC, "testBU", out_dir=tmp_path, use_float=False)
    reference = REFERENCE_DIR / "basic_integer"
    assert (tmp_path / "ccl.h").read_text(encoding="utf-8") == \
        (reference / "ccl.h").read_text(encoding="utf-8")
    assert (tmp_path / "ccl.c").read_text(encoding="utf-8") == \
        (reference / "ccl.c").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# generated C code: compilation and runtime self tests
# ---------------------------------------------------------------------------

STRICT_FLAGS = ["-Wall", "-Werror", "-Wpedantic", "-std=c11"]


def compile_object(tmp_path, source):
    obj = tmp_path / (Path(source).stem + ".o")
    result = subprocess.run([GCC, *STRICT_FLAGS, "-I", str(tmp_path),
                             "-c", str(source), "-o", str(obj)],
                            capture_output=True, text=True)
    assert result.returncode == 0, "gcc failed:\n%s" % result.stderr
    return obj


def compile_c(tmp_path, *sources, output="ccl_test"):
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
#include "ccl.h"

static int failures = 0;
#define CHECK(cond) do { \\
    if (!(cond)) { printf("FAIL line %d: %s\\n", __LINE__, #cond); failures++; } \\
} while (0)
#define CHECK_CLOSE(a, b) do { \\
    double _d = (double)(a) - (double)(b); \\
    if (_d < 0) { _d = -_d; } \\
    if (_d > 1e-9) { \\
        printf("FAIL line %d: %s (%.17g) != %s (%.17g)\\n", \\
               __LINE__, #a, (double)(a), #b, (double)(b)); failures++; } \\
} while (0)

static uint32_t log_ids[64];
static uint8_t log_dlcs[64];
static uint8_t log_data[64][64];
static int log_count = 0;

void ccl_transmit(uint32_t can_id, const uint8_t *data, uint8_t dlc)
{
    if (log_count < 64) {
        log_ids[log_count] = can_id;
        log_dlcs[log_count] = dlc;
        memcpy(log_data[log_count], data, dlc);
    }
    log_count++;
}

void check_bytes(const uint8_t *got, const uint8_t *exp, int n, const char *what)
{
    int i;
    for (i = 0; i < n; i++) {
        if (got[i] != exp[i]) {
            printf("FAIL %s byte %d: got %02x expected %02x\\n", what, i, got[i], exp[i]);
            failures++;
            return;
        }
    }
}
"""

HARNESS_EPILOG = """\
    if (failures == 0) {
        printf("ALL OK\\n");
    }
    return failures;
}
"""


@requires_gcc
@pytest.mark.parametrize("ecu,kwargs,integer_friendly", [
    (ECU, {}, False),
    (ECU, {"use_float": False}, True),
    (ECU, {"on_change": True}, False),
    (ECU, {"use_float": False, "on_change": True}, True),
    ("ListenOnly", {}, False),
    ("SpeakOnly", {}, False),
])
def test_generated_code_compiles_strict(tmp_path, ecu, kwargs, integer_friendly):
    model = createccl.build_model(build_matrix(integer_friendly=integer_friendly),
                                  ecu, "synthetic", **kwargs)
    write_generated(tmp_path, model)
    compile_object(tmp_path, tmp_path / "ccl.c")
    # header must be self-contained
    result = subprocess.run([GCC, *STRICT_FLAGS, "-fsyntax-only", "-x", "c",
                             str(tmp_path / "ccl.h")], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@requires_gcc
def test_c_roundtrip_float_mode(tmp_path):
    db = build_matrix()
    model = createccl.build_model(db, ECU, "synthetic")
    write_generated(tmp_path, model)

    status = frame_by_name(db, "Status")
    fd = frame_by_name(db, "FdFrame")
    mux = frame_by_name(db, "Mux")
    event = frame_by_name(db, "Event")

    status_values = {"IntelU8": 0xA5, "MotorolaS12": -51.0,
                     "IntelS16": 25.5, "IntelU16b": 0xBEEF}
    fd_values = {"FdU64": 0x00020304050607 * 2.0, "FdMotorola": 0xABCDE * 0.25}
    mux_g0_values = {"Muxer": 0, "Group0Sig": 0x11, "AlwaysSig": 0x22}
    mux_g1_values = {"Muxer": 1, "Group1Sig": -5, "AlwaysSig": 0x22}
    event_values = {"EventSig": 0x42}

    exp_status = core_bytes(status, status_values)
    exp_fd = core_bytes(fd, fd_values)
    exp_mux_g0 = core_bytes(mux, mux_g0_values)
    exp_mux_g1 = core_bytes(mux, mux_g1_values)
    exp_event = core_bytes(event, event_values)

    harness = HARNESS_PREAMBLE + "\n".join([
        c_array("exp_status", exp_status),
        c_array("exp_fd", exp_fd),
        c_array("exp_mux_g0", exp_mux_g0),
        c_array("exp_mux_g1", exp_mux_g1),
        c_array("exp_event", exp_event),
        "static const uint32_t exp_seq[7] = { 0x100u, 0x800001abu, 0x800001abu, "
        "0x100u, 0x800001abu, 0x100u, 0x800001abu };",
        "",
        "int main(void)",
        "{",
        "    uint8_t buf[64];",
        "    uint8_t dlc;",
        "    int i;",
        "",
        "    /* Status: encode matches core, decode roundtrip */",
        "    ccl_tx_Status.IntelU8 = 0xA5;",
        "    ccl_tx_Status.MotorolaS12 = -51.0;",
        "    ccl_tx_Status.IntelS16 = 25.5;",
        "    ccl_tx_Status.IntelU16b = 0xBEEF;",
        "    ccl_encode_Status(&ccl_tx_Status, buf, &dlc);",
        "    CHECK(dlc == 8u);",
        "    check_bytes(buf, exp_status, 8, \"Status\");",
        "    processFrame(0x100u, buf, dlc);",
        "    CHECK_CLOSE(ccl_rx_Status.IntelU8, 0xA5);",
        "    CHECK_CLOSE(ccl_rx_Status.MotorolaS12, -51.0);",
        "    CHECK_CLOSE(ccl_rx_Status.IntelS16, 25.5);",
        "    CHECK_CLOSE(ccl_rx_Status.IntelU16b, 0xBEEF);",
        "",
        "    /* unknown ID and too-small DLC are ignored */",
        "    ccl_rx_Status.IntelU8 = 77.0;",
        "    processFrame(0x999u, buf, 8u);",
        "    CHECK_CLOSE(ccl_rx_Status.IntelU8, 77.0);",
        "    processFrame(0x100u, buf, 4u);",
        "    CHECK_CLOSE(ccl_rx_Status.IntelU8, 77.0);",
        "",
        "    /* CAN FD frame with 64 bit signal and extended ID */",
        "    ccl_tx_FdFrame.FdU64 = 0x00020304050607 * 2.0;",
        "    ccl_tx_FdFrame.FdMotorola = 0xABCDE * 0.25;",
        "    ccl_encode_FdFrame(&ccl_tx_FdFrame, buf, &dlc);",
        "    CHECK(dlc == 16u);",
        "    check_bytes(buf, exp_fd, 16, \"FdFrame\");",
        "    processFrame(0x80000000u | 0x1ABu, buf, dlc);",
        "    CHECK_CLOSE(ccl_rx_FdFrame.FdU64, 0x00020304050607 * 2.0);",
        "    CHECK_CLOSE(ccl_rx_FdFrame.FdMotorola, 0xABCDE * 0.25);",
        "",
        "    /* multiplexed frame, both groups */",
        "    ccl_tx_Mux.Muxer = 0;",
        "    ccl_tx_Mux.Group0Sig = 0x11;",
        "    ccl_tx_Mux.AlwaysSig = 0x22;",
        "    ccl_encode_Mux(&ccl_tx_Mux, buf, &dlc);",
        "    check_bytes(buf, exp_mux_g0, 8, \"MuxG0\");",
        "    processFrame(0x200u, buf, dlc);",
        "    CHECK_CLOSE(ccl_rx_Mux.Muxer, 0);",
        "    CHECK_CLOSE(ccl_rx_Mux.Group0Sig, 0x11);",
        "    CHECK_CLOSE(ccl_rx_Mux.AlwaysSig, 0x22);",
        "    ccl_tx_Mux.Muxer = 1;",
        "    ccl_tx_Mux.Group1Sig = -5;",
        "    ccl_tx_Mux.AlwaysSig = 0x22;",
        "    ccl_encode_Mux(&ccl_tx_Mux, buf, &dlc);",
        "    check_bytes(buf, exp_mux_g1, 8, \"MuxG1\");",
        "    processFrame(0x200u, buf, dlc);",
        "    CHECK_CLOSE(ccl_rx_Mux.Muxer, 1);",
        "    CHECK_CLOSE(ccl_rx_Mux.Group1Sig, -5);",
        "    CHECK_CLOSE(ccl_rx_Mux.AlwaysSig, 0x22);",
        "",
        "    /* event frame sent on demand */",
        "    log_count = 0;",
        "    ccl_tx_Event.EventSig = 0x42;",
        "    ccl_send_Event();",
        "    CHECK(log_count == 1);",
        "    CHECK(log_ids[0] == 0x300u);",
        "    check_bytes(log_data[0], exp_event, 8, \"Event\");",
        "",
        "    /* cyclic scheduler with time warp */",
        "    log_count = 0;",
        "    ccl_cyclic_tx(0u);",
        "    CHECK(log_count == 2);",
        "    ccl_cyclic_tx(49u);",
        "    CHECK(log_count == 2);",
        "    ccl_cyclic_tx(50u);",
        "    CHECK(log_count == 3);",
        "    ccl_cyclic_tx(99u);",
        "    CHECK(log_count == 3);",
        "    ccl_cyclic_tx(100u);",
        "    CHECK(log_count == 5);",
        "    ccl_cyclic_tx(250u);",
        "    CHECK(log_count == 7);",
        "    for (i = 0; i < 7; i++) {",
        "        CHECK(log_ids[i] == exp_seq[i]);",
        "    }",
        "    CHECK(log_dlcs[0] == 8u);",
        "    CHECK(log_dlcs[1] == 16u);",
        "",
        HARNESS_EPILOG,
    ])
    (tmp_path / "harness.c").write_text(harness, encoding="utf-8")
    exe = compile_c(tmp_path, tmp_path / "ccl.c", tmp_path / "harness.c")
    result = run_exe(exe)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ALL OK" in result.stdout


@requires_gcc
def test_c_roundtrip_integer_mode(tmp_path):
    db = build_matrix(integer_friendly=True)
    model = createccl.build_model(db, ECU, "synthetic", use_float=False)
    write_generated(tmp_path, model)

    status = frame_by_name(db, "Status")
    exp_status = core_bytes(status, {"IntelU8": 0xA5, "MotorolaS12": -51.0,
                                     "IntelS16": 25.5, "IntelU16b": 0xBEEF})

    harness = HARNESS_PREAMBLE + "\n".join([
        c_array("exp_status", exp_status),
        "",
        "int main(void)",
        "{",
        "    uint8_t buf[64];",
        "    uint8_t dlc;",
        "",
        "    /* scale defines match factor/offset decimals */",
        "    CHECK(CCL_SCALE_Status_IntelU8 == 1u);",
        "    CHECK(CCL_SCALE_Status_MotorolaS12 == 10u);",
        "    CHECK(CCL_SCALE_Status_IntelS16 == 10u);",
        "    CHECK(CCL_SCALE_Status_IntelU16b == 1u);",
        "",
        "    /* fields hold physical value * scale */",
        "    ccl_tx_Status.IntelU8 = 0xA5;",
        "    ccl_tx_Status.MotorolaS12 = -510;",
        "    ccl_tx_Status.IntelS16 = 255;",
        "    ccl_tx_Status.IntelU16b = 0xBEEF;",
        "    ccl_encode_Status(&ccl_tx_Status, buf, &dlc);",
        "    check_bytes(buf, exp_status, 8, \"Status\");",
        "    processFrame(0x100u, buf, dlc);",
        "    CHECK(ccl_rx_Status.IntelU8 == 0xA5);",
        "    CHECK(ccl_rx_Status.MotorolaS12 == -510);",
        "    CHECK(ccl_rx_Status.IntelS16 == 255);",
        "    CHECK(ccl_rx_Status.IntelU16b == 0xBEEF);",
        "",
        "    /* integer division rounds to nearest, ties away from zero */",
        "    ccl_tx_Status.MotorolaS12 = -503;",
        "    ccl_encode_Status(&ccl_tx_Status, buf, &dlc);",
        "    processFrame(0x100u, buf, dlc);",
        "    CHECK(ccl_rx_Status.MotorolaS12 == -505);",
        "",
        HARNESS_EPILOG,
    ])
    (tmp_path / "harness.c").write_text(harness, encoding="utf-8")
    exe = compile_c(tmp_path, tmp_path / "ccl.c", tmp_path / "harness.c")
    result = run_exe(exe)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ALL OK" in result.stdout


@requires_gcc
def test_c_on_change_callbacks(tmp_path):
    db = build_matrix()
    model = createccl.build_model(db, ECU, "synthetic", on_change=True)
    write_generated(tmp_path, model)

    status = frame_by_name(db, "Status")
    mux = frame_by_name(db, "Mux")
    status_bytes = core_bytes(status, {"IntelU8": 0xA5, "MotorolaS12": -51.0,
                                       "IntelS16": 25.5, "IntelU16b": 0xBEEF})
    status_bytes_v2 = core_bytes(status, {"IntelU8": 0x5A, "MotorolaS12": -51.0,
                                          "IntelS16": 25.5, "IntelU16b": 0xBEEF})
    mux_g0 = core_bytes(mux, {"Muxer": 0, "Group0Sig": 0x11, "AlwaysSig": 0x22})
    mux_g1 = core_bytes(mux, {"Muxer": 1, "Group1Sig": -5, "AlwaysSig": 0x22})
    mux_g1_v2 = core_bytes(mux, {"Muxer": 1, "Group1Sig": -5, "AlwaysSig": 0x33})

    definitions = []
    for frame_view in model.rx_frames:
        for signal_view in frame_view.signals:
            tag = "%s_%s" % (frame_view.name, signal_view.name)
            definitions.append("static int count_%s = 0;" % tag)
            definitions.append("static double last_%s = 0;" % tag)
            definitions.append(
                "void %s(double value) { count_%s++; last_%s = value; }"
                % (signal_view.callback, tag, tag))

    harness = HARNESS_PREAMBLE + "\n".join([
        *definitions,
        c_array("status_bytes", status_bytes),
        c_array("status_bytes_v2", status_bytes_v2),
        c_array("mux_g0", mux_g0),
        c_array("mux_g1", mux_g1),
        c_array("mux_g1_v2", mux_g1_v2),
        "",
        "int main(void)",
        "{",
        "    /* first decode of a signal never fires its callback */",
        "    processFrame(0x100u, status_bytes, 8u);",
        "    CHECK(count_Status_IntelU8 == 0);",
        "    CHECK(count_Status_MotorolaS12 == 0);",
        "    CHECK(count_Status_IntelS16 == 0);",
        "    CHECK(count_Status_IntelU16b == 0);",
        "    /* identical frame again: no change, no callback */",
        "    processFrame(0x100u, status_bytes, 8u);",
        "    CHECK(count_Status_IntelU8 == 0);",
        "    /* changed signal fires exactly its own callback */",
        "    processFrame(0x100u, status_bytes_v2, 8u);",
        "    CHECK(count_Status_IntelU8 == 1);",
        "    CHECK_CLOSE(last_Status_IntelU8, 0x5A);",
        "    CHECK(count_Status_MotorolaS12 == 0);",
        "    CHECK(count_Status_IntelS16 == 0);",
        "    CHECK(count_Status_IntelU16b == 0);",
        "",
        "    /* multiplexed frame */",
        "    processFrame(0x200u, mux_g0, 8u);",
        "    CHECK(count_Mux_Muxer == 0);",
        "    CHECK(count_Mux_Group0Sig == 0);",
        "    CHECK(count_Mux_AlwaysSig == 0);",
        "    processFrame(0x200u, mux_g1, 8u);",
        "    CHECK(count_Mux_Muxer == 1);",
        "    CHECK_CLOSE(last_Mux_Muxer, 1);",
        "    CHECK(count_Mux_Group1Sig == 0);  /* first decode of this signal */",
        "    CHECK(count_Mux_Group0Sig == 0);  /* not active in group 1 */",
        "    CHECK(count_Mux_AlwaysSig == 0);  /* unchanged */",
        "    processFrame(0x200u, mux_g1_v2, 8u);",
        "    CHECK(count_Mux_AlwaysSig == 1);",
        "    CHECK_CLOSE(last_Mux_AlwaysSig, 0x33);",
        "    CHECK(count_Mux_Muxer == 1);",
        "",
        HARNESS_EPILOG,
    ])
    (tmp_path / "harness.c").write_text(harness, encoding="utf-8")
    exe = compile_c(tmp_path, tmp_path / "ccl.c", tmp_path / "harness.c")
    result = run_exe(exe)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ALL OK" in result.stdout


@requires_gcc
def test_c_real_dbc_tx_side(tmp_path):
    """Encode side generated from a real DBC matches core byte for byte."""
    dbs = canmatrix.formats.loadp(str(DBC_MUX))
    db = next(iter(dbs.values()))
    model = createccl.build_model(db, "TEST_ECU", DBC_MUX.name)
    write_generated(tmp_path, model)

    cases = []
    float_frame = frame_by_name(db, "testFrameFloat")
    cases.append(("testFrameFloat", {"floatSignal1": 1.5, "floatSignal2": -2.25}))
    mux_frame = frame_by_name(db, "muxTestFrame")
    cases.append(("muxTestFrame", {"myMuxer": 0, "muxSig1": 0x38, "muxSig2": 0x63,
                                   "muxSig3": 0x8A, "muxSig4": 0x3F, "muxSig9": 0x20}))
    cases.append(("muxTestFrame", {"myMuxer": 1, "muxSig5": -6, "muxSig6": 0x18,
                                   "muxSig7": 0x0C, "muxSig8": -8, "muxSig9": 0x20}))
    frame1 = frame_by_name(db, "testFrame1")
    cases.append(("testFrame1", {"sig0": 1, "sig1": 2, "sig2": 3, "sig3": 4, "sig4": 5,
                                  "sig5": 6, "sig6": 7, "sig7": 8, "sig8": 9,
                                  "sig9": 10, "sig10": 11}))

    lines = [HARNESS_PREAMBLE]
    main_lines = ["int main(void)", "{", "    uint8_t buf[64];", "    uint8_t dlc;", ""]
    for index, (frame_name, values) in enumerate(cases):
        frame = frame_by_name(db, frame_name)
        expected = core_bytes(frame, values)
        view = next(f for f in model.tx_frames if f.name == frame_name)
        lines.append(c_array("exp_%d" % index, expected))
        main_lines.append("    /* %s case %d */" % (frame_name, index))
        for sig_name, value in values.items():
            sig_view = next(s for s in view.signals if s.name == sig_name)
            main_lines.append("    ccl_tx_%s.%s = %r;" % (frame_name, sig_view.name, value))
        main_lines.append("    ccl_encode_%s(&ccl_tx_%s, buf, &dlc);" % (frame_name, frame_name))
        main_lines.append("    CHECK(dlc == %du);" % frame.size)
        main_lines.append("    check_bytes(buf, exp_%d, %d, \"%s_%d\");"
                          % (index, frame.size, frame_name, index))
        main_lines.append("")
    main_lines.append(HARNESS_EPILOG)
    harness = "\n".join(lines + main_lines)
    (tmp_path / "harness.c").write_text(harness, encoding="utf-8")
    exe = compile_c(tmp_path, tmp_path / "ccl.c", tmp_path / "harness.c")
    result = run_exe(exe)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ALL OK" in result.stdout


@requires_gcc
def test_c_real_dbc_rx_side(tmp_path):
    """Decode side generated from a real DBC matches core values."""
    dbs = canmatrix.formats.loadp(str(DBC_MUX))
    db = next(iter(dbs.values()))
    model = createccl.build_model(db, "CCL_TEST", DBC_MUX.name)
    write_generated(tmp_path, model)

    lines = [HARNESS_PREAMBLE]
    main_lines = ["int main(void)", "{"]
    cases = []

    float_frame = frame_by_name(db, "testFrameFloat")
    float_bytes = core_bytes(float_frame, {"floatSignal1": 1.5, "floatSignal2": -2.25})
    cases.append((float_frame, float_bytes, ["floatSignal1", "floatSignal2"]))

    mux_frame = frame_by_name(db, "muxTestFrame")
    g0_bytes = core_bytes(mux_frame, {"myMuxer": 0, "muxSig1": 0x38, "muxSig2": 0x63,
                                      "muxSig3": 0x8A, "muxSig4": 0x3F, "muxSig9": 0x20})
    cases.append((mux_frame, g0_bytes,
                  ["myMuxer", "muxSig1", "muxSig2", "muxSig3", "muxSig4", "muxSig9"]))
    g1_bytes = core_bytes(mux_frame, {"myMuxer": 1, "muxSig5": -6, "muxSig6": 0x18,
                                      "muxSig7": 0x0C, "muxSig8": -8, "muxSig9": 0x20})
    cases.append((mux_frame, g1_bytes,
                  ["myMuxer", "muxSig5", "muxSig6", "muxSig7", "muxSig8", "muxSig9"]))

    frame1 = frame_by_name(db, "testFrame1")
    frame1_bytes = core_bytes(frame1, {"sig%d" % i: i for i in range(11)})
    cases.append((frame1, frame1_bytes, ["sig%d" % i for i in range(11)]))

    for index, (frame, data, signal_names) in enumerate(cases):
        view = next(f for f in model.rx_frames if f.name == frame.name)
        decoded = frame.unpack(data)
        lines.append(c_array("data_%d" % index, data))
        main_lines.append("    /* %s case %d */" % (frame.name, index))
        main_lines.append("    processFrame(%su, data_%d, %du);"
                          % (view.can_id_c[:-1], index, frame.size))
        for sig_name in signal_names:
            sig_view = next(s for s in view.signals if s.name == sig_name)
            expected = float(decoded[sig_name].phys_value)
            main_lines.append("    CHECK_CLOSE(ccl_rx_%s.%s, %r);"
                              % (frame.name, sig_view.name, expected))
        main_lines.append("")
    main_lines.append(HARNESS_EPILOG)
    harness = "\n".join(lines + main_lines)
    (tmp_path / "harness.c").write_text(harness, encoding="utf-8")
    exe = compile_c(tmp_path, tmp_path / "ccl.c", tmp_path / "harness.c")
    result = run_exe(exe)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ALL OK" in result.stdout
