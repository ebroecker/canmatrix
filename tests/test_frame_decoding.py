# -*- coding: utf-8 -*-
import pytest
import canmatrix.formats
import canmatrix.exceptions
import os.path
import textwrap
import io

from canmatrix.convert import convert_pdu_container_to_multiplexed
from canmatrix.ArbitrationId import ArbitrationId
from canmatrix.Signal import Signal
from canmatrix.Pdu import Pdu
from canmatrix.Frame import Frame
from canmatrix.exceptions import DecodingFrameLength


def load_dbc():
    test_file = "tests/files/dbc/test_frame_decoding.dbc"
    return canmatrix.formats.loadp_flat(test_file)


def test_decode_with_dbc_big_endian():
    cm = load_dbc()
    # 001#8d00100100820100
    frame_data_1 = bytearray([141, 0, 16, 1, 0, 130, 1, 0])

    frame1 = cm.frame_by_id(ArbitrationId(1))
    decoded1 = frame1.decode(frame_data_1)
    assert decoded1["sig0"].raw_value == 1
    assert decoded1["sig1"].raw_value == 35
    assert decoded1["sig2"].raw_value == 0
    assert decoded1["sig3"].raw_value == 2048
    assert decoded1["sig4"].raw_value == 256
    assert decoded1["sig5"].raw_value == 1
    assert decoded1["sig6"].raw_value == 0
    assert decoded1["sig7"].raw_value == 520
    assert decoded1["sig8"].raw_value == 0
    assert decoded1["sig9"].raw_value == 0
    assert decoded1["sig10"].raw_value == 0


def test_decode_with_dbc_little_endian():
    cm = load_dbc()
    # 002#0C00057003001F83
    frame_data = bytearray([12, 0, 5, 112, 3, 0, 31, 131])
    frame = cm.frame_by_id(ArbitrationId(2))
    decoded = frame.decode(frame_data)
    assert decoded["secSig1"].raw_value == 0
    assert decoded["secSig2"].raw_value == 0
    assert decoded["secSig3"].raw_value == 0
    assert decoded["secSig4"].raw_value == 2
    assert decoded["secSig5"].raw_value == 0
    assert decoded["secSig6"].raw_value == 0
    assert decoded["secSig7"].raw_value == 0
    assert decoded["secSig8"].raw_value == 3
    assert decoded["secSig9"].raw_value == 1
    assert decoded["secSig10"].raw_value == 1280
    assert decoded["secSig11"].raw_value == -144
    assert decoded["secSig12"].raw_value == 12


def test_decode_with_too_little_dlc():
    cm = load_dbc()
    # 002#0C00057003001F83
    frame_data = bytearray([12, 0, 5, 112, 3, 0, 31])
    frame = cm.frame_by_id(ArbitrationId(2))
    with pytest.raises(DecodingFrameLength):
        frame.decode(frame_data)


def test_decode_with_too_big_dlc():
    cm = load_dbc()
    frame_data1 = bytearray([0x38, 0x63, 0x8A, 0x7E, 0x00, 0x20, 0x00, 0x00])
    frame = cm.frame_by_id(ArbitrationId(4))
    with pytest.raises(DecodingFrameLength):
        frame.decode(frame_data1)


def test_decode_with_dbc_float():
    cm = load_dbc()
    # 003#38638A7E58A8C540
    frame_data = bytearray([0x38, 0x63, 0x8A, 0x7E, 0x58, 0xA8, 0xC5, 0x40])
    frame = cm.frame_by_id(ArbitrationId(3))
    decoded = frame.decode(frame_data)
    assert decoded["floatSignal1"].raw_value == 5.424999835668132e-05
    assert decoded["floatSignal2"].raw_value == 6.176799774169922


