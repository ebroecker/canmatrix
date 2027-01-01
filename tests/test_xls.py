# -*- coding: utf-8 -*-
# -*- coding: utf-8 -*-
import canmatrix.formats.xls
import decimal

import openpyxl
import pytest
import xlrd
import xlwt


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
@pytest.mark.parametrize("columns", ["", "is_signed", "offset"])
@pytest.mark.parametrize("values_in_one_cell", [True, False])
@pytest.mark.parametrize("attributes", [
    {"size": 0},
    {"size": 1, "is_signed": True, "factor": -1, "min": 0, "max": 1},
    {"size": 1, "is_signed": True, "factor": -1, "min": decimal.Decimal("-0"), "max": 1},
    {"is_signed": True, "min": -100, "max": 100},
    {"is_signed": True, "offset": 5},
    {"is_signed": True, "values": {-1: "error", 1: "ok"}},
    {"is_signed": False, "offset": -40},
    {"is_signed": False, "offset": -40, "min": 0, "max": 100},
    {"is_signed": False, "offset": decimal.Decimal("-67.67"), "min": 0, "max": 0},
    {"is_signed": False, "size": 64, "offset": -2 ** 63},
    {"is_signed": False, "size": 32, "is_float": True},
])
def test_excel_keeps_scaling(tmp_path, extension, columns, values_in_one_cell, attributes):
    expected = canmatrix.Signal("Signal", **{"size": 8, **attributes})
    db = canmatrix.CanMatrix()
    db.add_frame(canmatrix.Frame("Frame", arbitration_id=0x100, size=8, signals=[expected]))
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": db}, path, additionalSignalAttributes=columns, xlsValuesInSeperateLines=values_in_one_cell)

    signal = canmatrix.formats.loadp_flat(path).frames[0].signals[0]
    assert (signal.is_signed, signal.is_float) == (expected.is_signed, expected.is_float)
    assert str(signal.offset) == str(expected.offset)


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
def test_excel_keeps_frame_size(tmp_path, extension):
    db = canmatrix.CanMatrix()
    for number, (size, is_fd) in enumerate([(2, False), (8, False), (8, True), (64, True)]):
        db.add_frame(canmatrix.Frame("Frame%d" % number, arbitration_id=0x100 + number, size=size, is_fd=is_fd,
                                     signals=[canmatrix.Signal("Signal", size=8, is_signed=False)]))
    db.add_frame(canmatrix.Frame("NoSignals", arbitration_id=0x200, size=3))
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": db}, path)

    loaded = canmatrix.formats.loadp_flat(path)
    assert [(frame.size, frame.is_fd) for frame in loaded.frames] == [(frame.size, frame.is_fd) for frame in db.frames]


