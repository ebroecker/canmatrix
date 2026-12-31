# -*- coding: utf-8 -*-
import io
import logging
import os
import re
from decimal import Decimal
from pathlib import Path
import tempfile
import textwrap

import pytest

import canmatrix.formats
from canmatrix._canmatrix import CanMatrix


def test_kcd_signal_scaling_roundtrip():
    cluster = canmatrix.formats.loads(b'''
        <NetworkDefinition xmlns="http://kayak.2codeornot2code.org/1.0">
          <Document name="Example"/>
          <Bus name="Bench">
            <Message id="0x001" name="Sample" length="2">
              <Signal name="Scaled" offset="0" length="16">
                <Value slope="1.0000000000000000001" intercept="-1234.56789012345"/>
              </Signal>
            </Message>
          </Bus>
        </NetworkDefinition>
    ''', "kcd")
    output = io.BytesIO()
    canmatrix.formats.dump(cluster, output, "kcd")

    matrix = canmatrix.formats.loads_flat(output.getvalue(), "kcd")
    signal = matrix.frames[0].signal_by_name("Scaled")
    assert (signal.factor, signal.offset) == (
        Decimal("1.0000000000000000001"), Decimal("-1234.56789012345")
    )


def test_kcd_min_max_roundtrip():
    # The KCD writer leaves out min 0 and max 1, and the reader computes
    # a missing bound from the raw range, which can differ from them.
    frame = canmatrix.Frame("Sample", arbitration_id=canmatrix.ArbitrationId(1), size=2)
    frame.add_signal(canmatrix.Signal("TwoBits", start_bit=0, size=2, min=0, max=1))
    frame.add_signal(canmatrix.Signal("Scaled", start_bit=8, size=8, factor=5, offset=1, min=0, max=500))
    matrix = CanMatrix()
    matrix.add_frame(frame)
    output = io.BytesIO()
    canmatrix.formats.dump({"Bench": matrix}, output, "kcd")

    matrix = canmatrix.formats.loads_flat(output.getvalue(), "kcd")
    assert [(signal.min, signal.max) for signal in matrix.frames[0].signals] == [(0, 1), (0, 500)]


def test_kcd_64_bit_signal_bounds_roundtrip():
    frame = canmatrix.Frame("Sample", arbitration_id=canmatrix.ArbitrationId(1), size=8)
    frame.add_signal(canmatrix.Signal("Counter", start_bit=0, size=64, is_signed=True))
    matrix = CanMatrix()
    matrix.add_frame(frame)
    output = io.BytesIO()
    canmatrix.formats.dump({"Bench": matrix}, output, "kcd")

    reloaded = canmatrix.formats.loads_flat(output.getvalue(), "kcd")
    signal = reloaded.frames[0].signal_by_name("Counter")
    assert (signal.min, signal.max) == (-(2 ** 63), 2 ** 63 - 1)


def test_kcd_negative_range_zero_max_roundtrip():
    frame = canmatrix.Frame("Sample", arbitration_id=canmatrix.ArbitrationId(1), size=2)
    frame.add_signal(canmatrix.Signal("Negative", start_bit=0, size=8, is_signed=True, min=-100, max=0))
    frame.add_signal(canmatrix.Signal("Unspecified", start_bit=8, size=8, is_signed=True, min=0, max=0))
    matrix = CanMatrix()
    matrix.add_frame(frame)
    output = io.BytesIO()
    canmatrix.formats.dump({"Bench": matrix}, output, "kcd")

    reloaded = canmatrix.formats.loads_flat(output.getvalue(), "kcd")
    # A zero upper bound is significant for a negative range. Keep the
    # existing treatment of [0, 0] where the reader computes the maximum.
    assert [(s.min, s.max) for s in reloaded.frames[0].signals] == [(-100, 0), (0, 127)]


def _kcd_signal_xml(text, signal_name):
    return re.search(r'<Signal[^>]*name="%s".*?</Signal>' % signal_name, text, re.DOTALL).group(0)