def test_decode_with_dbc_multiplex():
    cm = load_dbc()
    frame_data1 = bytearray([0x38, 0x63, 0x8A, 0x7E, 0x00, 0x20, 0x00])
    frame = cm.frame_by_id(ArbitrationId(4))
    decoded1 = frame.decode(frame_data1)
    assert decoded1["myMuxer"].raw_value == 0
    assert decoded1["muxSig9"].raw_value == 0x20
    assert decoded1["muxSig1"].raw_value == 0x38
    assert decoded1["muxSig2"].raw_value == 0x63
    assert decoded1["muxSig3"].raw_value == 0x8A
    assert decoded1["muxSig4"].raw_value == 0x3F
    assert decoded1["muxSig9"].raw_value == 0x20

    frame_data2 = bytearray([0x38, 0x63, 0x8A, 0x1E, 0x18, 0x20, 0x20])
    decoded2 = frame.decode(frame_data2)
    assert decoded2["myMuxer"].raw_value == 1
    assert decoded2["muxSig9"].raw_value == 0x20
    assert decoded2["muxSig5"].raw_value == -6
    assert decoded2["muxSig6"].raw_value == 0x18
    assert decoded2["muxSig7"].raw_value == 0x0C
    assert decoded2["muxSig8"].raw_value == -8
    assert decoded2["muxSig9"].raw_value == 0x20


@pytest.mark.parametrize("export_type", [None, "json", "yaml"])
def test_decode_complex_multiplexed(export_type):
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 2024 OBD2: 8 Vector__XXX
    SG_ ParameterID_Service01 m1M : 23|8@0+ (1,0) [0|0] "" Vector__XXX
    SG_ Vehicle_speed m13 : 31|8@0+ (1,0) [0|0] "" Vector__XXX
    SG_ service M : 11|4@0+ (1,0) [0|0] "" Vector__XXX
    SG_ MAF_air_flow_rate m16 : 31|16@0+ (0.01,0) [0|0] "grams/sec" Vector__XXX
 
    SG_MUL_VAL_ 2024 ParameterID_Service01 service 1-1;
    SG_MUL_VAL_ 2024 Vehicle_speed ParameterID_Service01 13-13;
    SG_MUL_VAL_ 2024 MAF_air_flow_rate ParameterID_Service01 16-16;
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")

    if export_type is not None:
        if export_type == "yaml":
            pytest.importorskip("yaml")
        exported = io.BytesIO()
        canmatrix.formats.dump(matrix, exported, export_type, **{export_type + "ExportAll": True})
        matrix = canmatrix.formats.loads_flat(exported.getvalue(), export_type)

    decoded = matrix.decode(ArbitrationId(2024),bytearray([0x03,0x41,0x0d,0x00,0xaa,0xaa,0xaa,0xaa]))
    assert decoded["Vehicle_speed"].raw_value == 0
    assert "MAF_air_flow_rate" not in decoded
    assert matrix.frames[0].signal_by_name("ParameterID_Service01").mux_val == 1


def test_decode_pdu_container():
    frame_id = ArbitrationId(id=10, extended=False)
    frame = Frame(
        arbitration_id=frame_id,
        name="test",
    )
    s1 = Signal(
        name="Header_ID",
        size=24,
        is_signed=False,
        is_little_endian=False,
    )
    s1.set_startbit(7, bitNumbering=1)
    s2 = Signal(
        name="Header_DLC",
        size=8,
        is_signed=False,
        is_little_endian=False,
    )
    s2.set_startbit(7+24, bitNumbering=1)
    frame.add_signal(s1)
    frame.add_signal(s2)
    # PDU 1
    pdu1 = Pdu(
        name="pdu1",
        id=10,
        size=2,
    )
    ps11 = Signal(
        name="s11",
        size=8,
        is_signed=False,
        is_little_endian=False,
    )
    ps11.set_startbit(7+0, bitNumbering=1)
    ps12 = Signal(
        name="s12",
        size=8,
        is_signed=False,
        is_little_endian=False,
    )
    ps12.set_startbit(7+8, bitNumbering=1)
    pdu1.add_signal(ps11)
    pdu1.add_signal(ps12)
    frame.add_pdu(pdu1)
    # PDU 2
    pdu2 = Pdu(
        name="pdu2",
        id=11,
        size=2,
    )
    ps21 = Signal(
        name="s21",
        size=8,
        is_signed=False,
        is_little_endian=False,
    )
    ps21.set_startbit(7+0, bitNumbering=1)
    ps22 = Signal(
        name="s22",
        size=8,
        is_signed=False,
        is_little_endian=False,
    )
    ps22.set_startbit(7+8, bitNumbering=1)
    pdu2.add_signal(ps21)
    pdu2.add_signal(ps22)
    frame.add_pdu(pdu2)
    frame.calc_dlc()
    data = bytearray([0, 0, 10, 2, 10, 13, 0, 0, 11, 2, 25, 30])
    decoded = frame.decode(data)
    assert decoded["pdus"][0]["pdu1"]["s11"].raw_value == 10
    assert decoded["pdus"][0]["pdu1"]["s12"].raw_value == 13
    assert decoded["pdus"][1]["pdu2"]["s21"].raw_value == 25
    assert decoded["pdus"][1]["pdu2"]["s22"].raw_value == 30