def edit_excel(path, edit):
    """Replace the value of every cell by edit(row, head, value). Row 1 is the first one below the header."""
    if path.endswith(".xls"):
        sheet = xlrd.open_workbook(path).sheet_by_index(0)
        workbook = xlwt.Workbook()
        new_sheet = workbook.add_sheet("K-Matrix")
        for row in range(sheet.nrows):
            for column in range(sheet.ncols):
                value = sheet.cell(row, column).value
                new_sheet.write(row, column, edit(row, sheet.cell(0, column).value, value) if row else value)
    else:
        workbook = openpyxl.open(path)
        for cells in workbook.active.iter_rows(min_row=2):
            for cell in cells:
                cell.value = edit(cell.row - 1, workbook.active.cell(1, cell.column).value, cell.value)
    workbook.save(path)


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
def test_excel_empty_additional_cells(tmp_path, extension):
    db = canmatrix.CanMatrix()
    db.add_frame(canmatrix.Frame("Frame", arbitration_id=0x100, size=2, signals=[
        canmatrix.Signal("AddedByHand", size=8, is_signed=False, offset=-40),
        canmatrix.Signal("Signal", start_bit=8, size=8, is_signed=True, min=0, max=100)]))
    db.add_frame(canmatrix.Frame("AddedByHand", arbitration_id=0x200, size=8, signals=[
        canmatrix.Signal("Signal", size=8, is_signed=False, offset=-40)]))
    db.add_frame(canmatrix.Frame("AddedValue", arbitration_id=0x300, size=8, signals=[
        canmatrix.Signal("Signal", size=8, is_signed=True, values={-1: "error", 1: "ok"})]))
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": db}, path, xlsValuesInSeperateLines=False)
    edit_excel(path, lambda row, head, value: None if row in (1, 3, 4) and head.startswith(("frame.", "signal.")) else value)

    loaded = canmatrix.formats.loadp_flat(path)
    assert [frame.size for frame in loaded.frames] == [2, 8, 8]
    assert [(signal.is_signed, signal.offset) for frame in loaded.frames for signal in frame.signals] \
        == [(False, -40), (True, 0), (False, -40), (True, 0)]


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
def test_excel_edited_additional_cells(tmp_path, extension):
    db = canmatrix.CanMatrix()
    db.add_frame(canmatrix.Frame("Frame", arbitration_id=0x100, size=4, signals=[
        canmatrix.Signal("Signal", size=8, is_signed=True, values={0: "off", 1: "on"}),
        canmatrix.Signal("Second", start_bit=8, size=8, is_signed=False)]))
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": db}, path, xlsValuesInSeperateLines=False, additionalFrameAttributes="is_fd")
    # the first row of a frame or signal counts
    edited = {"frame.size": 6, "frame.is_fd": True, "signal.offset": 5}
    edit_excel(path, lambda row, head, value: edited.get(head, value) if row == 1 else value)

    frame = canmatrix.formats.loadp_flat(path).frames[0]
    assert (frame.size, frame.is_fd, frame.signals[0].offset, frame.signals[1].offset) == (6, True, 5, 0)


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
def test_excel_exports_loaded_matrix(tmp_path, extension):
    signals = [
        canmatrix.Signal("NoRangeInSheet", size=8, is_signed=False, min=0, max=1),
        canmatrix.Signal("OffsetZero", start_bit=8, size=8, is_signed=False, min=-5, max=5),
        canmatrix.Signal("Signed", start_bit=16, size=8, is_signed=True, min=0, max=100),
    ]
    db = canmatrix.CanMatrix()
    db.add_frame(canmatrix.Frame("Frame", arbitration_id=0x100, size=8, signals=signals))
    path = str(tmp_path / ("out." + extension))
    for _ in range(2):
        canmatrix.formats.dumpp({"": db}, path)
        db = canmatrix.formats.loadp_flat(path)
        assert [(signal.is_signed, signal.offset) for signal in db.frames[0].signals] == [(False, 0), (False, 0), (True, 0)]


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
def test_excel_keeps_sign_without_range(tmp_path, extension):
    db = canmatrix.CanMatrix()
    db.add_frame(canmatrix.Frame("Frame", arbitration_id=0x100, size=8, signals=[
        canmatrix.Signal("Signal", size=8, is_signed=True, min=None, max=None)]))
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": db}, path)
    assert canmatrix.formats.loadp_flat(path).frames[0].signals[0].is_signed


def test_excel_exports_float_range(tmp_path):
    signal = canmatrix.Signal("Signal", size=8, is_signed=False, offset=-40)
    signal.min, signal.max = -40.0, 215.0
    db = canmatrix.CanMatrix()
    db.add_frame(canmatrix.Frame("Frame", arbitration_id=0x100, size=8, signals=[signal]))
    canmatrix.formats.dumpp({"": db}, str(tmp_path / "out.xlsx"))
    assert canmatrix.formats.loadp_flat(str(tmp_path / "out.xlsx")).frames[0].signals[0].offset == -40


