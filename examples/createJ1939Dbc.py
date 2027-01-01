#!/usr/bin/env python3
import canmatrix
import canmatrix.formats


def j1939_id(pgn, priority, source):
    """Build a J1939 arbitration id via the ArbitrationId setters
    (see tests/test_canmatrix.py: test_arbitration_id_j1939_direct_setters)."""
    arb_id = canmatrix.ArbitrationId(0)
    arb_id.pgn = pgn
    arb_id.j1939_priority = priority
    arb_id.j1939_source = source
    return arb_id


cm = canmatrix.CanMatrix()

#
# create frame Node604
#
frame1 = canmatrix.Frame("Node604", arbitration_id=j1939_id(0xff00, 0x6, 0x80),
                         is_j1939=True,
                         comment="J1939 packet containing >8 byte payload")
for i in range(1, 9):
    sig = canmatrix.Signal("ch%d" % i, size=32, is_float=True, is_little_endian=False, start_bit=(i-1)*32)
    frame1.add_signal(sig)
cm.add_frame(frame1)

#
# create frame Node605
#
frame2 = canmatrix.Frame("Node605", arbitration_id=j1939_id(0xff01, 0x6, 0x80),
                         is_j1939=True,
                         comment="J1939 packet containing 8 byte payload")

sig = canmatrix.Signal("ch1", size=32, is_float=True, is_little_endian=False, start_bit=0)
sig2 = canmatrix.Signal("ch2", size=32, is_float=True, is_little_endian=False, start_bit=32)
frame2.add_signal(sig)
frame2.add_signal(sig2)
cm.add_frame(frame2)


#
# create frame Node606
#
frame3 = canmatrix.Frame("Node606", arbitration_id=j1939_id(0xff02, 0x6, 0x80),
                         is_j1939=True,
                         comment="J1939 packet containing <8 byte payload")
sig = canmatrix.Signal("ch1", size=32, is_float=True, is_little_endian=False, start_bit=0)
frame3.add_signal(sig)
cm.add_frame(frame3)


cm.recalc_dlc("force")

# save dbc
canmatrix.formats.dumpp({"": cm}, "example_j1939.dbc")
