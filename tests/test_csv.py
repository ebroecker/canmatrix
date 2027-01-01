# -*- coding: utf-8 -*-
import csv
import io

import pytest

import canmatrix
import canmatrix.formats
import canmatrix.formats.csv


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


def _csv_range_cells(text, signal_name):
    """Range column cells of all CSV rows that contain the signal name."""
    rows = [line.split(",") for line in text.splitlines()]
    range_col = rows[0].index("Name / Phys. Range")
    return [row[range_col] for row in rows[1:] if signal_name in row]


def test_csv_export_min_max_none_and_set():
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=0x100, size=8)
    # explicit None: the attrs defaults do not run, min/max stay None (the crash case)
    frame.add_signal(canmatrix.Signal("NoRange", start_bit=0, size=8, min=None, max=None))
    frame.add_signal(canmatrix.Signal("NoRangeWithValues", start_bit=8, size=8, min=None, max=None,
                                      values={0: "Off", 1: "On"}))
    frame.add_signal(canmatrix.Signal("WithRange", start_bit=16, size=8, min=1, max=5))
    db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump(db, out, "csv")  # crashed with TypeError on float(None) before
    text = out.getvalue().decode("utf-8")
    # decision #1107: not specified -> empty cell, no calc_min()/calc_max() fallback
    assert _csv_range_cells(text, "NoRange") == [""]
    assert _csv_range_cells(text, "NoRangeWithValues") == ["", ""]  # one row per value
    # regression: set min/max are exported unchanged
    assert _csv_range_cells(text, "WithRange") == ["1..5"]


def test_csv_row_to_csv_with_int_cells():
    row = canmatrix.formats.csv.CsvRow()
    row += ["text", 42, 7]
    assert row.to_csv() == "text,42,7"
    assert str(row) == "text,42,7"
    sparse = canmatrix.formats.csv.CsvRow()
    sparse.write(0, "a")
    sparse.write(2, "b")
    assert sparse.to_csv() == "a,,b"


@pytest.mark.parametrize("extension", ["csv", "xls", "xlsx"])
def test_table_sorts_signals_by_start_bit(tmp_path, extension):
    start_bits = {"A": 104, "B": 16, "C": 0, "D": 504, "E": 24}
    db = canmatrix.CanMatrix()
    db.add_frame(canmatrix.Frame("Frame", arbitration_id=0x100, size=64, is_fd=True, signals=[
        canmatrix.Signal(name, start_bit=start_bit, size=8) for name, start_bit in start_bits.items()]))
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": db}, path)
    if extension == "csv":
        with open(path, newline="", encoding="utf-8") as file:
            names = [row["Signal Name"] for row in csv.DictReader(file)]
    else:
        names = [signal.name for signal in canmatrix.formats.loadp_flat(path).frames[0].signals]
    assert names == ["C", "B", "E", "A", "D"]
