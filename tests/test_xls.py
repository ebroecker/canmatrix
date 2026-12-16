# -*- coding: utf-8 -*-
# -*- coding: utf-8 -*-
import canmatrix.formats.xls
import decimal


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



def test_xls_keeps_standard_and_extended_frame_with_same_id(tmp_path):
    db = canmatrix.CanMatrix()
    for name, extended in (("Std", False), ("Ext", True)):
        frame = canmatrix.Frame(name, arbitration_id=canmatrix.ArbitrationId(0x100, extended=extended), size=8)
        frame.add_signal(canmatrix.Signal(name + "_s", start_bit=0, size=8))
        db.add_frame(frame)
    canmatrix.formats.dumpp({"": db}, str(tmp_path / "out.xls"))
    db2 = canmatrix.formats.loadp(str(tmp_path / "out.xls"))[""]
    assert sorted((f.name, f.arbitration_id.extended) for f in db2.frames) == [("Ext", True), ("Std", False)]
