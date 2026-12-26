import os
import sys
import tempfile

import pytest

import canmatrix.compare
import canmatrix.formats
from canmatrix.utils import arbitration_id_converter
from canmatrix._canmatrix import CanMatrix
from canmatrix.Signal import Signal
from canmatrix.Frame import Frame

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
        args = [sys.executable, "-m", "canmatrix.cli.compare"] + list(args)
        return testdir.run(*args)
    return do_run

def test_silent(tmpdir, run):
    inputFile1 = str(here / "dbc" / "test_frame_decoding.dbc")
    inputFile2 = str(here / "arxml" / "ARXML_min_max.arxml")

    normal_result = run(inputFile1, inputFile2)
    silent_result = run("-s", inputFile1, inputFile2)
    assert len(normal_result.errlines) > len(silent_result.errlines)
    assert len(normal_result.outlines) == len(silent_result.outlines)

def test_verbose(tmpdir, run):
    inputFile1 = str(here / "dbc" / "test_frame_decoding.dbc")
    inputFile2 = str(here / "arxml" / "ARXML_min_max.arxml")

    normal_result = run(inputFile1, inputFile2)
    verbose_result = run("-vv", inputFile1, inputFile2)
    assert len(normal_result.errlines) + len(normal_result.outlines) < len(verbose_result.errlines) + len(verbose_result.outlines)

def create_dbc():
    outFile1 = tmp_dir + "/output_cli_compare_tmpa.dbc"
    outFile2 = tmp_dir + "/output_cli_compare_tmpb.dbc"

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
    mySignal.add_values(1, "one")
    db = CanMatrix()
    db.add_frame(myFrame)
    canmatrix.formats.dumpp({"": db}, outFile1, dbcExportEncoding='iso-8859-1',
                            dbcExportCommentEncoding='iso-8859-1')

    db.add_frame_defines("myAttribute", "INT -5 10")
    db.add_signal_defines("mySignalAttribute", 'INT 0 65535')
    mySignal.add_attribute("mySignalAttribute", "7")
    myFrame.add_attribute("myAttribute", "42")
    mySignal.add_values(2, "two")
    myFrame.comment = "my Frame Comment"
    mySignal.comment = "my Signal Comment"
    canmatrix.formats.dumpp({"": db}, outFile2, dbcExportEncoding='iso-8859-1',
                            dbcExportCommentEncoding='iso-8859-1')
    return outFile1, outFile2

def test_frames(tmpdir, run):
    (inputFile1, inputFile2) = create_dbc()

    result = run("--frames", inputFile1, inputFile2)
    for line in result.outlines:
        assert line.startswith("Frames")

def test_float_and_fd_flags(tmp_path, run):
    one = tmp_path / "one.dbc"
    two = tmp_path / "two.dbc"
    for path, is_fd, is_float in ((one, False, False), (two, True, True)):
        db = canmatrix.CanMatrix()
        frame = canmatrix.Frame("frame", arbitration_id=canmatrix.ArbitrationId(1), size=8, is_fd=is_fd)
        frame.add_signal(canmatrix.Signal("signal", size=32, is_float=is_float, min=0, max=1))
        db.add_frame(frame)
        canmatrix.formats.dumpp({"": db}, str(path))

    output = run(str(one), str(two)).stdout.str()

    assert "fd-Flag: 0" in output
    assert "float changed" in output


def test_attributes(tmpdir, run):
    (inputFile1, inputFile2) = create_dbc()

    reference = run(inputFile1, inputFile2)
    result = run("--attributes", inputFile1, inputFile2)
    assert len(reference.errlines) + len(reference.outlines) < len(result.errlines) + len(result.outlines)
    assert "ATTRIBUTES" not in "".join(reference.outlines)
    assert "ATTRIBUTES" in "".join(result.outlines)

def test_value_tables(tmpdir, run):
    (inputFile1, inputFile2) = create_dbc()

    reference = run(inputFile1, inputFile2)
    result = run("--valueTable", inputFile1, inputFile2)
    assert len(reference.errlines) + len(reference.outlines) > len(result.errlines) + len(result.outlines)
    assert "Valuetable" in "".join(reference.outlines)
    assert "Valuetable" not in "".join(result.outlines)

def test_comments(tmpdir, run):
    (inputFile1, inputFile2) = create_dbc()
    reference = run(inputFile1, inputFile2)
    result = run("--comments", inputFile1, inputFile2)
    assert len(reference.errlines) + len(reference.outlines) < len(result.errlines) + len(result.outlines)
    assert "comment:" not in "".join(reference.outlines)
    assert "comment:" in "".join(result.outlines)
    assert "my Signal Comment" in "".join(result.outlines)


@pytest.mark.parametrize("old, new", [(None, "new"), ("old", None)])
def test_added_and_removed_signal_comment(old, new):
    result = canmatrix.compare.compare_signal(Signal("s", comment=old), Signal("s", comment=new))
    changes = [child.changes for child in result.children if child.type == "comment"]
    assert changes == [[old or "", new or ""]]

