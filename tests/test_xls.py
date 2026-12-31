# -*- coding: utf-8 -*-
# -*- coding: utf-8 -*-
import canmatrix.formats.xls
import decimal

import pytest


def test_parse_value_name_collumn():
    value_column = "1..5"
    (mini, maxi, offset, value_table) = canmatrix.formats.xls.parse_value_name_column(value_column, "5", 4, decimal.Decimal)
    assert maxi == 5
    assert mini == 1
    assert offset == 1
    assert value_table == dict()

    value_column = "LabelX"
    (mini, maxi, offset, value_table) = canmatrix.formats.xls.parse_value_name_column(value_column, "5", 4, decimal.Decimal)
    assert maxi == 15
    assert mini == 0
    assert offset == 0
    assert value_table == {5: "LabelX"}


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
def test_signal_comments_starting_with_mode(tmp_path, extension):
    signals = [
        ("Page", "Multiplexor", "Selects the page"),
        ("Pump", 3, "Mode of the pump"),
        ("Fan", None, "Mode of the fan"),
        ("Light", None, "Mode of the light: 0 = off"),
    ]
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=0x100, size=4)
    for position, (name, multiplex, comment) in enumerate(signals):
        frame.add_signal(canmatrix.Signal(name, start_bit=position * 8, size=8, multiplex=multiplex, comment=comment))
    db.add_frame(frame)
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": db}, path)
    db2 = canmatrix.formats.loadp_flat(path)
    assert [(s.name, s.multiplex, s.comment) for s in db2.frames[0].signals] == signals



def test_xls_keeps_standard_and_extended_frame_with_same_id(tmp_path):
    db = canmatrix.CanMatrix()
    for name, extended in (("Std", False), ("Ext", True)):
        frame = canmatrix.Frame(name, arbitration_id=canmatrix.ArbitrationId(0x100, extended=extended), size=8)
        frame.add_signal(canmatrix.Signal(name + "_s", start_bit=0, size=8))
        db.add_frame(frame)
    canmatrix.formats.dumpp({"": db}, str(tmp_path / "out.xls"))
    db2 = canmatrix.formats.loadp(str(tmp_path / "out.xls"))[""]
    assert sorted((f.name, f.arbitration_id.extended) for f in db2.frames) == [("Ext", True), ("Std", False)]


@pytest.mark.parametrize("empty_first", [True, False])
def test_xls_frame_without_signals(tmp_path, empty_first):
    db = canmatrix.CanMatrix()
    db.add_ecu(canmatrix.Ecu("Gateway"))
    speed = canmatrix.Frame("Speed", arbitration_id=0x100, size=8)
    speed.add_signal(canmatrix.Signal("Velocity", size=16, is_signed=False, factor=decimal.Decimal("0.1"), unit="km/h"))
    empty = canmatrix.Frame("Empty", arbitration_id=0x200, size=8, transmitters=["Gateway"])
    for frame in (empty, speed) if empty_first else (speed, empty):
        db.add_frame(frame)
    canmatrix.formats.dumpp({"": db}, str(tmp_path / "out.xls"))

    db2 = canmatrix.formats.loadp(str(tmp_path / "out.xls"))[""]

    signal = db2.frame_by_name("Speed").signal_by_name("Velocity")
    assert signal.factor == decimal.Decimal("0.1")
    assert signal.unit == "km/h"
    assert db2.frame_by_name("Empty").signals == []
    assert db2.frame_by_name("Empty").transmitters == ["Gateway"]