def test_pdu_container_decoding_without_header():
    """A container without header signals is a valid static container (ARXML NO-HEADER):
    each sub-PDU has a fixed offset. Decoding must not raise."""
    frame = Frame(name="container", size=4)
    for offset in (0, 2):
        pdu = Pdu(name="pdu{}".format(offset), size=2, offset_bytes=offset)
        pdu.add_signal(Signal("s{}".format(offset), start_bit=0, size=16, is_signed=False))
        frame.add_pdu(pdu)

    decoded = frame.decode(bytearray([1, 0, 2, 0]))
    values = {sname: sig.raw_value
              for pdu_dict in decoded["pdus"]
              for signals in pdu_dict.values()
              for sname, sig in signals.items()}
    assert values == {"s0": 1, "s2": 2}


def test_pdu_container_decoding_with_incomplete_header():
    """Only one of Header_ID/Header_DLC is an incorrect header definition and must raise."""
    frame = Frame(name="broken", arbitration_id=ArbitrationId(1), size=8)
    frame.add_signal(Signal("Header_ID", start_bit=0, size=24, is_signed=False))
    frame.add_pdu(Pdu(name="pdu", id=5, size=2))

    with pytest.raises(canmatrix.exceptions.DecodingContainerPdu):
        frame.decode(bytearray([0] * frame.size))


def test_decoding_between_multiplexed_and_container_pdu():
    frame_id = ArbitrationId(id=10, extended=False)
    frame = Frame(
        arbitration_id=frame_id,
        name="test",
    )
    s1 = Signal(
        name="Header_ID",
        size=24,
        is_signed=False,
        is_little_endian=False,
    )
    s1.set_startbit(7, bitNumbering=1)
    s2 = Signal(
        name="Header_DLC",
        size=8,
        is_signed=False,
        is_little_endian=False,
    )
    s2.set_startbit(7+24, bitNumbering=1)
    frame.add_signal(s1)
    frame.add_signal(s2)
    # PDU 1
    pdu1 = Pdu(
        name="pdu1",
        id=10,
        size=2,
    )
    ps11 = Signal(
        name="s11",
        size=8,
        is_signed=False,
        is_little_endian=False,
    )
    ps11.set_startbit(7+0, bitNumbering=1)
    ps12 = Signal(
        name="s12",
        size=8,
        is_signed=False,
        is_little_endian=False,
    )
    ps12.set_startbit(7+8, bitNumbering=1)
    pdu1.add_signal(ps11)
    pdu1.add_signal(ps12)
    frame.add_pdu(pdu1)
    frame.calc_dlc()
    data = bytearray([0, 0, 10, 2, 125, 200])
    decoded = frame.decode(data)
    assert decoded["pdus"][0]["pdu1"]["s11"].raw_value == 125
    assert decoded["pdus"][0]["pdu1"]["s12"].raw_value == 200
    new_frame = convert_pdu_container_to_multiplexed(frame)
    decoded = new_frame.decode(data)
    assert decoded["s11"].raw_value == 125
    assert decoded["s12"].raw_value == 200