def test_kcd_export_without_min_max_omits_bounds():
    # explicit None: the attrs defaults do not run, min/max stay None.
    # Before #1107 round 2 the export crashed with TypeError on float(None).
    frame = canmatrix.Frame("Sample", arbitration_id=canmatrix.ArbitrationId(1), size=8)
    frame.add_signal(canmatrix.Signal("NoRange", start_bit=0, size=8, min=None, max=None))
    frame.add_signal(canmatrix.Signal("WithRange", start_bit=8, size=8, min=1, max=5))
    matrix = CanMatrix()
    matrix.add_frame(frame)
    output = io.BytesIO()
    canmatrix.formats.dump({"Bench": matrix}, output, "kcd")
    text = output.getvalue().decode("utf-8")

    # decision #1107: not specified -> attribute omitted, no calc fallback
    no_range = _kcd_signal_xml(text, "NoRange")
    assert 'min=' not in no_range and 'max=' not in no_range
    # regression: set min/max are exported unchanged
    with_range = _kcd_signal_xml(text, "WithRange")
    assert 'min="1"' in with_range and 'max="5"' in with_range


def test_kcd_export_unspecified_min_preserves_explicit_zero_max():
    # owner decision #1107 round 2: with an unspecified min, an explicitly
    # set max of 0 is written instead of being dropped (lossless).
    frame = canmatrix.Frame("Sample", arbitration_id=canmatrix.ArbitrationId(1), size=8)
    frame.add_signal(canmatrix.Signal("ZeroMax", start_bit=0, size=8, min=None, max=0))
    matrix = CanMatrix()
    matrix.add_frame(frame)
    output = io.BytesIO()
    canmatrix.formats.dump({"Bench": matrix}, output, "kcd")
    text = output.getvalue().decode("utf-8")

    zero_max = _kcd_signal_xml(text, "ZeroMax")
    assert 'max="0"' in zero_max
    assert 'min=' not in zero_max


def test_kcd_one_letter_ecu_roundtrip():
    matrix = canmatrix.CanMatrix()
    matrix.add_ecu(canmatrix.Ecu("A"))
    matrix.add_ecu(canmatrix.Ecu("B"))
    frame = canmatrix.Frame("frame", arbitration_id=canmatrix.ArbitrationId(1), size=8, transmitters=["A"])
    frame.add_signal(canmatrix.Signal("signal", size=8, receivers=["B"]))
    matrix.add_frame(frame)

    output = io.BytesIO()
    canmatrix.formats.dump({"Bench": matrix}, output, "kcd")
    frame = canmatrix.formats.loads_flat(output.getvalue(), "kcd").frames[0]

    assert frame.transmitters == ["A"]
    assert frame.signals[0].receivers == ["B"]


def test_kcd_multiplexor_roundtrip():
    # A Multiplex element has the same attributes and children as a Signal.
    cluster = canmatrix.formats.loads(b'''
        <NetworkDefinition xmlns="http://kayak.2codeornot2code.org/1.0">
          <Document name="Example"/>
          <Node id="1" name="Gateway"/>
          <Bus name="Bench">
            <Message id="0x001" name="Sample" length="2">
              <Multiplex name="Mode" offset="0" length="4" endianess="big">
                <Notes>Selects the content</Notes>
                <Consumer><NodeRef id="1"/></Consumer>
                <Value type="signed" slope="0.5" intercept="1" unit="V" min="-3" max="4.5"/>
                <LabelSet><Label name="Off" value="0"/></LabelSet>
                <MuxGroup count="0"><Signal name="First" offset="8" length="8"/></MuxGroup>
                <MuxGroup count="1"><Signal name="Second" offset="8" length="8"/></MuxGroup>
              </Multiplex>
            </Message>
          </Bus>
        </NetworkDefinition>
    ''', "kcd")
    output = io.BytesIO()
    canmatrix.formats.dump(cluster, output, "kcd")
    reloaded = canmatrix.formats.loads(output.getvalue(), "kcd")

    for matrix in (cluster["Bench"], reloaded["Bench"]):
        frame = matrix.frames[0]
        signal = frame.signal_by_name("Mode")
        assert signal.multiplex == "Multiplexor"
        assert not signal.is_little_endian
        assert signal.is_signed
        assert (signal.factor, signal.offset, signal.unit) == (Decimal("0.5"), 1, "V")
        assert (signal.min, signal.max) == (-3, Decimal("4.5"))
        assert signal.comment == "Selects the content"
        assert signal.receivers == ["Gateway"]
        assert signal.values == {0: "Off"}
        # the multiplexor is in the upper half of the first byte
        assert set(frame.decode(b"\x10\x05")) == {"Mode", "Second"}


