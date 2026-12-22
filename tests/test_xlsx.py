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
