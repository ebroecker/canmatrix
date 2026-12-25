import canmatrix.formats.wireshark
import io
import os

from canmatrix.Frame import Frame
from canmatrix.Signal import Signal
from canmatrix._canmatrix import CanMatrix

def test_wireshark_frame_exists():
    db = CanMatrix()
    db.add_frame(Frame("some_frame"))
    outlua = io.BytesIO()
    canmatrix.formats.dump(db, outlua, "wireshark")

    assert 'some_frame = Proto("some_frame", "some_frame")' in outlua.getvalue().decode("utf8")


def test_wireshark_uses_decoded_can_id():
    db = CanMatrix()
    db.add_frame(Frame("standard_frame", arbitration_id=0x321))
    extended_id = canmatrix.ArbitrationId(0x18FF50E5, extended=True)
    db.add_frame(Frame("extended_frame", arbitration_id=extended_id))
    outlua = io.BytesIO()
    canmatrix.formats.dump(db, outlua, "wireshark")

    lua = outlua.getvalue().decode("utf8")
    assert "add_frame_info(can_id.value," in lua
    for frame in db.frames:
        assert f"if can_id == {frame.arbitration_id.id} then" in lua


def test_wireshark_muliplexed_frame():
    # here = os.path.dirname(os.path.realpath(__file__))
    # db = canmatrix.formats.loadp_flat(os.path.join(here, "test_frame_decoding.dbc"))
    test_file = "tests/files/dbc/test_frame_decoding.dbc"
    db = canmatrix.formats.loadp_flat(test_file)
    outlua = io.BytesIO()
    canmatrix.formats.dump(db, outlua, "wireshark")
    assert "if muxer ==" in outlua.getvalue().decode("utf8")
    assert "if muxer == 0" in outlua.getvalue().decode("utf8")
    assert "if muxer == 1" in outlua.getvalue().decode("utf8")


def test_wireshark_signal_exists():
    db = CanMatrix()

    db.add_frame(Frame("some_frame"))
    db.frame_by_name("some_frame").add_signal(Signal("some_signal", start_bit=3, size=11, factor=1.5, offset=42, unit="cm" ))

    outlua = io.BytesIO()
    canmatrix.formats.dump(db, outlua, "wireshark")

    assert 'my_frame_tree:add(some_frame_some_signal, reversed_pdu:bitfield(-14,11))' in outlua.getvalue().decode("utf8")
    assert 'my_frame_tree:add(some_frame_some_signal, reversed_pdu:bitfield(-14,11) - 2048)' in outlua.getvalue().decode("utf8")

def test_wireshark_get_coorect_bits_for_signal():
    frame = Frame("some_frame")
    sig_big_endian = Signal("some_signal", is_little_endian=False,  start_bit=3, size=11, factor=1.5, offset=42, unit="cm")
    sig_little_endian = Signal("some_signal2", is_little_endian=True, start_bit=3, size=11, factor=1.5, offset=42, unit="cm")
    frame.add_signal(sig_big_endian)
    frame.add_signal(sig_little_endian)

    assert 'pdu:bitfield(3,11)' == canmatrix.formats.wireshark.get_coorect_bits_for_signal(frame, sig_big_endian)
    assert 'reversed_pdu:bitfield(-14,11)' == canmatrix.formats.wireshark.get_coorect_bits_for_signal(frame, sig_little_endian)
    assert 'pdu:bitfield(3,3)' == canmatrix.formats.wireshark.get_coorect_bits_for_signal(frame, sig_big_endian, 3)





def test_wireshark_names_cannot_inject_code():
    import re

    db = CanMatrix()
    frame = Frame('frame=os.execute("id")--')
    frame.add_signal(Signal('sig=os.execute("id")or(1)--', start_bit=0, size=8))
    db.add_frame(frame)

    outlua = io.BytesIO()
    canmatrix.formats.dump(db, outlua, "wireshark")
    lua = outlua.getvalue().decode("utf8")

    assert 'os.execute("id")' not in lua
    assert 'frame_os_execute__id____ = Proto("frame_os_execute__id____", "frame=os.execute(\\"id\\")--")' in lua
    assert re.search(r'^frame_os_execute__id_____sig_os_execute__id__or_1___ = ProtoField\.int32\(', lua, re.M)
    assert "my_frame_tree:add(frame_os_execute__id_____sig_os_execute__id__or_1___, " in lua


def test_wireshark_string_literal_escapes_lua_specials():
    assert canmatrix.formats.wireshark._string_literal('a"b\\c\nd') == '"a\\"b\\\\c\\010d"'