def test_kcd_fd_roundtrip():
    matrix = CanMatrix()
    matrix.add_frame(canmatrix.Frame("Fd", arbitration_id=canmatrix.ArbitrationId(1), size=64, is_fd=True))
    matrix.add_frame(canmatrix.Frame("Classic", arbitration_id=canmatrix.ArbitrationId(2), size=8))
    output = io.BytesIO()
    canmatrix.formats.dump({"Bench": matrix}, output, "kcd")

    matrix = canmatrix.formats.loads_flat(output.getvalue(), "kcd")
    assert [(frame.name, frame.size, frame.is_fd) for frame in matrix.frames] == [("Fd", 64, True), ("Classic", 8, False)]


def test_kcd_value_type_whitespace():
    matrix = canmatrix.formats.loads_flat(b"""
        <NetworkDefinition xmlns="http://kayak.2codeornot2code.org/1.0">
          <Document name="Example"/>
          <Bus name="Bench">
            <Message id="0x001" name="Sample" length="5">
              <Signal name="Counter" offset="0" length="8">
                <Value type=" unsigned " unit=" ticks "/>
              </Signal>
              <Signal name="Speed" offset="8" length="32">
                <Value type="single&#x9;"/>
              </Signal>
            </Message>
          </Bus>
        </NetworkDefinition>
    """, "kcd")
    frame = matrix.frames[0]
    decoded = frame.decode(bytes.fromhex("ff 00 00 80 3f"))
    assert decoded["Counter"].raw_value == 255
    assert decoded["Speed"].raw_value == 1.0
    assert frame.signal_by_name("Counter").unit == " ticks "


def test_kcd_auto_message_length():
    matrix = canmatrix.formats.loads_flat(b'''
        <NetworkDefinition xmlns="http://kayak.2codeornot2code.org/1.0">
          <Document name="Example"/>
          <Bus name="Bench">
            <Message id="0x001" name="Auto" length="auto">
              <Signal name="Little" offset="8" length="9"/>
            </Message>
            <Message id="0x002" name="AutoBig" length="auto">
              <Signal name="Big" offset="0" length="12" endianess="big"/>
            </Message>
            <Message id="0x003" name="Default">
              <Signal name="Little" offset="0" length="8"/>
            </Message>
          </Bus>
        </NetworkDefinition>
    ''', "kcd")
    assert [(frame.name, frame.size) for frame in matrix.frames] == [("Auto", 3), ("AutoBig", 2), ("Default", 1)]


def test_kcd_value_names_keep_double_quotes():
    matrix = CanMatrix()
    frame = canmatrix.Frame("Command", arbitration_id=canmatrix.ArbitrationId(1), size=1)
    signal = canmatrix.Signal("State", start_bit=0, size=8)
    signal.add_values(1, 'switch to "Operational"')
    signal.add_values(2, "Stop")
    frame.add_signal(signal)
    matrix.add_frame(frame)
    output = io.BytesIO()
    canmatrix.formats.dump({"Bench": matrix}, output, "kcd")

    matrix = canmatrix.formats.loads_flat(output.getvalue(), "kcd")
    assert matrix.frames[0].signal_by_name("State").values == {1: 'switch to "Operational"', 2: "Stop"}


def test_dump_matrix():
    matrix = CanMatrix()

    codec = 'utf-8'

    f = io.BytesIO()
    canmatrix.formats.dump(matrix, f, 'sym', symExportEncoding=codec)

    result = f.getvalue()

    expected = textwrap.dedent(u'''\
    FormatVersion=5.0 // Do not edit this line!
    Title="canmatrix-Export"
    {ENUMS}


    ''').encode(codec)

    assert result == expected


@pytest.mark.parametrize("path_type", [str, Path, os.fsencode])
def test_loadp_paths(tmp_path, path_type):
    path = tmp_path / "input.DBC"
    path.write_bytes(b'BO_ 100 TestFrame: 1 Vector__XXX\n')

    for import_type in (None, "dbc"):
        matrix = canmatrix.formats.loadp(path_type(path), import_type)[""]
        assert matrix.frames[0].name == "TestFrame"

    matrix = canmatrix.formats.loadp_flat(path_type(path))
    assert matrix.frames[0].name == "TestFrame"


