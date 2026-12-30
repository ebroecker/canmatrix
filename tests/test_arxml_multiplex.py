# -*- coding: utf-8 -*-
import io

import lxml.etree
import pytest

import canmatrix
import canmatrix.formats
from canmatrix.exceptions import UnsupportedMultiplexError


def roundtrip(frame, ar_version="4.1.0"):
    db = canmatrix.CanMatrix()
    db.add_frame(frame)
    output = io.BytesIO()
    canmatrix.formats.dump({"": db}, output, "arxml", arVersion=ar_version)
    return canmatrix.formats.loads_flat(output.getvalue(), "arxml").frames[0], output.getvalue()


def conditions(signal):
    return {
        condition.parent: condition.value_ranges
        for condition in signal.get_multiplexer_conditions()
    }


def add_selector(frame, name, start_bit, size=8, is_little_endian=True):
    return frame.add_signal(canmatrix.Signal(
        name,
        start_bit=start_bit,
        size=size,
        is_signed=False,
        is_little_endian=is_little_endian,
        multiplex="Multiplexor"))


def add_payload(frame, name, start_bit, parent=None, ranges=None, is_little_endian=True):
    signal = frame.add_signal(canmatrix.Signal(
        name,
        start_bit=start_bit,
        size=8,
        is_signed=False,
        is_little_endian=is_little_endian))
    if parent is not None:
        signal.add_multiplexer_condition(parent, ranges)
    return signal


@pytest.mark.parametrize("ar_version", ["3.2.3", "4.1.0"])
def test_simple_multiplex_ranges_and_static_signal_roundtrip(ar_version):
    frame = canmatrix.Frame("SimpleMux", arbitration_id=0x100, size=8)
    frame.is_complex_multiplexed = True  # must not cause the frame to be dropped
    add_selector(frame, "Root", 0)
    add_payload(frame, "RangePayload", 8, "Root", [[1, 2], [4, 4]])
    add_payload(frame, "OtherPayload", 16, "Root", [[3, 3]])
    add_payload(frame, "StaticPayload", 24)

    loaded, xml = roundtrip(frame, ar_version)

    assert b"MULTIPLEXED-I-PDU" in xml
    assert {signal.name for signal in loaded.signals} == {
        "Root", "RangePayload", "OtherPayload", "StaticPayload"}
    assert loaded.signal_by_name("Root").is_multiplexer
    assert conditions(loaded.signal_by_name("RangePayload")) == {"Root": [[1, 2], [4, 4]]}
    assert conditions(loaded.signal_by_name("OtherPayload")) == {"Root": [[3, 3]]}
    assert conditions(loaded.signal_by_name("StaticPayload")) == {}
    decoded = loaded.decode(bytes([2, 7, 0, 9, 0, 0, 0, 0]))
    assert {name: value.raw_value for name, value in decoded.items()} == {
        "Root": 2, "RangePayload": 7, "StaticPayload": 9}


def test_legacy_single_parent_multiplex_roundtrip():
    frame = canmatrix.Frame("LegacyMux", arbitration_id=0x101, size=8)
    add_selector(frame, "Multiplexor", 0)
    frame.add_signal(canmatrix.Signal(
        "LegacyPayload", start_bit=8, size=8, is_signed=False, multiplex=5))

    loaded, _ = roundtrip(frame)

    payload = loaded.signal_by_name("LegacyPayload")
    assert conditions(payload) == {"Multiplexor": [[5, 5]]}
    assert payload.mux_val == 5
    assert set(loaded.decode(bytes([5, 11, 0, 0, 0, 0, 0, 0]))) == {
        "Multiplexor", "LegacyPayload"}


def test_nested_selector_tree_and_sibling_payload_roundtrip():
    frame = canmatrix.Frame("NestedMux", arbitration_id=0x102, size=8)
    frame.is_complex_multiplexed = True
    add_selector(frame, "Root", 0)
    nested = add_selector(frame, "Nested", 8)
    nested.add_multiplexer_condition("Root", [[1, 2]])
    add_payload(frame, "NestedRange", 16, "Nested", [[10, 11]])
    add_payload(frame, "NestedSingle", 24, "Nested", [[20, 20]])
    add_payload(frame, "RootSibling", 32, "Root", [[1, 1]])
    add_payload(frame, "StaticPayload", 40)

    loaded, _ = roundtrip(frame)

    assert conditions(loaded.signal_by_name("Nested")) == {"Root": [[1, 2]]}
    assert conditions(loaded.signal_by_name("NestedRange")) == {"Nested": [[10, 11]]}
    assert conditions(loaded.signal_by_name("NestedSingle")) == {"Nested": [[20, 20]]}
    assert conditions(loaded.signal_by_name("RootSibling")) == {"Root": [[1, 1]]}
    assert conditions(loaded.signal_by_name("StaticPayload")) == {}
    loaded.validate_multiplexing()

    decoded = loaded.decode(bytes([1, 10, 7, 0, 5, 9, 0, 0]))
    assert {name: value.raw_value for name, value in decoded.items()} == {
        "Root": 1, "Nested": 10, "NestedRange": 7, "RootSibling": 5, "StaticPayload": 9}
    decoded = loaded.decode(bytes([2, 20, 0, 6, 0, 9, 0, 0]))
    assert {name: value.raw_value for name, value in decoded.items()} == {
        "Root": 2, "Nested": 20, "NestedSingle": 6, "StaticPayload": 9}


