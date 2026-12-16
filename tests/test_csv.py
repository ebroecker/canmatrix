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