@pytest.mark.parametrize("path_type", [str, Path, os.fsencode])
def test_dumpp_paths(tmp_path, path_type):
    matrix = canmatrix.formats.loads_flat(
        b'BO_ 100 TestFrame: 1 Vector__XXX\n', "dbc"
    )
    path = tmp_path / "output.DBC"

    canmatrix.formats.dumpp({"CAN": matrix}, path_type(path))

    reloaded = canmatrix.formats.loadp(str(tmp_path / "output_CAN.DBC"))[""]
    assert reloaded.frames[0].name == "TestFrame"


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
def test_excel_keeps_all_digits_of_factor(tmp_path, extension):
    matrix = CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=0x100, size=8)
    frame.add_signal(canmatrix.Signal("Angle", start_bit=0, size=16, is_signed=False, factor="0.0054931640625", unit="deg"))
    frame.add_signal(canmatrix.Signal("Ratio", start_bit=16, size=16, is_signed=False, factor="0.0009765625"))
    matrix.add_frame(frame)
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": matrix}, path)

    frame = canmatrix.formats.loadp_flat(path).frames[0]
    assert frame.signal_by_name("Angle").factor == Decimal("0.0054931640625")
    assert frame.signal_by_name("Ratio").factor == Decimal("0.0009765625")


def test_xlsx_keeps_all_digits_of_range(tmp_path):
    matrix = CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=0x100, size=8)
    frame.add_signal(canmatrix.Signal("Counter", start_bit=0, size=32, is_signed=False))
    frame.add_signal(canmatrix.Signal(
        "Angle", start_bit=32, size=16, is_signed=False, factor="0.0054931640625", max="359.9945068359375"))
    matrix.add_frame(frame)
    path = str(tmp_path / "out.xlsx")
    canmatrix.formats.dumpp({"": matrix}, path)

    frame = canmatrix.formats.loadp_flat(path).frames[0]
    assert frame.signal_by_name("Counter").max == 4294967295
    assert frame.signal_by_name("Angle").max == Decimal("359.9945068359375")


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
@pytest.mark.parametrize("factor", ["0.1", "-0.5"])
def test_excel_factor_roundtrip(tmp_path, extension, factor):
    matrix = CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=0x100, size=8)
    frame.add_signal(canmatrix.Signal("Volt", start_bit=0, size=8, is_signed=False, factor=factor, unit="V"))
    frame.add_signal(canmatrix.Signal("NoUnit", start_bit=8, size=8, is_signed=False, factor=factor))
    matrix.add_frame(frame)
    path = str(tmp_path / ("out." + extension))
    canmatrix.formats.dumpp({"": matrix}, path)

    frame = canmatrix.formats.loadp_flat(path).frames[0]
    assert [signal.factor for signal in frame.signals] == [Decimal(factor), Decimal(factor)]
    assert frame.signal_by_name("Volt").unit == "V"
    for signal in frame.signals:
        decoded = frame.decode(b"\x05" * 8)[signal.name]
        assert decoded.phys_value == 5 * Decimal(factor) + signal.offset


@pytest.mark.parametrize("export_type", ["kcd", "fibex"])
@pytest.mark.parametrize("file_factory", [io.BytesIO, tempfile.TemporaryFile])
def test_dump_to_file_object_without_name(export_type, file_factory):
    matrix = canmatrix.CanMatrix()
    matrix.add_frame(canmatrix.Frame("Msg", arbitration_id=0x123, size=8))
    # kcd is exported as a cluster, fibex as a single matrix
    data = {"": matrix} if export_type == "kcd" else matrix

    with file_factory() as out:
        canmatrix.formats.dump(data, out, export_type)
        out.seek(0)
        assert b"Msg" in out.read()


def test_kcd_bus_name(tmp_path):
    matrix = canmatrix.CanMatrix()
    matrix.add_frame(canmatrix.Frame("Msg", arbitration_id=0x123, size=8))
    canmatrix.formats.dumpp({"": matrix}, str(tmp_path / "body.kcd"))

    clusters = canmatrix.formats.loadp(str(tmp_path / "body.kcd"))
    assert list(clusters) == ["body"]
    # the name of the bus becomes a part of the file name
    canmatrix.formats.dumpp(clusters, str(tmp_path / "out.dbc"))
    assert (tmp_path / "out_body.dbc").exists()

    # the attribute is required, also without a file name
    out = io.BytesIO()
    canmatrix.formats.dump(matrix, out, "kcd")
    assert b'<Bus name="Bus"' in out.getvalue()


