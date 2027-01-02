# -*- coding: utf-8 -*-
import os
import sys
import tempfile

import pytest
import canmatrix.formats

from canmatrix.ArbitrationId import ArbitrationId
from canmatrix.utils import arbitration_id_converter
from canmatrix.Frame import Frame
from canmatrix.Signal import Signal
from canmatrix._canmatrix import CanMatrix

try:
    from pathlib import Path
except ImportError:
    from pathlib2 import Path

pytest_plugins = ["pytester"]
here = Path(__file__).parent / "files"
tmp_dir = tempfile.mkdtemp()


@pytest.fixture
def run(testdir):
    def do_run(*args):
        args = [sys.executable, "-m", "canmatrix.cli.convert"] + list(args)
        return testdir.run(*args)
    return do_run

def test_silent(tmpdir, run):
    inputFile = str(here / "dbc" / "test_frame_decoding.dbc")

    normal_result = run(inputFile, "tmp.dbc")
    silent_result = run("-s", inputFile, "tmp.dbc")
    assert len(normal_result.errlines) > len(silent_result.errlines)

def test_verbose(tmpdir, run):
    inputFile = str(here / "arxml" / "ARXML_min_max.arxml")

    normal_result = run(inputFile, "tmp.dbc")
    verbose_result = run("-vv", inputFile, "tmp.dbc")
    assert len(normal_result.errlines) + len(normal_result.outlines) < len(verbose_result.errlines) + len(verbose_result.outlines)

def test_force_output_format(tmpdir, run):
    inputFile = str(here / "dbc" / "test_frame_decoding.dbc")
    outFile = tmp_dir + "/cli_convert_test_force.tmp"

    normal_result = run("-vv", "-f", "dbc", inputFile, outFile)
    assert 'INFO - convert - Export Done' in normal_result.errlines[-1]

    with open(outFile, "r") as fd:
        first_line = fd.readline()
        assert first_line == 'VERSION "created by canmatrix"\n'

def test_force_input_format(tmpdir, run):
    inputFile = tmp_dir + "/cli_convert_test_force.tmp"

    normal_result = run("-i", "dbc", inputFile, "tmp.dbc")
    assert 'INFO - convert - Export Done' in normal_result.errlines[-1]

def create_dbc_with_special_char():
    outFile = tmp_dir + "/output_cli_convert_tmp.dbc"

    myFrame = Frame("testFrame1", 
                              arbitration_id=arbitration_id_converter(0x123), 
                              size=8, 
                              transmitters=["testBU"])
    mySignal = Signal("someTestSignal",
                      size=11,
                      is_little_endian=False,
                      is_signed=False,
                      factor=5.0,
                      offset=1.0,
                      min=0,
                      max=500,
                      unit=u"specialCharUnit°$",  # .decode("utf-8"),
                      receivers=["recBU"])
    myFrame.add_signal(mySignal)

    db = CanMatrix()
    db.add_frame(myFrame)
    db.add_frame_defines("SomeUnneededDefine", 'INT 0 65535')
    canmatrix.formats.dumpp({"": db},
                            outFile, 
                            dbcExportEncoding='iso-8859-1',
                            dbcExportCommentEncoding='iso-8859-1')
    return outFile

