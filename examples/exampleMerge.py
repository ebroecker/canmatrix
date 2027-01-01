#!/usr/bin/env python3

import os.path

# importing canmatrix.formats loads all import/export filters
import canmatrix
import canmatrix.copy
import canmatrix.formats

here = os.path.dirname(os.path.abspath(__file__))

#
# read source Can-Matrixes (real test files from tests/files/dbc/)
#

# import of one CAN-Matrix (*.dbc, *.dbf, *.kcd, *.arxml)
db1 = canmatrix.formats.loadp_flat(os.path.join(here, "..", "tests", "files", "dbc", "test.dbc"))
# import of a second CAN-Matrix (*.dbc, *.dbf, *.kcd, *.arxml)
db2 = canmatrix.formats.loadp_flat(os.path.join(here, "..", "tests", "files", "dbc", "aa.dbc"))

#
# create target Matrix
#

db3 = canmatrix.CanMatrix()

#
# Here a new Can-Matrix can be 'programmed':
# -----------------------------------------------------
#

# Copy frame with Can-ID 1793 (NMT_Response_Frame_In) from second CAN-Matrix to target-Matrix
canmatrix.copy.copy_frame(canmatrix.ArbitrationId(1793), db2, db3)

# Copy frame with Can-ID 291 (testFrame1) from first CAN-Matrix to target-Matrix
canmatrix.copy.copy_frame(canmatrix.ArbitrationId(291), db1, db3)

# Copy ECU (with all its frames) "testBU" from first CAN-Matrix to target-Matrix
canmatrix.copy.copy_ecu_with_frames("testBU", db1, db3)

#
# -----------------------------------------------------
#

#
# export the new (target)-Matrix for example as .dbc:
# dumpp() expects a mapping of cluster name -> CanMatrix
#

canmatrix.formats.dumpp({"": db3}, "target.dbc")
