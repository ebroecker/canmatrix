# -*- coding: utf-8 -*-
import pathlib

import canmatrix.formats

here = pathlib.Path(__file__).parent / "files"


def test_xlsx_cycle_time_is_int():
    db = canmatrix.formats.loadp(str(here / "xlsx" / "test.xlsx"))[""]
    assert {fr.cycle_time for fr in db.frames} == {0, 100}
    assert all(isinstance(fr.cycle_time, int) for fr in db.frames)


def test_xlsx_to_dbc_with_cycle_time(tmp_path):
    db = canmatrix.formats.loadp(str(here / "xlsx" / "test.xlsx"))[""]
    canmatrix.formats.dumpp({"": db}, str(tmp_path / "out.dbc"))


def test_xlsx_keeps_standard_and_extended_frame_with_same_id(tmp_path):
    db = canmatrix.CanMatrix()
    for name, extended in (("Std", False), ("Ext", True)):
        frame = canmatrix.Frame(name, arbitration_id=canmatrix.ArbitrationId(0x100, extended=extended), size=8)
        frame.add_signal(canmatrix.Signal(name + "_s", start_bit=0, size=8))
        db.add_frame(frame)
    canmatrix.formats.dumpp({"": db}, str(tmp_path / "out.xlsx"))
    db2 = canmatrix.formats.loadp(str(tmp_path / "out.xlsx"))[""]
    assert sorted((f.name, f.arbitration_id.extended) for f in db2.frames) == [("Ext", True), ("Std", False)]
