#!/usr/bin/env python3

import os.path

import canmatrix.formats
from canmatrix.join import join_frame_by_signal_start_bit

# join_frame_by_signal_start_bit() matches frames by J1939 PGN, so both
# matrices must contain extended identifiers only -- a standard ID raises
# J1939NeedsExtendedIdentifier. The two files below are the minimal J1939
# pair this example was written for (restored from the repository history,
# commit 58bfe81): MSG_A / MSG_A_DB_B share a PGN and differ only in the
# source address, so their signals get merged by start bit.
here = os.path.dirname(os.path.abspath(__file__))
files = [
    os.path.join(here, "..", "tests", "files", "dbc", "db_B.dbc"),
    os.path.join(here, "..", "tests", "files", "dbc", "db_A.dbc"),
]

target = join_frame_by_signal_start_bit(files)

#
# export the new (target)-Matrix for example as .dbc/.xlsx:
# dumpp() expects a mapping of cluster name -> CanMatrix
#
canmatrix.formats.dumpp({"": target}, "target.dbc")
canmatrix.formats.dumpp({"": target}, "target.xlsx")