@pytest.mark.parametrize("extension", ["dbc", "dbf", "json", "kcd", "xlsx"])
def test_export_container_as_multiplexed_frame(extension):
    frame = Frame(name="container", arbitration_id=ArbitrationId(1), size=8)
    frame.add_signal(Signal("Header_ID", start_bit=0, size=24, is_signed=False))
    frame.add_signal(Signal("Header_DLC", start_bit=24, size=8, is_signed=False))
    for pdu_id in (5, 9):
        pdu = Pdu(name="pdu{}".format(pdu_id), id=pdu_id, size=4)
        pdu.add_signal(Signal("s{}".format(pdu_id), start_bit=0, size=32, is_signed=False))
        frame.add_pdu(pdu)
    db = canmatrix.CanMatrix()
    db.add_frame(convert_pdu_container_to_multiplexed(frame))

    out = io.BytesIO()
    out.close = lambda: None
    canmatrix.formats.dump(db, out, extension)
    imported = canmatrix.formats.load_flat(io.BytesIO(out.getvalue()), extension).frames[0]
    assert {signal.name: signal.multiplex for signal in imported.signals} == {
        "Header_ID": "Multiplexor", "Header_DLC": None, "s5": 5, "s9": 9}


def test_container_without_header_to_frame():
    frame = Frame(name="container", size=4)
    for offset in (0, 2):
        pdu = Pdu(name="pdu{}".format(offset), size=2, offset_bytes=offset)
        pdu.add_signal(Signal("s{}".format(offset), start_bit=0, size=16, is_signed=False))
        frame.add_pdu(pdu)

    decoded = convert_pdu_container_to_multiplexed(frame).decode(bytearray([1, 0, 2, 0]))
    assert {name: signal.raw_value for name, signal in decoded.items()} == {"s0": 1, "s2": 2}


@pytest.mark.parametrize("is_little_endian", [True, False])
@pytest.mark.parametrize("data, expected", [
    # both PDUs complete
    ([0, 0, 1, 4, 10, 11, 0, 5, 0, 0, 2, 4, 20, 21, 0, 6],
     [{"first": 10, "second": 11, "wide": 5}, {"first": 20, "second": 21, "wide": 6}]),
    # the first PDU ends after two bytes, the second PDU follows directly
    ([0, 0, 1, 2, 10, 11, 0, 0, 2, 4, 20, 21, 0, 6, 0, 0],
     [{"first": 10, "second": 11}, {"first": 20, "second": 21, "wide": 6}]),
    # the first PDU ends inside of the last signal
    ([0, 0, 1, 3, 10, 11, 1, 0, 0, 2, 4, 20, 21, 0, 6, 0],
     [{"first": 10, "second": 11}, {"first": 20, "second": 21, "wide": 6}]),
    # an empty PDU
    ([0, 0, 1, 0, 0, 0, 2, 4, 20, 21, 0, 6, 0, 0, 0, 0],
     [{}, {"first": 20, "second": 21, "wide": 6}]),
    # the length of the second PDU is larger than the rest of the frame
    ([0, 0, 1, 4, 10, 11, 0, 5, 0, 0, 2, 8, 20, 21, 0, 6],
     [{"first": 10, "second": 11, "wide": 5}, {"first": 20, "second": 21, "wide": 6}]),
])
def test_decode_container_with_other_pdu_lengths(is_little_endian, data, expected):
    frame = Frame(name="container", size=16)
    frame.add_signal(Signal("Header_ID", start_bit=0, size=24, is_signed=False, is_little_endian=False))
    frame.add_signal(Signal("Header_DLC", start_bit=24, size=8, is_signed=False, is_little_endian=False))
    for pdu_id in (1, 2):
        pdu = Pdu(name="pdu{}".format(pdu_id), id=pdu_id, size=4)
        pdu.add_signal(Signal("first", start_bit=0, size=8, is_signed=False, is_little_endian=is_little_endian))
        pdu.add_signal(Signal("second", start_bit=8, size=8, is_signed=False, is_little_endian=is_little_endian))
        pdu.add_signal(Signal("wide", start_bit=16, size=16, is_signed=False, is_little_endian=is_little_endian))
        frame.add_pdu(pdu)

    if is_little_endian:
        expected = [{name: value << 8 if name == "wide" else value for name, value in pdu.items()} for pdu in expected]

    pdus = [pdu for pdu in frame.decode(bytearray(data))["pdus"] if pdu is not None]
    values = [{name: signal.raw_value for name, signal in pdu["pdu{}".format(number)].items()}
              for number, pdu in enumerate(pdus, 1)]
    assert values == expected