def test_ignore_encoding_errors(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    normal_result = run("--ignoreEncodingErrors", "--dbcExportEncoding", "ascii", inputFile, "tmp2.dbc")
    assert 'INFO - convert - Export Done' in normal_result.errlines[-1]

def test_delete_obsolete_defines(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    deleted_result = run("--deleteObsoleteDefines", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"SomeUnneededDefine" not in content
    normal_result = run(inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"SomeUnneededDefine" in content

def test_delete_ecu(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    deleted_result = run("--deleteEcu", "testBU", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"testBU" not in content

def test_rename_ecu(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    deleted_result = run("--renameEcu", "testBU:renamedECU", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"testBU" not in content
        assert b"renamedECU" in content

def test_delete_signal(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    deleted_result = run("--deleteSignal", "someTestSignal", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"someTestSignal" not in content

def test_rename_signal(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    deleted_result = run("--renameSignal", "someTestSignal:renamedSignal", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"someTestSignal" not in content
        assert b"renamedSignal" in content

def test_delete_frame(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    deleted_result = run("--deleteFrame", "testFrame1", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "r") as fd:
        content = fd.read()
        assert "testFrame1" not in content

def test_rename_frame(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    deleted_result = run("--renameFrame", "testFrame1:renamedFrame", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"testFrame1" not in content
        assert b"renamedFrame" in content

def test_add_frame_receiver(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    deleted_result = run("--addFrameReceiver", "testFrame1:newECU", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"recBU,newECU" in content

def test_change_frame_id(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    deleted_result = run("--changeFrameId", "291:666", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"BO_ 666" in content

def test_change_frame_id_of_missing_frame(tmpdir, run):
    result = run("--changeFrameId", "5:666", create_dbc(), "tmp2.dbc")
    assert any("frame with id 5 not found" in line for line in result.errlines)

@pytest.mark.parametrize("change, expected", [
    ("419361024:419361280", {"extended": (0x18FEF200, True), "extendedLow": (0x123, True), "standard": (0x123, False)}),
    ("2566844672:2566844928", {"extended": (0x18FEF200, True), "extendedLow": (0x123, True), "standard": (0x123, False)}),
    ("2147483939:419361280", {"extended": (0x18FEF100, True), "extendedLow": (0x18FEF200, True), "standard": (0x123, False)}),
    ("419361024:666", {"extended": (666, True), "extendedLow": (0x123, True), "standard": (0x123, False)}),
    ("291:419361280", {"extended": (0x18FEF100, True), "extendedLow": (0x123, True), "standard": (0x18FEF200, True)}),
    ("291:666", {"extended": (0x18FEF100, True), "extendedLow": (0x123, True), "standard": (666, False)}),
])
def test_change_frame_id_of_extended_frame(tmpdir, run, change, expected):
    matrix = CanMatrix()
    for name, frame_id, extended in (
        ("extended", 0x18FEF100, True), ("extendedLow", 0x123, True), ("standard", 0x123, False)
    ):
        matrix.add_frame(Frame(name, arbitration_id=ArbitrationId(frame_id, extended=extended), size=8))
    input_file = str(tmpdir / "input.dbc")
    output_file = str(tmpdir / "output.dbc")
    canmatrix.formats.dumpp({"": matrix}, input_file)

    result = run("--changeFrameId", change, input_file, output_file)

    assert result.ret == 0
    changed = canmatrix.formats.loadp_flat(output_file)
    assert {f.name: (f.arbitration_id.id, f.arbitration_id.extended) for f in changed.frames} == expected


def test_set_frame_fd(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    deleted_result = run("--setFrameFd", "testFrame1", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b'BA_ "VFrameFormat" BO_ 291 14' in content
    deleted_result = run("--unsetFrameFd", "testFrame1", "tmp2.dbc", "tmp3.dbc")
    with open("tmp3.dbc", "rb") as fd:
        content = fd.read()
        assert b'BA_ "VFrameFormat" BO_ 291 14' not in content

def test_recalc_dlc(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    result = run("--recalcDLC", "max", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"testFrame1: 8" in content

    result = run("--recalcDLC", "force", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"testFrame1: 2" in content

def test_recalc_dlc_of_pdu_containers(tmpdir, run):
    inputFile = str(here / "arxml" / "ARXMLContainerTest.arxml")
    result = run("--recalcDLC", "force", inputFile, "tmp2.dbc")
    assert result.ret == 0
    frame = canmatrix.formats.loadp_flat("tmp2_New_CanCluster.dbc").frame_by_name("Trame4PDUS")
    # 4 PDUs with 4 bytes of header each and 1 + 2 + 1 + 1 bytes of data
    assert frame.size == 21

def test_skip_long_dlc(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    result = run("--skipLongDlc", "7", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "r") as fd:
        content = fd.read()
        assert "someTestSignal" not in content

def test_cut_long_frames(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    result = run("--cutLongFrames", "1", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "r") as fd:
        content = fd.read()
        assert "someTestSignal" not in content
    result = run("--cutLongFrames", "2", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"someTestSignal" in content

def test_copy_signals(tmpdir, run):
    inputFile = create_dbc_with_special_char()
    result = run("--signals", "someTestSignal", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"someTestSignal" in content
        assert b"VECTOR__INDEPENDENT_SIG_MSG" in content

@pytest.mark.parametrize("extension", ["dbc", "dbf"])
def test_copy_signals_with_enum_attribute(tmpdir, run, extension):
    matrix = canmatrix.CanMatrix()
    matrix.add_signal_defines("GenSigSendType", 'ENUM "Cyclic","On Change","None"')
    frame = Frame("testFrame", arbitration_id=arbitration_id_converter(0x123), size=8)
    signal = Signal("someTestSignal", size=8)
    signal.add_attribute("GenSigSendType", "On Change")
    frame.add_signal(signal)
    matrix.add_frame(frame)
    canmatrix.formats.dumpp({"": matrix}, "tmp." + extension)

    result = run("--signals", "someTestSignal", "tmp." + extension, "tmp2." + extension)
    assert result.ret == 0
    # free signals are loaded in a frame of their own
    frame = canmatrix.formats.loadp_flat("tmp2." + extension).frames[0]
    assert frame.signal_by_name("someTestSignal").attributes["GenSigSendType"] == "On Change"

def create_dbc(additionalReceiver = []):
    tmp_dir = tempfile.mkdtemp()
    outFile = tmp_dir + "/output_cli_convert_tmpb.dbc"

    myFrame = Frame("testFrame3", arbitration_id=arbitration_id_converter(0x124), size=8, transmitters=["testBU"])
    mySignal = Signal("someTestSignal",
                      size=11,
                      is_little_endian=False,
                      is_signed=False,
                      factor=5.0,
                      offset=1.0,
                      min=0,
                      max=500,
                      receivers=["recBU"])
    myFrame.add_signal(mySignal)
    myFrame2 = Frame("testFrame2", arbitration_id=arbitration_id_converter(0x125), size=8, transmitters=["testBU2"])
    myFrame2.add_attribute("myAttribute", "42")
    mySignal2 = Signal("someTestSignal2",
                      start_bit=15,
                      size=11,
                      is_little_endian=False,
                      is_signed=False,
                      factor=5.0,
                      offset=1.0,
                      min=0,
                      max=500,
                      receivers=["recBU2"] + additionalReceiver)
    myFrame2.add_signal(mySignal2)
    mySignal3 = Signal("zeroSignal",
                      start_bit=20,
                      size=0,
                      is_little_endian=False,
                      is_signed=False,
                      factor=5.0,
                      offset=1.0,
                      min=0,
                      max=500,
                      receivers=["recBU2"])
    mySignal3.add_attribute("mySignalAttribute", "7")
    myFrame2.add_signal(mySignal3)

    db = CanMatrix()
    db.add_frame(myFrame)
    db.add_frame(myFrame2)
    db.add_frame_defines("myAttribute", "INT -5 10")
    db.add_signal_defines("mySignalAttribute", 'INT 0 65535')
    canmatrix.formats.dumpp({"": db}, outFile, dbcExportEncoding='iso-8859-1',
                            dbcExportCommentEncoding='iso-8859-1')
    return outFile

def test_copy_ecus(tmpdir, run):
    inputFile = create_dbc()
    result = run("--ecus", "testBU", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "r") as fd:
        content = fd.read()
        assert "testBU2" not in content
        assert "testBU" in content

def test_copy_ecus_rx(tmpdir, run):
    inputFile = create_dbc()
    result = run("--ecus", "recBU:rx", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "r") as fd:
        content = fd.read()
        assert "recBU2" not in content
        assert "recBU" in content

def test_copy_ecus_tx(tmpdir, run):
    inputFile = create_dbc(additionalReceiver = ["testBU"])
    result = run("--ecus", "testBU:tx", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "r") as fd:
        content = fd.read()
        assert "testFrame2" not in content
        assert "testFrame3" in content

def test_copy_ecus_direction_applies_to_one_ecu_only(tmpdir, run):
    inputFile = create_dbc()
    result = run("--ecus", "testBU:tx,recBU2", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "r") as fd:
        content = fd.read()
        assert "testFrame3" in content
        # recBU2 has no suffix, so its rx frame is copied as well
        assert "testFrame2" in content

@pytest.mark.parametrize("ecus", ["A:rx,B", "B,A:rx"])
def test_copy_ecus_keeps_receivers_of_all_selected_ecus(tmp_path, run, ecus):
    in_file = tmp_path / "in.dbc"
    in_file.write_text('BU_: A B C\n'
                       'BO_ 1 F1: 8 B\n SG_ s : 0|8@1+ (1,0) [0|255] "" A\n'
                       'BO_ 2 F2: 8 C\n SG_ t : 0|8@1+ (1,0) [0|255] "" B\n')
    out_file = tmp_path / "out.dbc"

    run(str(in_file), str(out_file), "--ecus=" + ecus)

    db = canmatrix.formats.loadp_flat(str(out_file))
    assert sorted(ecu.name for ecu in db.ecus) == ["A", "B", "C"]
    assert db.frame_by_name("F1").signal_by_name("s").receivers == ["A"]


def test_merge_ecu_keeps_receivers_of_target(tmp_path, run):
    in_file = tmp_path / "in.dbc"
    in_file.write_text('BU_: A B\nBO_ 1 F1: 8 B\n SG_ s : 0|8@1+ (1,0) [0|255] "" A\n')
    other_file = tmp_path / "other.dbc"
    other_file.write_text('BU_: C\nBO_ 2 F2: 8 C\n SG_ t : 0|8@1+ (1,0) [0|255] "" Vector__XXX\n')
    out_file = tmp_path / "out.dbc"

    run(str(in_file), str(out_file), "--merge=" + str(other_file) + ":ecu=C")

    db = canmatrix.formats.loadp_flat(str(out_file))
    assert sorted(ecu.name for ecu in db.ecus) == ["A", "B", "C"]
    assert db.frame_by_name("F1").signal_by_name("s").receivers == ["A"]


def test_copy_frames(tmpdir, run):
    inputFile = create_dbc()
    result = run("--frames", "testFrame3", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"testFrame2" not in content
        assert b"testFrame3" in content

@pytest.mark.parametrize("option", ["--frames=F1,unknown", "--merge=other.dbc:frame=unknown"])
def test_unknown_frame_name_is_reported(testdir, run, option):
    testdir.tmpdir.join("in.dbc").write('BU_: A\nBO_ 1 F1: 8 A\n')
    testdir.tmpdir.join("other.dbc").write('BU_: A\nBO_ 2 F2: 8 A\n')

    result = run(option, "in.dbc", "out.dbc")

    assert result.ret == 0
    result.stderr.fnmatch_lines(["*frame unknown not found*"])
    assert [frame.name for frame in canmatrix.formats.loadp_flat("out.dbc")] == ["F1"]

def test_delete_frame_attributes(tmpdir, run):
    inputFile = create_dbc()
    result = run("--deleteFrameAttributes", "myAttribute", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "r") as fd:
        content = fd.read()
        assert 'BA_ "myAttribute"' not in content

def test_delete_zero_signals(tmpdir, run):
    inputFile = create_dbc()
    result = run("--deleteZeroSignals", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "r") as fd:
        content = fd.read()
        assert 'zeroSignal' not in content

def test_delete_adjacent_zero_signals(testdir, run):
    frame = Frame("testFrame", arbitration_id=arbitration_id_converter(0x123), size=8)
    for name, size in [("firstSignal", 8), ("zeroA", 0), ("zeroB", 0), ("zeroC", 0), ("lastSignal", 8)]:
        frame.add_signal(Signal(name, start_bit=8, size=size))
    db = CanMatrix()
    db.add_frame(frame)
    canmatrix.formats.dumpp({"": db}, "in.dbc")

    result = run("--deleteZeroSignals", "in.dbc", "out.dbc")

    assert result.ret == 0
    frame = canmatrix.formats.loadp_flat("out.dbc").frame_by_name("testFrame")
    assert [signal.name for signal in frame.signals] == ["firstSignal", "lastSignal"]

@pytest.mark.parametrize("option, removed", [
    (["--deleteSignal", "lastSignal"], "lastSignal"),
    (["--cutLongFrames", "1"], "lastSignal"),
    (["--deleteZeroSignals"], "zeroSignal"),
])
def test_removed_signal_is_removed_from_signal_group(testdir, run, option, removed):
    names = ["firstSignal", "zeroSignal", "lastSignal"]
    frame = Frame("testFrame", arbitration_id=arbitration_id_converter(0x123), size=8)
    frame.add_signal(Signal("firstSignal", start_bit=0, size=8))
    frame.add_signal(Signal("zeroSignal", start_bit=8, size=0))
    frame.add_signal(Signal("lastSignal", start_bit=8, size=8))
    frame.add_signal_group("testGroup", 1, names)
    db = CanMatrix()
    db.add_frame(frame)
    canmatrix.formats.dumpp({"": db}, "in.dbc")

    result = run(*(option + ["in.dbc", "out.dbc"]))

    assert result.ret == 0
    frame = canmatrix.formats.loadp_flat("out.dbc").frame_by_name("testFrame")
    names.remove(removed)
    assert [signal.name for signal in frame.signals] == names
    assert [signal.name for signal in frame.signal_group_by_name("testGroup")] == names

def test_delete_signal_attributes(tmpdir, run):
    inputFile = create_dbc()
    result = run("--deleteSignalAttributes", "mySignalAttribute", inputFile, "tmp2.dbc")
    with open("tmp2.dbc", "r") as fd:
        content = fd.read()
        assert 'BA_ "mySignalAttribute"' not in content

def test_merge(tmpdir, run):
    inputFile1 = create_dbc_with_special_char()
    inputFile2 = create_dbc()

    result = run("--merge", inputFile1, inputFile2, "tmp2.dbc")
    with open("tmp2.dbc", "rb") as fd:
        content = fd.read()
        assert b"BO_ 291" in content
        assert b"BO_ 292" in content
        assert b"BO_ 293" in content

    result = run("--merge", inputFile1 + ":ecu=testBU", inputFile2, "tmp3.dbc")
    with open("tmp3.dbc", "rb") as fd:
        content = fd.read()
        assert b"BO_ 291" in content
        assert b"BO_ 292" in content
        assert b"BO_ 293" in content

    result = run("--merge", inputFile1 + ":frame=testFrame1", inputFile2, "tmp4.dbc")
    with open("tmp4.dbc", "rb") as fd:
        content = fd.read()
        assert b"BO_ 291" in content
        assert b"BO_ 292" in content
        assert b"BO_ 293" in content


def test_merge_frame_into_named_matrix(tmpdir, run):
    # the arxml matrix is keyed by its cluster name, the merged dbc by ""
    inputFile = str(here / "arxml" / "ARXML_min_max.arxml")
    mergeFile = str(here / "dbc" / "test.dbc")
    result = run("--merge", mergeFile + ":frame=testFrame1", inputFile, "tmp5.dbc")
    assert result.ret == 0
    with open("tmp5_New_CanCluster.dbc", "rb") as fd:
        content = fd.read()
        assert b"testFrame1" in content


@pytest.mark.parametrize(
    "module, command",
    [
        ("canmatrix.cli.convert", "cli_convert"),
        ("canmatrix.cli.compare", "cli_compare"),
    ],
)
def test_cli_no_duplicatie_options(
    module: str, command: str,
    recwarn: pytest.WarningsRecorder
) -> None:
    import importlib

    from click.testing import CliRunner

    module = importlib.import_module(module)
    cli = getattr(module, command)

    cli_runner = CliRunner()
    result = cli_runner.invoke(cli, ["--help"])

    assert result.exit_code == 0

    for warn in recwarn:
        if warn.category == UserWarning and "parameters should be unique" in str(
            warn.message
        ):
            pytest.fail(str(warn.message))


@pytest.fixture
def byte_base_dbc(tmp_path):
    source = tmp_path / "byte_base.dbc"
    source.write_text(
        'VERSION ""\n\nBU_: ECU\n\n'
        'BO_ 100 Frame: 8 ECU\n'
        ' SG_ LaterByte : 16|8@1+ (1,0) [0|255] "" ECU\n'
    )
    return source


def spreadsheet_signal_byte(path, file_format):
    if file_format == "xlsx":
        import openpyxl

        workbook = openpyxl.load_workbook(str(path), read_only=True)
        try:
            rows = list(workbook.active.iter_rows(values_only=True))
        finally:
            workbook.close()
    else:
        import xlrd

        workbook = xlrd.open_workbook(str(path))
        sheet = workbook.sheet_by_index(0)
        rows = [sheet.row_values(i) for i in range(sheet.nrows)]
        workbook.release_resources()
    return rows[1][rows[0].index("Signal Byte No.")]


@pytest.mark.parametrize("file_format", ["xls", "xlsx"])
def test_cli_zero_byte_base_round_trip(tmp_path, run, byte_base_dbc, file_format):
    spreadsheet = tmp_path / ("zero." + file_format)
    restored = tmp_path / "restored.dbc"
    result = run("--xlsExportByteBase", "0", str(byte_base_dbc), str(spreadsheet))
    assert result.ret == 0
    assert spreadsheet_signal_byte(spreadsheet, file_format) == 2

    result = run("--xlsImportByteBase", "0", str(spreadsheet), str(restored))
    assert result.ret == 0
    reloaded = canmatrix.formats.loadp(str(restored))[""]
    assert reloaded.frames[0].signals[0].start_bit == 16


@pytest.mark.parametrize("file_format", ["xls", "xlsx"])
def test_cli_independent_byte_bases(tmp_path, run, byte_base_dbc, file_format):
    one_based = tmp_path / ("one." + file_format)
    zero_based = tmp_path / ("zero." + file_format)
    assert run(str(byte_base_dbc), str(one_based)).ret == 0
    assert spreadsheet_signal_byte(one_based, file_format) == 3

    result = run(
        "--xlsImportByteBase", "1", "--xlsExportByteBase", "0",
        str(one_based), str(zero_based),
    )
    assert result.ret == 0
    assert spreadsheet_signal_byte(zero_based, file_format) == 2


@pytest.mark.parametrize("option", ["--xlsImportByteBase", "--xlsExportByteBase"])
@pytest.mark.parametrize("value", ["-1", "2"])
def test_cli_invalid_byte_base(tmp_path, run, byte_base_dbc, option, value):
    output = tmp_path / "invalid.xlsx"
    result = run(option, value, str(byte_base_dbc), str(output))
    assert result.ret != 0
    assert "Invalid value" in result.stderr.str()
    assert not output.exists()
