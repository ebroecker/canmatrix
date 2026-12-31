import os
import io

import pytest

import canmatrix.formats.scapy

from canmatrix.Frame import Frame
from canmatrix.Signal import Signal
from canmatrix._canmatrix import CanMatrix


def test_scapy_frame_exists():
    db = CanMatrix()
    db.add_frame(Frame("some_frame"))
    outscapy = io.BytesIO()
    canmatrix.formats.dump(db, outscapy, "scapy")

    assert "class some_frame(SignalPacket):" in outscapy.getvalue().decode("utf8")


def test_scapy_muliplexed_frame():
    # here = os.path.dirname(os.path.realpath(__file__))
    test_file = "tests/files/dbc/test_frame_decoding.dbc"
    db = canmatrix.formats.loadp_flat(test_file)
    outscapy = io.BytesIO()
    canmatrix.formats.dump(db, outscapy, "scapy")
    assert "ConditionalField" in outscapy.getvalue().decode("utf8")
    assert "myMuxer == 0" in outscapy.getvalue().decode("utf8")
    assert "myMuxer == 1" in outscapy.getvalue().decode("utf8")


def test_scapy_skips_floats_with_64_bits(caplog):
    db = CanMatrix()
    db.add_frame(Frame("Position", size=8))
    db.frames[0].add_signal(Signal("Latitude", size=64, is_float=True))
    db.add_frame(Frame("Engine", size=8))
    db.frames[1].add_signal(Signal("Temperature", size=32, is_float=True))

    outscapy = io.BytesIO()
    canmatrix.formats.dump(db, outscapy, "scapy")

    generated = outscapy.getvalue().decode("utf8")
    assert "Latitude" not in generated
    assert 'SignalField("Temperature", default=0, start=0, size=32' in generated
    assert "Position.Latitude is not exported" in caplog.text


def test_scapy_signal_exists():
    db = CanMatrix()

    db.add_frame(Frame("some_frame"))
    db.frame_by_name("some_frame").add_signal(Signal("some_signal", start_bit=3, size=11, factor=1.5, offset=42, unit="cm" ))

    outscapy = io.BytesIO()
    canmatrix.formats.dump(db, outscapy, "scapy")
    assert 'SignalField("some_signal", default=0, start=3, size=11, scaling=1.5, offset=42, unit="cm", fmt="<b")' in outscapy.getvalue().decode("utf8")


@pytest.mark.parametrize("factor, offset, expected", [
    ("0.0000001", 0, ', fmt="<b", ndigits=7)'),
    ("0.5", "-40.00025", ', fmt="<b", ndigits=5)'),
    ("0.001", "1000", ', fmt="<b")'),
])
def test_scapy_keeps_fractional_digits(factor, offset, expected):
    db = CanMatrix()
    db.add_frame(Frame("Position"))
    db.frames[0].add_signal(Signal("Latitude", size=32, factor=factor, offset=offset))

    outscapy = io.BytesIO()
    canmatrix.formats.dump(db, outscapy, "scapy")
    assert expected in outscapy.getvalue().decode("utf8")


def test_scapy_get_fmt():
    assert canmatrix.formats.scapy.get_fmt(Signal(is_little_endian=True, is_float=True, is_signed=True)) == "<f"
    assert canmatrix.formats.scapy.get_fmt(Signal(is_little_endian=True, is_float=True, is_signed=False)) == "<f"

    assert canmatrix.formats.scapy.get_fmt(Signal(is_little_endian=True, is_float=False, is_signed=False)) == "<B"
    assert canmatrix.formats.scapy.get_fmt(Signal(is_little_endian=True, is_float=False, is_signed=True)) == "<b"

    assert canmatrix.formats.scapy.get_fmt(Signal(is_little_endian=False, is_float=True, is_signed=True)) == ">f"
    assert canmatrix.formats.scapy.get_fmt(Signal(is_little_endian=False, is_float=True, is_signed=False)) == ">f"

    assert canmatrix.formats.scapy.get_fmt(Signal(is_little_endian=False, is_float=False, is_signed=False)) == ">B"
    assert canmatrix.formats.scapy.get_fmt(Signal(is_little_endian=False, is_float=False, is_signed=True)) == ">b"



def test_scapy_names_and_unit_cannot_inject_code():
    import ast

    unit = 'km/h" if __import__("os").system("echo pwned") else "'
    db = CanMatrix()
    frame = Frame('frame;import os')
    frame.add_signal(Signal('sig") or __import__("os").system("echo pwned") or ("', start_bit=0, size=8, unit=unit))
    db.add_frame(frame)

    outscapy = io.BytesIO()
    canmatrix.formats.dump(db, outscapy, "scapy")
    tree = ast.parse(outscapy.getvalue().decode("utf8"))

    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    assert not any(isinstance(call.func, ast.Name) and call.func.id == "__import__" for call in calls)
    assert [node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)] == ["frame_import_os"]
    signal_field = next(call for call in calls if getattr(call.func, "id", None) == "SignalField")
    keywords = {keyword.arg: keyword.value for keyword in signal_field.keywords}
    assert isinstance(keywords["unit"], ast.Constant) and keywords["unit"].value == unit