def test_fibex_ids_are_unique_and_referenced():
    lxml_etree = pytest.importorskip("lxml.etree")
    db = canmatrix.CanMatrix()
    for name in ("Tx", "Rx1", "Rx2"):
        db.add_ecu(canmatrix.Ecu(name))
    frame = canmatrix.Frame("Msg", arbitration_id=canmatrix.ArbitrationId(0x123), size=8,
                            transmitters=["Tx", "Rx1"], receivers=["Rx1", "Rx2"], cycle_time=20)
    frame.add_signal(canmatrix.Signal("Sig", start_bit=0, size=8, receivers=["Rx1", "Rx2"]))
    db.add_frame(frame)

    out = io.BytesIO()
    canmatrix.formats.dump(db, out, "fibex")

    root = lxml_etree.fromstring(out.getvalue())
    ids = root.xpath("//@ID")
    assert len(ids) == len(set(ids))
    assert set(root.xpath("//@ID-REF")) <= set(ids)
    assert canmatrix.formats.loads_flat(out.getvalue(), "fibex").frames[0].cycle_time == 20


def test_fibex_start_value_roundtrip():
    pytest.importorskip("lxml")
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Msg", arbitration_id=canmatrix.ArbitrationId(1), size=8)
    frame.add_signal(canmatrix.Signal("Temperature", size=8, is_signed=False, factor="0.5", offset=-40,
                                      initial_value=20))
    frame.add_signal(canmatrix.Signal("Torque", start_bit=8, size=16, initial_value=-3))
    frame.add_signal(canmatrix.Signal("Speed", start_bit=32, size=32, is_float=True, initial_value=1.5))
    db.add_frame(frame)
    exported = io.BytesIO()
    canmatrix.formats.dump(db, exported, "fibex")

    loaded = canmatrix.formats.loads_flat(exported.getvalue(), "fibex")
    assert [signal.initial_value for signal in loaded.frames[0].signals] == [20, -3, 1.5]

    invalid = exported.getvalue().replace(b"DEFAULT-VALUE>120<", b"DEFAULT-VALUE>unknown<")
    loaded = canmatrix.formats.loads_flat(invalid, "fibex")
    assert loaded.frames[0].signal_by_name("Temperature").initial_value == 0


@pytest.mark.parametrize("extended", [False, True])
def test_fibex_marks_extended_frame_id(extended):
    pytest.importorskip("lxml")
    matrix = canmatrix.CanMatrix()
    matrix.add_frame(canmatrix.Frame("Msg", arbitration_id=canmatrix.ArbitrationId(0x12, extended), size=8))

    data = io.BytesIO()
    canmatrix.formats.dump(matrix, data, "fibex")

    # the attribute the FIBEX reader takes the id format from
    assert (b'EXTENDED-ADDRESSING="true"' in data.getvalue()) is extended


def test_fibex_receivers_roundtrip():
    pytest.importorskip("lxml")
    db = canmatrix.CanMatrix()
    for name in ("Sender", "Receiver", "Logger"):
        db.add_ecu(canmatrix.Ecu(name))
        db.ecu_by_name(name).add_comment("comment of " + name)
    frame = canmatrix.Frame("Msg", arbitration_id=canmatrix.ArbitrationId(1), size=8, transmitters=["Sender"])
    frame.add_signal(canmatrix.Signal("Speed", size=8, receivers=["Receiver", "Logger"]))
    frame.add_signal(canmatrix.Signal("Torque", start_bit=8, size=8, receivers=["Logger"]))
    frame.update_receiver()
    db.add_frame(frame)
    exported = io.BytesIO()
    canmatrix.formats.dump(db, exported, "fibex")

    loaded = canmatrix.formats.loads_flat(exported.getvalue(), "fibex")

    assert [sorted(signal.receivers) for signal in loaded.frames[0].signals] == [["Logger", "Receiver"], ["Logger"]]
    assert sorted(loaded.frames[0].receivers) == ["Logger", "Receiver"]
    assert sorted((ecu.name, ecu.comment) for ecu in loaded.ecus) == [
        ("Logger", "comment of Logger"), ("Receiver", "comment of Receiver"), ("Sender", "comment of Sender")]


