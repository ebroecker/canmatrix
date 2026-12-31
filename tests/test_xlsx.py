# -*- coding: utf-8 -*-
import pathlib

import pytest

import canmatrix.formats

here = pathlib.Path(__file__).parent / "files"


def test_xlsx_cycle_time_is_int():
    db = canmatrix.formats.loadp(str(here / "xlsx" / "test.xlsx"))[""]
    assert {fr.cycle_time for fr in db.frames} == {0, 100}
    assert all(isinstance(fr.cycle_time, int) for fr in db.frames)


def test_xlsx_to_dbc_with_cycle_time(tmp_path):
    db = canmatrix.formats.loadp(str(here / "xlsx" / "test.xlsx"))[""]
    canmatrix.formats.dumpp({"": db}, str(tmp_path / "out.dbc"))


def test_xlsx_keeps_first_signal_named_like_last_signal_of_previous_frame(tmp_path):
    db = canmatrix.CanMatrix()
    for arbitration_id in (0x100, 0x200):
        frame = canmatrix.Frame("Frame_%X" % arbitration_id, arbitration_id=arbitration_id, size=2)
        frame.add_signal(canmatrix.Signal("Counter", start_bit=0, size=8))
        db.add_frame(frame)
    canmatrix.formats.dumpp({"": db}, str(tmp_path / "out.xlsx"))
    db2 = canmatrix.formats.loadp(str(tmp_path / "out.xlsx"))[""]
    assert [(f.name, [s.name for s in f.signals]) for f in db2.frames] == [
        ("Frame_100", ["Counter"]), ("Frame_200", ["Counter"])]


@pytest.mark.parametrize("separate_lines", [True, False])
@pytest.mark.parametrize("size, values", [
    (1, {0: "off", 1: "on"}),
    (1, {1: "on"}),
    (8, {0: "off", 1: "state: on", 255: "not available"}),
    (8, {-1: "error", 0: "two\nlines"}),
])
def test_xlsx_keeps_value_table(tmp_path, size, values, separate_lines):
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=0x100, size=2)
    frame.add_signal(canmatrix.Signal("State", start_bit=0, size=size, is_signed=False, values=values))
    frame.add_signal(canmatrix.Signal("Counter", start_bit=8, size=8, is_signed=False))
    db.add_frame(frame)
    canmatrix.formats.dumpp({"": db}, str(tmp_path / "out.xlsx"), xlsValuesInSeperateLines=separate_lines)
    db2 = canmatrix.formats.loadp(str(tmp_path / "out.xlsx"))[""]
    state, counter = db2.frames[0].signals
    assert state.values == values
    assert counter.values == {}


def test_xlsx_keeps_transmitters_of_consecutive_frames_without_signals(tmp_path):
    db = canmatrix.CanMatrix()
    db.add_ecu(canmatrix.Ecu("Gateway"))
    for arbitration_id in (0x100, 0x200):
        db.add_frame(canmatrix.Frame("Frame_%X" % arbitration_id, arbitration_id=arbitration_id, transmitters=["Gateway"]))
    canmatrix.formats.dumpp({"": db}, str(tmp_path / "out.xlsx"))
    db2 = canmatrix.formats.loadp(str(tmp_path / "out.xlsx"))[""]
    assert [f.transmitters for f in db2.frames] == [["Gateway"], ["Gateway"]]


def test_xlsx_keeps_standard_and_extended_frame_with_same_id(tmp_path):
    db = canmatrix.CanMatrix()
    for name, extended in (("Std", False), ("Ext", True)):
        frame = canmatrix.Frame(name, arbitration_id=canmatrix.ArbitrationId(0x100, extended=extended), size=8)
        frame.add_signal(canmatrix.Signal(name + "_s", start_bit=0, size=8))
        db.add_frame(frame)
    canmatrix.formats.dumpp({"": db}, str(tmp_path / "out.xlsx"))
    db2 = canmatrix.formats.loadp(str(tmp_path / "out.xlsx"))[""]
    assert sorted((f.name, f.arbitration_id.extended) for f in db2.frames) == [("Ext", True), ("Std", False)]


def test_xlsx_export_min_max_none_and_set(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=0x100, size=8)
    # explicit None: the attrs defaults do not run, min/max stay None (the crash case)
    frame.add_signal(canmatrix.Signal("NoRange", start_bit=0, size=8, min=None, max=None))
    frame.add_signal(canmatrix.Signal("WithRange", start_bit=8, size=8, min=1, max=5))
    db.add_frame(frame)
    path = str(tmp_path / "out.xlsx")
    canmatrix.formats.dumpp({"": db}, path)  # crashed with TypeError on float(None) before

    workbook = openpyxl.load_workbook(path)
    cells = [cell.value for row in workbook.active.iter_rows() for cell in row]
    assert "NoRange" in cells
    # decision #1107: not specified -> empty cell; only the signal with set
    # min/max gets a range cell, and it is unchanged (same fix as xls.py #1113)
    range_cells = [cell for cell in cells if isinstance(cell, str) and ".." in cell]
    assert range_cells == ["1..5"]