def test_xlsx_has_only_needed_columns(tmp_path):
    def additional_columns(frame, values_in_one_cell=True, **attributes):
        frame.add_signal(canmatrix.Signal("Signal", size=8, **attributes))
        db = canmatrix.CanMatrix()
        db.add_frame(frame)
        path = str(tmp_path / "out.xlsx")
        canmatrix.formats.dumpp({"": db}, path, xlsValuesInSeperateLines=values_in_one_cell)
        heads = [cell.value for cell in openpyxl.open(path).active[1]]
        return heads[heads.index("Function / Increment Unit") + 1:]

    scaling = ["signal.is_signed", "signal.offset"]
    assert additional_columns(canmatrix.Frame(size=8), is_signed=False, offset=-40) == []
    assert additional_columns(canmatrix.Frame(size=8), is_signed=False, min=0, max=100) == []
    assert additional_columns(canmatrix.Frame(size=8), is_signed=True, min=0, max=100) == scaling
    assert additional_columns(canmatrix.Frame(size=8), is_signed=True, values={1: "on"}) == []
    assert additional_columns(canmatrix.Frame(size=8), False, is_signed=True, values={1: "on"}) == scaling
    assert additional_columns(canmatrix.Frame(size=4), is_signed=False) == ["frame.size"]
    assert additional_columns(canmatrix.Frame(size=64, is_fd=True), is_signed=False) == ["frame.size"]
    assert additional_columns(canmatrix.Frame(size=64, is_fd=True), is_signed=False, start_bit=504) == []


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


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
@pytest.mark.parametrize("values_in_one_cell", [True, False])
@pytest.mark.parametrize("attributes", [
    {"is_signed": True},
    {"is_signed": True, "factor": decimal.Decimal("0.5"), "offset": 3},
    {"is_signed": False, "factor": 2, "offset": -40},
    {"is_signed": False, "factor": -1},
    {"is_signed": False, "min": 0, "max": 1},
    {"is_signed": False, "factor": decimal.Decimal("0.1"), "min": 0, "max": decimal.Decimal("12.5")},
])
def test_excel_keeps_range_with_values(tmp_path, extension, values_in_one_cell, attributes):
    signals = [
        canmatrix.Signal("Values", size=8, values={0: "off", 1: "on", 2: "error"}, **attributes),
        canmatrix.Signal("NoValues", start_bit=8, size=8, is_signed=True, min=-3, max=5),
    ]
    db = canmatrix.CanMatrix()
    db.add_frame(canmatrix.Frame("Frame", arbitration_id=0x100, size=8, signals=signals))
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": db}, path, xlsValuesInSeperateLines=values_in_one_cell)

    for expected, signal in zip(signals, canmatrix.formats.loadp_flat(path).frames[0].signals):
        if expected.name == "Values" and (extension, values_in_one_cell, expected.max) == ("xlsx", True, 1):
            continue  # the range 0..1 is an empty cell, if the values don't need rows
        assert (signal.min, signal.max) == (expected.min, expected.max)
        assert signal.values == expected.values


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
def test_excel_range_columns_only_if_needed(tmp_path, extension):
    path = str(tmp_path / ("out." + extension))
    for maximum, needed in ((255, False), (3, True)):
        db = canmatrix.CanMatrix()
        db.add_frame(canmatrix.Frame("Frame", arbitration_id=0x100, size=8, signals=[
            canmatrix.Signal("Signal", size=8, is_signed=False, min=0, max=maximum, values={0: "off", 1: "on"})]))
        canmatrix.formats.dumpp({"": db}, path, xlsValuesInSeperateLines=False)
        heads = []
        edit_excel(path, lambda row, head, value: heads.append(head) or value)
        assert {"signal.min", "signal.max"}.issubset(heads) == needed


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
def test_excel_range_in_the_row_before_the_values(tmp_path, extension):
    db = canmatrix.CanMatrix()
    db.add_frame(canmatrix.Frame("Frame", arbitration_id=0x100, size=8, signals=[
        canmatrix.Signal("Signal", size=8, is_signed=False, values={0: "off", 1: "on", 2: "error"})]))
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": db}, path, xlsValuesInSeperateLines=False)
    first_row = {"Value": None if extension == "xlsx" else "", "Name / Phys. Range": "0..100"}
    edit_excel(path, lambda row, head, value: first_row.get(head, value) if row == 1 else value)

    signal = canmatrix.formats.loadp_flat(path).frames[0].signals[0]
    assert (signal.min, signal.max, signal.values) == (0, 100, {1: "on", 2: "error"})