def test_fibex_load_ports_with_complete_frame():
    """NI XNET describes the ports of an ECU with COMPLETE-FRAME."""
    etree = pytest.importorskip("lxml.etree")
    db = canmatrix.CanMatrix()
    db.add_ecu(canmatrix.Ecu("Sender"))
    db.add_ecu(canmatrix.Ecu("Receiver"))
    frame = canmatrix.Frame("Msg", arbitration_id=canmatrix.ArbitrationId(1), size=8, cycle_time=100,
                            transmitters=["Sender"], receivers=["Receiver"])
    frame.add_signal(canmatrix.Signal("Sig", size=8))
    db.add_frame(frame)
    exported = io.BytesIO()
    canmatrix.formats.dump(db, exported, "fibex")
    root = etree.fromstring(exported.getvalue())
    namespace = "{%s}" % canmatrix.formats.fibex.fx
    for included_pdus in root.findall(".//" + namespace + "INCLUDED-PDUS"):
        port = included_pdus.getparent()
        port.remove(included_pdus)
        etree.SubElement(port, namespace + "COMPLETE-FRAME")

    loaded = canmatrix.formats.loads_flat(etree.tostring(root), "fibex")

    assert loaded.frames[0].cycle_time == 100
    assert loaded.frames[0].transmitters == ["Sender"]
    assert loaded.frames[0].signals[0].receivers == ["Receiver"]
    assert sorted(ecu.name for ecu in loaded.ecus) == ["Receiver", "Sender"]


@pytest.mark.parametrize("export_type", ["arxml", "kcd"])
def test_dump_single_matrix_to_cluster_format(export_type, tmp_path):
    """A single CanMatrix gives the same file as a cluster holding only it."""
    pytest.importorskip("lxml")
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("frame", arbitration_id=canmatrix.ArbitrationId(1), size=8, transmitters=["ECU"])
    frame.add_signal(canmatrix.Signal("signal", size=8))
    db.add_frame(frame)
    db.add_ecu(canmatrix.Ecu("ECU"))
    path = tmp_path / ("target." + export_type)  # kcd names an unnamed bus after the file

    def export(matrix):
        with path.open("wb") as out:
            canmatrix.formats.dump(matrix, out, export_type)
        return path.read_bytes()

    single = export(db)

    assert single == export({"": db})
    assert b"signal" in single


def test_fibex_float_and_range_roundtrip():
    pytest.importorskip("lxml")
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Msg", arbitration_id=canmatrix.ArbitrationId(0x123), size=16)
    frame.add_signal(canmatrix.Signal("Single", start_bit=0, size=32, is_float=True, min=-1.5, max=2.5))
    frame.add_signal(canmatrix.Signal("Double", start_bit=32, size=64, is_float=True, min=-10, max=10))
    frame.add_signal(canmatrix.Signal("Scaled", start_bit=96, size=16, is_signed=False, factor="0.1", max=100))
    frame.add_signal(canmatrix.Signal("Inverted", start_bit=112, size=8, is_signed=False, factor=-1, offset=5))
    db.add_frame(frame)

    out = io.BytesIO()
    canmatrix.formats.dump(db, out, "fibex")
    loaded = canmatrix.formats.loads_flat(out.getvalue(), "fibex").frames[0]

    assert [(sig.name, sig.is_float, sig.is_signed, sig.min, sig.max) for sig in loaded.signals] == [
        ("Single", True, True, Decimal("-1.5"), Decimal("2.5")),
        ("Double", True, True, -10, 10),
        ("Scaled", False, False, 0, 100),
        ("Inverted", False, False, -250, 5),
    ]
    data = frame.encode({"Single": 1.5, "Double": -2.5, "Scaled": 500, "Inverted": 5})
    assert {name: value.raw_value for name, value in loaded.decode(data).items()} == {
        "Single": 1.5, "Double": -2.5, "Scaled": 500, "Inverted": 5}


@pytest.mark.parametrize("extension", ["dbf", "kcd", "sym", "csv", "xls", "xlsx"])
def test_fibex_without_unit_can_be_converted(extension, tmp_path):
    matrix = CanMatrix()
    frame = canmatrix.Frame("Msg", arbitration_id=canmatrix.ArbitrationId(1), size=8)
    frame.add_signal(canmatrix.Signal("Sig", size=8))
    matrix.add_frame(frame)
    exported = io.BytesIO()
    canmatrix.formats.dump(matrix, exported, "fibex")

    loaded = canmatrix.formats.loads_flat(exported.getvalue(), "fibex")

    assert loaded.frames[0].signals[0].unit == ""
    canmatrix.formats.dumpp({"": loaded}, str(tmp_path / "converted.{}".format(extension)))


