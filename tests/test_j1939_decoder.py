# -*- coding: utf-8 -*-

import pytest

import io
import canmatrix.j1939_decoder
import textwrap
import collections

from canmatrix.ArbitrationId import ArbitrationId

#@pytest.mark.skip(reason="J1939 functionality is only partially implemented and currently breaks test chain")
def test_j1939_decoder():
    dbc = io.BytesIO(textwrap.dedent(u'''\
       BO_ 2566856834 CM_Requests: 9 CGW
    SG_ CM_Inlet_MotorRequest : 50|2@0+ (1,0) [0|3] "" CM
    SG_ CM_ChargeUnit_Request : 52|2@0+ (1,0) [0|3] "" CM
    SG_ CM_RTC_TimerValue : 47|8@0+ (1,0) [0|254] "min" CM
    SG_ CM_RTC_TimerRequest : 37|2@0+ (1,0) [0|3] "" CM
    SG_ CM_PlugLock_MotorRequest : 35|3@0+ (1,0) [0|7] "" CM
    SG_ CM_LED2_Request : 23|8@0+ (0.5,0) [0|100] "%" CM
    SG_ CM_LED1_Request : 15|8@0+ (0.5,0) [0|100] "%" CM
    SG_ CM_LED0_Request : 7|8@0+ (0.5,0) [0|100] "%" CM
    SG_ CM_HighSideOut4_Request : 39|2@0+ (1,0) [0|3] "" CM
    SG_ CM_HighSideOut3_Request : 25|2@0+ (1,0) [0|3] "" CM
    SG_ CM_HighSideOut2_Request : 27|2@0+ (1,0) [0|3] "" CM
    SG_ CM_HighSideOut1_Request : 29|2@0+ (1,0) [0|3] "" CM
    SG_ CM_HighSideOut0_Request : 31|2@0+ (1,0) [0|3] "" CM
    SG_ CM_ControlPilot_ChargeModeRe : 55|3@0+ (1,0) [0|7] "" CM
       ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")

    t = canmatrix.j1939_decoder.j1939_decoder()

    #  BAM
    (type, signals) = t.decode(ArbitrationId(id = 0xecFF00, extended= True),
        bytearray([0x20,10,0,1,0xff,0x66,0x1,0]), matrix)
    assert "BAM " in type
 #   print (type, signals)

    # data 1
    (type, signals) = t.decode(ArbitrationId(id = 0xebFF00, extended= True),
        bytearray([0x0,1,1,1,1,1,1,1]), matrix)
    assert "BAM data" in type
    #print (type, signals)

    # data 2
    (type, signals) = t.decode(ArbitrationId(id = 0xebFF00, extended= True),
        bytearray([0x1,1,1,1,1,1,1,1]), matrix)
    assert "BAM last data" in type
#    print (type, signals)


    can_ids = [0x18ECFF82, 0x18EBFF82, 0x18EBFF82]
    can_data = [bytearray([0x20, 9, 0, 2, 0xff, 0x20, 0xff, 0]),bytearray([0x1, 0, 0, 0, 0, 0x80, 0x0, 0x80]),bytearray([0x2, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff])]
    #  BA0x20, M

    for i in range(0,len(can_ids)):
        (type, signals) = t.decode(ArbitrationId(id=can_ids[i], extended=True),
             can_data[i], matrix)

    print ("-------- test data -------- ")
    test_frames = collections.OrderedDict([
        (0xcef27fd, ("fffae1ff00ffff", "")),
        (0xcffcafd, ("c0fffffffffff800", "")),
        (0xcf00203, ("cc00000000b812ff", "J1939 known: ETC1")),
        (0xfe4a03, ("fffcffffffffffff", "J1939 known: ETC7")),
        (0xc010305, ("ccfffaffff204e0a", "J1939 known: TC1")),
        (0x0CF00400, ("F4DEDE3028FFF0FF", "J1939 known: EEC1"))])

    for arb_id, (asc_data, expected) in test_frames.items():
        (type, signals) = t.decode(ArbitrationId(id=arb_id, extended=True),
                                   bytearray.fromhex(asc_data), matrix)
        assert expected in type


# SAE J1939-21: TP.CM_BAM announces 10 bytes in 2 packets, two TP.DT frames carry the bytes 1 to 10
BAM_TRANSFER = [
    (0x18ECFF00, [0x20, 10, 0, 2, 0xff, 0x00, 0xff, 0x00]),
    (0x18EBFF00, [1, 1, 2, 3, 4, 5, 6, 7]),
    (0x18EBFF00, [2, 8, 9, 10, 0xff, 0xff, 0xff, 0xff]),
]


def decode_bam_transfer(matrix):
    decoder = canmatrix.j1939_decoder.j1939_decoder()
    return [decoder.decode(ArbitrationId(id=can_id, extended=True), bytearray(data), matrix)
            for can_id, data in BAM_TRANSFER]


def test_j1939_decoder_decodes_bam_transfer():
    frame = canmatrix.Frame("Long", size=10, arbitration_id=ArbitrationId(id=0x18FF0000, extended=True))
    frame.add_signal(canmatrix.Signal("LastByte", start_bit=72, size=8, is_signed=False))
    matrix = canmatrix.CanMatrix()
    matrix.add_frame(frame)

    _, first, (last_type, signals) = decode_bam_transfer(matrix)
    assert first == ("BAM data     ", {})
    assert last_type == "BAM last data"
    assert signals["LastByte"].raw_value == 10


def test_j1939_decoder_bam_transfer_without_matrix():
    assert decode_bam_transfer(None)[-1] == ("BAM last data", {})
