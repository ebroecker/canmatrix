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