def test_fibex_missing_range_is_computed():
    lxml_etree = pytest.importorskip("lxml.etree")
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Msg", arbitration_id=canmatrix.ArbitrationId(0x123), size=8)
    frame.add_signal(canmatrix.Signal("Sig", start_bit=0, size=8, is_signed=False, factor="0.5", offset=-10, max=20))
    db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump(db, out, "fibex")
    root = lxml_etree.fromstring(out.getvalue())
    for element in root.findall(".//{http://www.asam.net/xml}PHYS-CONSTRS"):
        element.getparent().remove(element)

    signal = canmatrix.formats.loads_flat(lxml_etree.tostring(root), "fibex").frames[0].signals[0]

    assert (signal.min, signal.max) == (-10, Decimal("117.5"))


def test_fibex_load_without_sender_and_receiver():
    pytest.importorskip("lxml")
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Msg", arbitration_id=canmatrix.ArbitrationId(0x123), size=8)
    frame.add_signal(canmatrix.Signal("Sig", start_bit=0, size=8))
    db.add_frame(frame)

    with io.BytesIO() as out:
        canmatrix.formats.dump(db, out, "fibex")
        loaded = canmatrix.formats.loads_flat(out.getvalue(), "fibex")

    assert loaded.frames[0].transmitters == []
    assert loaded.frames[0].signals[0].receivers == []


def _multiplexed_fibex(is_little_endian):
    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Msg", arbitration_id=canmatrix.ArbitrationId(0x123), size=8)
    for name, start_bit, size, multiplex in [
            ("Mux", 0, 8, "Multiplexor"), ("Page0", 8, 16, 0), ("Page1a", 8, 8, 1), ("Page1b", 16, 8, 1),
            ("Static", 24, 8, None)]:
        frame.add_signal(canmatrix.Signal(name, start_bit=start_bit, size=size, is_signed=False,
                                          is_little_endian=is_little_endian, multiplex=multiplex))
    db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump(db, out, "fibex")
    return frame, out.getvalue()


def _layout(frame):
    return sorted((sig.name, sig.start_bit, sig.size, sig.is_little_endian, sig.multiplex) for sig in frame.signals)


@pytest.mark.parametrize("is_little_endian", [True, False])
def test_fibex_load_multiplexed_frame(is_little_endian):
    pytest.importorskip("lxml")
    frame, exported = _multiplexed_fibex(is_little_endian)

    loaded = canmatrix.formats.loads_flat(exported, "fibex").frames[0]

    assert _layout(loaded) == _layout(frame)
    for data, names in [(b"\x00\x01\x02\x03", {"Mux", "Page0", "Static"}),
                        (b"\x01\x01\x02\x03", {"Mux", "Page1a", "Page1b", "Static"})]:
        decoded = {name: value.raw_value for name, value in loaded.decode(data + bytes(4)).items()}
        assert set(decoded) == names
        assert decoded == {name: value.raw_value for name, value in frame.decode(data + bytes(4)).items()}


def test_fibex_load_multiplexed_frame_with_positions_in_segment():
    """Other tools count the positions of multiplexed signals from the start of their segment."""
    lxml_etree = pytest.importorskip("lxml.etree")
    frame, exported = _multiplexed_fibex(True)
    root = lxml_etree.fromstring(exported)
    ns = {"fx": root.nsmap["fx"]}
    for pdu_name, segment_position in [("PDU_Msg_DYNPART_0", 8), ("PDU_Msg_DYNPART_1", 8),
                                       ("PDU_Msg_STATIC_PART_PDU", 24)]:
        positions = root.xpath("//fx:PDU[@ID='{}']//fx:BIT-POSITION".format(pdu_name), namespaces=ns)
        assert positions
        for position in positions:
            position.text = str(int(position.text) - segment_position)

    loaded = canmatrix.formats.loads_flat(lxml_etree.tostring(root), "fibex").frames[0]

    assert _layout(loaded) == _layout(frame)


def _fibex_secoc_frame():
    frame = canmatrix.Frame("Sec", arbitration_id=canmatrix.ArbitrationId(2), size=8)
    frame.add_signal(canmatrix.Signal("S", size=8))
    frame.add_attribute("SC_Message", "yes")
    return frame


def _fibex_export(db):
    out = io.BytesIO()
    canmatrix.formats.dump(db, out, "fibex")
    return out.getvalue().decode("utf-8")