def test_xls_only_frame_without_signals(tmp_path):
    db = canmatrix.CanMatrix()
    db.add_frame(canmatrix.Frame("Empty", arbitration_id=0x200, size=8))
    canmatrix.formats.dumpp({"": db}, str(tmp_path / "out.xls"))
    assert [f.name for f in canmatrix.formats.loadp(str(tmp_path / "out.xls"))[""].frames] == ["Empty"]


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
@pytest.mark.parametrize("factor", ["1", "0.5", "-2"])
@pytest.mark.parametrize("unit", ["", "-", "km/h"])
def test_excel_keeps_unit(tmp_path, extension, factor, unit):
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=0x100, size=8)
    frame.add_signal(canmatrix.Signal("Signal", size=8, factor=decimal.Decimal(factor), unit=unit))
    db.add_frame(frame)
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": db}, path)

    signal = canmatrix.formats.loadp(path)[""].frames[0].signals[0]
    assert signal.unit == unit
    assert signal.factor == decimal.Decimal(factor)


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
@pytest.mark.parametrize("factor", ["1", "0.5", "-2"])
@pytest.mark.parametrize("is_signed, offset", [(False, "0"), (False, "-40"), (False, "3.5"), (True, "0")])
def test_excel_reads_range(tmp_path, extension, factor, is_signed, offset):
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=0x100, size=8)
    expected = canmatrix.Signal("Signal", size=8, is_signed=is_signed,
                                factor=decimal.Decimal(factor), offset=decimal.Decimal(offset))
    frame.add_signal(expected)
    db.add_frame(frame)
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": db}, path)

    signal = canmatrix.formats.loadp(path)[""].frames[0].signals[0]
    assert (signal.min, signal.max) == (expected.min, expected.max)
    assert (signal.offset, signal.is_signed) == (expected.offset, expected.is_signed)


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
@pytest.mark.parametrize("minimum, offset", [(10, 0), (-40, -40)])
def test_excel_partial_range(tmp_path, extension, minimum, offset):
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=0x100, size=8)
    frame.add_signal(canmatrix.Signal("Signal", size=8, offset=offset, min=minimum, max=200))
    db.add_frame(frame)
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": db}, path)

    signal = canmatrix.formats.loadp(path)[""].frames[0].signals[0]
    assert (signal.min, signal.max, signal.offset) == (minimum, 200, offset)


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
def test_excel_keeps_start_value(tmp_path, extension):
    values = [decimal.Decimal(text) for text in ("0", "20", "-40", "0.1", "1234.5678")]
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=0x100, size=8)
    for position, value in enumerate(values):
        frame.add_signal(canmatrix.Signal("Signal%d" % position, start_bit=position * 8, size=8, initial_value=value))
    db.add_frame(frame)
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": db}, path)
    db2 = canmatrix.formats.loadp_flat(path)
    assert [signal.initial_value for signal in db2.frames[0].signals] == values


@pytest.mark.parametrize("cell", [None, "", " ", "n/a"])
def test_start_value_cell_without_number(cell):
    signal = canmatrix.Signal("Signal", size=8, initial_value=3)
    canmatrix.formats.xls_common.set_initial_value(signal, cell)
    assert signal.initial_value == 3


def test_xls_common_min_max_helpers():
    no_range = canmatrix.Signal("noRange", size=8, min=None, max=None)
    assert canmatrix.formats.xls_common.get_range_or_empty(no_range) == ""
    assert canmatrix.formats.xls_common.min_max_or_empty(no_range) == ("", "")

    partial = canmatrix.Signal("partial", size=8, min=None, max=5)
    assert canmatrix.formats.xls_common.get_range_or_empty(partial) == ""
    assert canmatrix.formats.xls_common.min_max_or_empty(partial) == ("", partial.max)

    with_range = canmatrix.Signal("withRange", size=8, min=1, max=5)
    assert canmatrix.formats.xls_common.get_range_or_empty(with_range) == "1..5"
    assert canmatrix.formats.xls_common.min_max_or_empty(with_range) == (with_range.min, with_range.max)


def test_xls_export_min_max_none_and_set(tmp_path):
    xlrd = pytest.importorskip("xlrd")
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=0x100, size=8)
    # explicit None: the attrs defaults do not run, min/max stay None (the crash case)
    frame.add_signal(canmatrix.Signal("NoRange", start_bit=0, size=8, min=None, max=None))
    frame.add_signal(canmatrix.Signal("WithRange", start_bit=8, size=8, min=1, max=5))
    db.add_frame(frame)
    path = str(tmp_path / "out.xls")
    canmatrix.formats.dumpp({"": db}, path)  # crashed with TypeError on float(None) before

    book = xlrd.open_workbook(path)
    sheet = book.sheet_by_index(0)
    cells = [sheet.cell_value(row, col) for row in range(sheet.nrows) for col in range(sheet.ncols)]
    assert "NoRange" in cells
    # decision #1107: not specified -> empty cell; only the signal with set min/max
    # gets a range cell, and it is unchanged
    range_cells = [cell for cell in cells if ".." in str(cell)]
    assert range_cells == ["1..5"]