def test_independent_root_selectors_roundtrip_with_pdu_offsets():
    frame = canmatrix.Frame("IndependentMux", arbitration_id=0x103, size=8)
    frame.is_complex_multiplexed = True
    add_selector(frame, "RootA", 0)
    add_payload(frame, "PayloadA", 8, "RootA", [[1, 2]])
    add_selector(frame, "RootB", 16)
    add_payload(frame, "PayloadB", 24, "RootB", [[3, 4]])
    add_payload(frame, "StaticPayload", 32)

    loaded, xml = roundtrip(frame)

    assert xml.count(b"<PDU-TO-FRAME-MAPPING>") == 3
    assert [(signal.name, signal.start_bit) for signal in loaded.signals] == [
        ("RootA", 0), ("PayloadA", 8), ("RootB", 16), ("PayloadB", 24), ("StaticPayload", 32)]
    assert conditions(loaded.signal_by_name("PayloadA")) == {"RootA": [[1, 2]]}
    assert conditions(loaded.signal_by_name("PayloadB")) == {"RootB": [[3, 4]]}
    decoded = loaded.decode(bytes([2, 7, 4, 8, 9, 0, 0, 0]))
    assert {name: value.raw_value for name, value in decoded.items()} == {
        "RootA": 2, "PayloadA": 7, "RootB": 4, "PayloadB": 8, "StaticPayload": 9}


@pytest.mark.parametrize("is_little_endian,start_bit,payload", [
    (True, 56, bytes([0, 0, 0, 0, 0, 0, 7, 1])),
    (False, 0, bytes([1, 7, 0, 0, 0, 0, 0, 0])),
])
def test_multiplex_roundtrip_preserves_byte_order(is_little_endian, start_bit, payload):
    frame = canmatrix.Frame("EndianMux", arbitration_id=0x104, size=8)
    add_selector(frame, "Root", start_bit, is_little_endian=is_little_endian)
    add_payload(
        frame, "Payload", 48 if is_little_endian else 8, "Root", [[1, 1]],
        is_little_endian=is_little_endian)

    loaded, _ = roundtrip(frame)

    assert loaded.signal_by_name("Root").is_little_endian is is_little_endian
    assert loaded.signal_by_name("Payload").is_little_endian is is_little_endian
    decoded = loaded.decode(payload)
    assert decoded["Root"].raw_value == 1
    assert decoded["Payload"].raw_value == 7


def test_multi_parent_and_condition_fails_before_writing():
    frame = canmatrix.Frame("AndMux", arbitration_id=0x105, size=8)
    add_selector(frame, "RootA", 0)
    add_selector(frame, "RootB", 8)
    payload = add_payload(frame, "Payload", 16)
    payload.add_multiplexer_condition("RootA", [[1, 1]])
    payload.add_multiplexer_condition("RootB", [[2, 2]])
    db = canmatrix.CanMatrix()
    db.add_frame(frame)
    output = io.BytesIO()

    with pytest.raises(UnsupportedMultiplexError, match="multi-parent AND"):
        canmatrix.formats.dump({"": db}, output, "arxml")

    assert output.getvalue() == b""


def test_independent_roots_sharing_a_byte_fail_before_writing():
    frame = canmatrix.Frame("SharedByteMux", arbitration_id=0x106, size=1)
    add_selector(frame, "RootA", 0, size=4, is_little_endian=False)
    add_selector(frame, "RootB", 4, size=4, is_little_endian=False)
    db = canmatrix.CanMatrix()
    db.add_frame(frame)
    output = io.BytesIO()

    with pytest.raises(UnsupportedMultiplexError, match="disjoint whole bytes"):
        canmatrix.formats.dump({"": db}, output, "arxml")

    assert output.getvalue() == b""


def test_selector_value_outside_raw_range_fails_before_writing():
    frame = canmatrix.Frame("BadRangeMux", arbitration_id=0x107, size=8)
    add_selector(frame, "Root", 0, size=2)
    add_payload(frame, "Payload", 8, "Root", [[4, 4]])
    db = canmatrix.CanMatrix()
    db.add_frame(frame)
    output = io.BytesIO()

    with pytest.raises(UnsupportedMultiplexError, match="exceed selector Root raw range"):
        canmatrix.formats.dump({"": db}, output, "arxml")

    assert output.getvalue() == b""


@pytest.mark.parametrize("ar_version", ["3.2.3", "4.1.0"])
def test_pdu_positions_with_most_significant_byte_first(ar_version):
    frame = canmatrix.Frame("IndependentMux", arbitration_id=0x103, size=8)
    frame.is_complex_multiplexed = True
    add_selector(frame, "RootA", 0, is_little_endian=False)
    add_payload(frame, "PayloadA", 8, "RootA", [[1, 2]], is_little_endian=False)
    add_selector(frame, "RootB", 16, is_little_endian=False)
    add_payload(frame, "PayloadB", 24, "RootB", [[3, 4]], is_little_endian=False)
    add_payload(frame, "StaticPayload", 32, is_little_endian=False)
    _, xml = roundtrip(frame, ar_version)

    # the same PDU positions, written with the most significant byte first
    root = lxml.etree.fromstring(xml)
    positions = []
    for mapping in root.iter("{*}PDU-TO-FRAME-MAPPING"):
        mapping.find("{*}PACKING-BYTE-ORDER").text = "MOST-SIGNIFICANT-BYTE-FIRST"
        position = mapping.find("{*}START-POSITION")
        position.text = str(int(position.text) + 7)
        positions.append(position.text)
    assert positions == ["7", "23", "39"]

    loaded = canmatrix.formats.loads_flat(lxml.etree.tostring(root), "arxml")
    decoded = loaded.frames[0].decode(bytes([2, 7, 4, 8, 9, 0, 0, 0]))
    assert {name: value.raw_value for name, value in decoded.items()} == {
        "RootA": 2, "PayloadA": 7, "RootB": 4, "PayloadB": 8, "StaticPayload": 9}