def test_fibex_secoc_missing_define_warns_and_skips(caplog):
    lxml_etree = pytest.importorskip("lxml.etree")
    db = CanMatrix()
    db.add_frame(_fibex_secoc_frame())
    with caplog.at_level(logging.WARNING):
        xml = _fibex_export(db)  # crashed with TypeError on int(None) before #1107 round 4
    assert "Sec" in caplog.text and "SCP_AuthInfoTxLength" in caplog.text
    assert "SCP_FreshnessValueTxLength" in caplog.text
    # byte-length adjustment skipped, SecOC attributes not written
    root = lxml_etree.fromstring(xml.encode("utf-8"))
    assert not root.xpath("//*[local-name()='AUTH-INFO-TX-LENGTH']")
    assert not root.xpath("//*[local-name()='FRESHNESS-VALUE-TX-LENGTH']")
    assert [e.text for e in root.xpath("//*[local-name()='BYTE-LENGTH']")] == ["8", "8", "8"]


def test_fibex_secoc_define_without_default_warns_and_skips(caplog):
    pytest.importorskip("lxml.etree")
    db = CanMatrix()
    db.add_frame(_fibex_secoc_frame())
    db.add_frame_defines("SCP_AuthInfoTxLength", "INT 0 255")
    db.add_frame_defines("SCP_FreshnessValueTxLength", "INT 0 255")
    with caplog.at_level(logging.WARNING):
        xml = _fibex_export(db)  # crashed with TypeError on int(None) before #1107 round 4
    assert "SCP_AuthInfoTxLength" in caplog.text
    assert "AUTH-INFO-TX-LENGTH" not in xml


def test_fibex_secoc_with_defaults_unchanged(caplog):
    lxml_etree = pytest.importorskip("lxml.etree")
    db = CanMatrix()
    db.add_frame(_fibex_secoc_frame())
    db.add_frame_defines("SCP_AuthInfoTxLength", "INT 0 255")
    db.add_define_default("SCP_AuthInfoTxLength", "32")
    db.add_frame_defines("SCP_FreshnessValueTxLength", "INT 0 255")
    db.add_define_default("SCP_FreshnessValueTxLength", "16")
    with caplog.at_level(logging.WARNING):
        xml = _fibex_export(db)
    assert caplog.text == ""
    root = lxml_etree.fromstring(xml.encode("utf-8"))
    assert [e.text for e in root.xpath("//*[local-name()='AUTH-INFO-TX-LENGTH']")] == ["32"]
    # PDU byte length adjusted (8 - (32+16)//8 = 2), SecOC PDU and FRAME keep frame.size
    assert sorted(e.text for e in root.xpath("//*[local-name()='BYTE-LENGTH']")) == ["2", "8", "8"]


def _fibex_mux_frame(with_dynamic=True):
    frame = canmatrix.Frame("F", arbitration_id=canmatrix.ArbitrationId(1), size=8)
    frame.add_signal(canmatrix.Signal("Mux", start_bit=0, size=4, multiplex="Multiplexor"))
    if with_dynamic:
        frame.add_signal(canmatrix.Signal("Dyn", start_bit=8, size=8, multiplex=0))
    frame.add_signal(canmatrix.Signal("Stat", start_bit=16, size=8))
    return frame


def test_fibex_invalid_multiplexer_warns_and_skips(caplog):
    lxml_etree = pytest.importorskip("lxml.etree")
    db = CanMatrix()
    db.add_frame(_fibex_mux_frame(with_dynamic=False))
    with caplog.at_level(logging.WARNING):
        xml = _fibex_export(db)  # previously exported a partial multiplexer after a print warning
    assert "invalid multiplexer" in caplog.text and "F" in caplog.text
    root = lxml_etree.fromstring(xml.encode("utf-8"))
    assert not root.xpath("//*[local-name()='MULTIPLEXER']")
    assert root.xpath("//*[local-name()='PDU']")  # the PDU itself is still exported


def test_fibex_multiplex_part_short_names_match_ids():
    lxml_etree = pytest.importorskip("lxml.etree")
    db = CanMatrix()
    db.add_frame(_fibex_mux_frame())
    root = lxml_etree.fromstring(_fibex_export(db).encode("utf-8"))
    for part_name in ("DYNAMIC-PART", "STATIC-PART"):
        part = root.xpath("//*[local-name()='%s']" % part_name)[0]
        short_name = part.xpath("./*[local-name()='SHORT-NAME']")[0].text
        # owner decision #1107 round 4: container elements use their ID as
        # SHORT-NAME; previously a stale loop variable named an arbitrary signal
        assert short_name == part.get("ID")
