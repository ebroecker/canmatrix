# -*- coding: utf-8 -*-
import io

import canmatrix
import canmatrix.formats


def test_csv_keeps_standard_and_extended_frame_with_same_id():
    db = canmatrix.CanMatrix()
    for name, extended in (("Std", False), ("Ext", True)):
        frame = canmatrix.Frame(name, arbitration_id=canmatrix.ArbitrationId(0x100, extended=extended), size=8)
        frame.add_signal(canmatrix.Signal(name + "_s", start_bit=0, size=8))
        db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump(db, out, "csv")
    text = out.getvalue().decode("utf-8")
    assert "Std_s" in text and "Ext_s" in text


def test_csv_keeps_all_digits():
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=0x100, size=8)
    frame.add_signal(canmatrix.Signal("Counter", start_bit=0, size=32, is_signed=False))
    frame.add_signal(canmatrix.Signal("Angle", start_bit=32, size=16, is_signed=False, factor="0.0054931640625", unit="deg"))
    db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump(db, out, "csv")
    text = out.getvalue().decode("utf-8")
    assert "0..4294967295" in text
    assert "0.0054931640625  deg" in text


def test_csv_keeps_frame_without_signals():
    db = canmatrix.CanMatrix()
    db.add_ecu(canmatrix.Ecu("A"))
    db.add_frame(canmatrix.Frame("Empty", arbitration_id=0x100, size=8, transmitters=["A"]))
    out = io.BytesIO()
    canmatrix.formats.dump(db, out, "csv")
    header, row = [line.split(",") for line in out.getvalue().decode("utf-8").splitlines()]
    assert row[header.index("ID")] == "100h"
    assert row[header.index("Frame Name")] == "Empty"
    assert row[header.index("A")] == "s"
    assert len(row) == len(header)
