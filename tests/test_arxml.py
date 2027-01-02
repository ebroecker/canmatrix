# -*- coding: utf-8 -*-
import copy
import os
import re
import pytest
import canmatrix.formats
import canmatrix.formats.arxml
import decimal
import lxml.etree

import pytest

try:
    from pathlib import Path
except ImportError:
    from pathlib2 import Path


def test_ecu_extract():
    test_file = "tests/files/arxml/MyECU.ecuc.arxml"
    db = canmatrix.formats.arxml.load(test_file)['']
    assert db.frames is not None
    assert len(db.frames) == 2
    assert len(db.frames[0].signals) == 3
    assert len(db.frames[1].signals) == 1


def test_get_signals_from_container_i_pdu():
    test_file = "tests/files/arxml/ARXMLContainerTest.arxml"
    matrix = canmatrix.formats.arxml.load(test_file)
    assert matrix["New_CanCluster"].frames[0].signals[0].name == 'Header_ID'
    assert matrix["New_CanCluster"].frames[0].signals[1].name == 'Header_DLC'
    assert matrix["New_CanCluster"].frames[0].pdus[0].name == 'PDU_Contained_1'
    assert matrix["New_CanCluster"].frames[0].pdus[0].signals[0].name == 'PDU_Contained_1_Signal1'
    assert matrix["New_CanCluster"].frames[0].pdus[0].signals[0].attributes["SysSignalName"] == 'PDU_Contained_1_Signal1_905db81da40081cb'


@pytest.mark.parametrize("static_part", [True, False])
@pytest.mark.parametrize("byte_order, start_position", [
    ("<SELECTOR-FIELD-BYTE-ORDER>MOST-SIGNIFICANT-BYTE-FIRST</SELECTOR-FIELD-BYTE-ORDER>", 7),
    ("<SELECTOR-FIELD-BYTE-ORDER>MOST-SIGNIFICANT-BYTE-LAST</SELECTOR-FIELD-BYTE-ORDER>", 0),
    ("", 0),
])
def test_multiplexed_i_pdu_of_autosar_4(byte_order, start_position, static_part):
    import io
    import re

    db = canmatrix.CanMatrix()
    for index, (name, start_bit) in enumerate((("Counter", 56), ("Speed", 8), ("Torque", 8))):
        frame = canmatrix.Frame(name, arbitration_id=canmatrix.ArbitrationId(index + 1), size=8)
        frame.add_signal(canmatrix.Signal(name, start_bit=start_bit, size=8, is_signed=False))
        db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml")
    # the first frame gets a multiplexed PDU, the exported PDUs are its parts
    multiplexed_pdu = """<MULTIPLEXED-I-PDU>
      <SHORT-NAME>Multiplexed</SHORT-NAME>
      <LENGTH>8</LENGTH>
      <DYNAMIC-PARTS><DYNAMIC-PART><DYNAMIC-PART-ALTERNATIVES>
        <DYNAMIC-PART-ALTERNATIVE>
          <I-PDU-REF DEST="I-SIGNAL-I-PDU">/PDU/PDU_Speed</I-PDU-REF>
          <SELECTOR-FIELD-CODE>1</SELECTOR-FIELD-CODE>
        </DYNAMIC-PART-ALTERNATIVE>
        <DYNAMIC-PART-ALTERNATIVE>
          <I-PDU-REF DEST="I-SIGNAL-I-PDU">/PDU/PDU_Torque</I-PDU-REF>
          <SELECTOR-FIELD-CODE>0xC8</SELECTOR-FIELD-CODE>
        </DYNAMIC-PART-ALTERNATIVE>
      </DYNAMIC-PART-ALTERNATIVES></DYNAMIC-PART></DYNAMIC-PARTS>
      {}
      <SELECTOR-FIELD-LENGTH>8</SELECTOR-FIELD-LENGTH>
      <SELECTOR-FIELD-START-POSITION>{}</SELECTOR-FIELD-START-POSITION>
      <STATIC-PARTS><STATIC-PART>
        <I-PDU-REF DEST="I-SIGNAL-I-PDU">/PDU/PDU_Counter</I-PDU-REF>
      </STATIC-PART></STATIC-PARTS>
    </MULTIPLEXED-I-PDU>""".format(byte_order, start_position)
    if not static_part:
        multiplexed_pdu = re.sub("(?s)<STATIC-PARTS>.*</STATIC-PARTS>", "", multiplexed_pdu)
    text = out.getvalue().decode().replace("<I-SIGNAL-I-PDU>", multiplexed_pdu + "<I-SIGNAL-I-PDU>", 1).replace(
        '<PDU-REF DEST="I-SIGNAL-I-PDU">/PDU/PDU_Counter<', '<PDU-REF DEST="MULTIPLEXED-I-PDU">/PDU/Multiplexed<')

    frame = canmatrix.formats.loads_flat(text.encode(), "arxml").frame_by_id(canmatrix.ArbitrationId(1))

    for selector, name in ((1, "Speed"), (200, "Torque")):
        decoded = frame.decode(bytes([selector, 50, 0, 0, 0, 0, 0, 7]))
        expected = {"Multiplexor": selector, name: 50}
        if static_part:
            expected["Counter"] = 7
        assert {key: value.raw_value for key, value in decoded.items()} == expected


@pytest.mark.parametrize("names", [("Selector", "Selector"), ("SelectorA", "SelectorB")])
@pytest.mark.parametrize("byte_order, start_position, selector_start", [
    ("MOST-SIGNIFICANT-BYTE-FIRST", 7, 0),
    ("MOST-SIGNIFICANT-BYTE-LAST", 6, 6),
    # the signal has another byte order than the field, but the same bits
    ("MOST-SIGNIFICANT-BYTE-LAST", 6, 0),
])
def test_selector_mapped_in_dynamic_part(byte_order, start_position, selector_start, names):
    import io

    is_little_endian = selector_start == 6
    db = canmatrix.CanMatrix()
    for index, (name, selector) in enumerate(zip(("Speed", "Torque"), names)):
        frame = canmatrix.Frame(name, arbitration_id=canmatrix.ArbitrationId(index + 1), size=8)
        frame.add_signal(canmatrix.Signal(selector, start_bit=selector_start, size=2, is_signed=False,
                                          is_little_endian=is_little_endian, values={1: "speed", 2: "torque"}))
        frame.add_signal(canmatrix.Signal(name, start_bit=8, size=8, is_signed=False))
        db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml")
    # the first frame gets a multiplexed PDU, the exported PDUs are its alternatives
    alternatives = "".join("""<DYNAMIC-PART-ALTERNATIVE>
          <I-PDU-REF DEST="I-SIGNAL-I-PDU">/PDU/PDU_{}</I-PDU-REF>
          <SELECTOR-FIELD-CODE>{}</SELECTOR-FIELD-CODE>
        </DYNAMIC-PART-ALTERNATIVE>""".format(*item) for item in (("Speed", 1), ("Torque", 2)))
    multiplexed_pdu = """<MULTIPLEXED-I-PDU>
      <SHORT-NAME>Multiplexed</SHORT-NAME>
      <LENGTH>8</LENGTH>
      <DYNAMIC-PARTS><DYNAMIC-PART><DYNAMIC-PART-ALTERNATIVES>{}</DYNAMIC-PART-ALTERNATIVES></DYNAMIC-PART></DYNAMIC-PARTS>
      <SELECTOR-FIELD-BYTE-ORDER>{}</SELECTOR-FIELD-BYTE-ORDER>
      <SELECTOR-FIELD-LENGTH>2</SELECTOR-FIELD-LENGTH>
      <SELECTOR-FIELD-START-POSITION>{}</SELECTOR-FIELD-START-POSITION>
    </MULTIPLEXED-I-PDU>""".format(alternatives, byte_order, start_position)
    text = out.getvalue().decode().replace("<I-SIGNAL-I-PDU>", multiplexed_pdu + "<I-SIGNAL-I-PDU>", 1).replace(
        '<PDU-REF DEST="I-SIGNAL-I-PDU">/PDU/PDU_Speed<', '<PDU-REF DEST="MULTIPLEXED-I-PDU">/PDU/Multiplexed<')

    frame = canmatrix.formats.loads_flat(text.encode(), "arxml").frame_by_id(canmatrix.ArbitrationId(1))

    assert sorted(signal.name for signal in frame.signals) == [names[0], "Speed", "Torque"]
    assert frame.signal_by_name(names[0]).is_multiplexer
    for selector, name in ((1, "Speed"), (2, "Torque")):
        data = bytes([selector << 6, 50, 0, 0, 0, 0, 0, 0])
        decoded = frame.decode(data)
        assert {key: value.raw_value for key, value in decoded.items()} == {names[0]: selector, name: 50}
        assert decoded[names[0]].named_value == name.lower()
        assert frame.encode({names[0]: selector, name: 50}) == data


def test_get_signals_from_secured_pdu():
    test_file = "tests/files/arxml/ARXMLSecuredPDUTest.arxml"
    matrix = canmatrix.formats.arxml.load(test_file)
    assert matrix["CAN"].frames[0].signals[0].name == 'someTestSignal'
    assert matrix["CAN"].frames[0].signals[1].name == 'Signal'


def test_unit_of_physical_props():
    import io
    import re

    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Engine", arbitration_id=canmatrix.ArbitrationId(1), size=8)
    frame.add_signal(canmatrix.Signal("Speed", size=16, is_signed=False, unit="rpm"))
    frame.add_signal(canmatrix.Signal("Counter", start_bit=16, size=8, is_signed=False))
    db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml")
    # only the first system signal refers to a unit
    text = re.sub("<UNIT-REF.*?</UNIT-REF>", "", out.getvalue().decode())
    text = text.replace("</SYSTEM-SIGNAL>", """<PHYSICAL-PROPS>
      <SW-DATA-DEF-PROPS-VARIANTS><SW-DATA-DEF-PROPS-CONDITIONAL>
        <UNIT-REF DEST="UNIT">/DataType/Unit/Speed</UNIT-REF>
      </SW-DATA-DEF-PROPS-CONDITIONAL></SW-DATA-DEF-PROPS-VARIANTS>
    </PHYSICAL-PROPS></SYSTEM-SIGNAL>""", 1)

    frame = canmatrix.formats.loads_flat(text.encode(), "arxml").frames[0]

    assert {signal.name: signal.unit for signal in frame.signals} == {"Speed": "rpm", "Counter": ""}


def test_min_max():
    test_file = "tests/files/arxml/ARXML_min_max.arxml"
    matrix = canmatrix.formats.arxml.load(test_file)
    assert matrix["New_CanCluster"].frames[0].signals[0].is_signed is False


def test_header_id_of_contained_pdu_is_unsigned():
    path = os.path.join(os.path.dirname(__file__), "files", "arxml", "ARXMLContainerTest.arxml")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    header_id = "<HEADER-ID-SHORT-HEADER>{}</HEADER-ID-SHORT-HEADER>"
    text = text.replace(header_id.format(15), header_id.format(0xABCDEF), 1)
    frame = canmatrix.formats.loads(text.encode("utf-8"), "arxml")["New_CanCluster"].frames[0]

    decoded = frame.decode(bytes([0xAB, 0xCD, 0xEF, 4, 1, 2, 3, 4]) + bytes(8))

    assert decoded["Header_ID"][0].raw_value == 0xABCDEF
    assert decoded["pdus"][0]["PDU_Contained_1"]["PDU_Contained_1_Signal1"].raw_value == 1


def test_min_max_from_data_constr():
    """min/max must be read from INTERNAL-CONSTRS inside DATA-CONSTR-RULE,
    factor/offset are applied afterwards (#797)."""
    test_file = "tests/files/arxml/ARXMLDataConstrTest.arxml"
    matrix = canmatrix.formats.arxml.load(test_file)
    signal = matrix["New_CanCluster"].frames[0].signals[0]
    assert signal.min == 0
    assert signal.max == 250


def test_arxml_export_keeps_data_constr():
    """The export must write the limits the loader reads back, so that a signal
    which narrows its raw range keeps that range across an ARXML round trip."""
    import io

    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("EngineData", arbitration_id=canmatrix.ArbitrationId(0x100), size=8)
    frame.add_signal(canmatrix.Signal("Narrowed", start_bit=0, size=8, is_signed=False,
                                      factor=0.5, offset=-40, min=-20, max=60))
    frame.add_signal(canmatrix.Signal("FullRange", start_bit=8, size=8, is_signed=False,
                                      factor=1, offset=0))
    db.add_frame(frame)

    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml", arVersion="4.1.0")
    xml = out.getvalue()

    # only the narrowed signal gets a constraint, and its limits are written as raw values
    assert xml.count(b"<DATA-CONSTR>") == 1
    assert b"<LOWER-LIMIT>40</LOWER-LIMIT>" in xml
    assert b"<UPPER-LIMIT>200</UPPER-LIMIT>" in xml

    back = canmatrix.formats.loads_flat(xml, "arxml")
    signals = {signal.name: signal for signal in back.frames[0].signals}
    assert signals["Narrowed"].min == -20
    assert signals["Narrowed"].max == 60
    assert signals["FullRange"].min == 0
    assert signals["FullRange"].max == 255


def test_arxml_roundtrip_keeps_data_constr():
    import io

    matrix = canmatrix.formats.arxml.load("tests/files/arxml/ARXMLDataConstrTest.arxml")
    out = io.BytesIO()
    canmatrix.formats.dump(matrix, out, "arxml", arVersion="4.1.0")

    back = canmatrix.formats.loads_flat(out.getvalue(), "arxml")
    signal = back.frames[0].signals[0]
    assert signal.min == 0
    assert signal.max == 250


def test_arxml_export_keeps_float_limits():
    """The loader cannot derive the limits of a float signal from its raw range,
    so the export must write them, or they come back as the int32 range."""
    import io

    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("EngineData", arbitration_id=canmatrix.ArbitrationId(0x100), size=8)
    frame.add_signal(canmatrix.Signal("Temperature", start_bit=0, size=32, is_signed=True,
                                      is_float=True, min=-40, max=150))
    db.add_frame(frame)

    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml", arVersion="4.1.0")

    back = canmatrix.formats.loads_flat(out.getvalue(), "arxml")
    signal = back.frames[0].signals[0]
    assert signal.is_float
    assert signal.min == -40
    assert signal.max == 150


def test_arxml_export_keeps_signedness():
    import io

    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("EngineData", arbitration_id=canmatrix.ArbitrationId(0x100), size=8)
    frame.add_signal(canmatrix.Signal("Signed", start_bit=0, size=12, is_signed=True))
    frame.add_signal(canmatrix.Signal("Unsigned", start_bit=16, size=8, is_signed=False))
    db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml", arVersion="4.1.0")
    xml = out.getvalue()
    assert xml.count(b"<BASE-TYPE-ENCODING>2C</BASE-TYPE-ENCODING>") == 1
    assert xml.count(b"<BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>") == 1

    loaded = canmatrix.formats.loads_flat(xml, "arxml").frames[0]
    assert loaded.signal_by_name("Signed").is_signed
    assert not loaded.signal_by_name("Unsigned").is_signed
    decoded = loaded.decode(bytes([0xFF, 0x0F, 0xFF, 0, 0, 0, 0, 0]))
    assert decoded["Signed"].raw_value == -1
    assert decoded["Unsigned"].raw_value == 255


@pytest.mark.parametrize("ar_version", ["3.2.3", "4.1.0"])
def test_arxml_export_can_fd_behavior(ar_version):
    import io

    db = canmatrix.CanMatrix()
    db.add_frame(canmatrix.Frame("Msg", arbitration_id=canmatrix.ArbitrationId(0x123), size=64, is_fd=True))
    outfile = io.BytesIO()
    canmatrix.formats.dump({"": db}, outfile, "arxml", arVersion=ar_version)
    exported = outfile.getvalue()

    # each element is allowed only once
    assert exported.count(b"<CAN-FRAME-RX-BEHAVIOR>CAN-FD<") == 1
    assert exported.count(b"<CAN-FRAME-TX-BEHAVIOR>CAN-FD<") == 1
    assert canmatrix.formats.loads_flat(exported, "arxml").frames[0].is_fd


def test_signal_group_system_name():
    """group name = I-SIGNAL-GROUP short name, sys_name = SHORT-NAME of the
    referenced SYSTEM-SIGNAL-GROUP; both must survive a re-export (#777)."""
    matrix = canmatrix.formats.arxml.load("tests/files/arxml/ARXMLSignalGroupTest.arxml")
    frames = [f for cluster in matrix.values() for f in cluster.frames]
    frame = [f for f in frames if f.name == "FRAME_testFrame1"][0]
    assert len(frame.signalGroups) == 1
    group = frame.signalGroups[0]
    assert group.name == "SIGGRP_auto"
    assert group.sys_name == "SIGGRP_system"
    assert len(group.signals) == 2

    # roundtrip: re-export keeps both names
    import io
    out = io.BytesIO()
    canmatrix.formats.dump(dict(matrix), out, "arxml")
    text = out.getvalue()
    assert b"SIGGRP_auto" in text
    assert b"SIGGRP_system" in text
    assert b"/Signal/SIGGRP_system" in text


def test_signal_group_with_e2e_protection():
    import io

    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Info", arbitration_id=canmatrix.ArbitrationId(1), size=8)
    frame.add_signal(canmatrix.Signal("Counter", size=8, is_signed=False))
    frame.add_signal_group("Group", 1, ["Counter"])
    db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml")
    group = """<TRANSFORMATION-TECHNOLOGY>
      <SHORT-NAME>E2E</SHORT-NAME>
      <TRANSFORMATION-DESCRIPTIONS><END-TO-END-TRANSFORMATION-DESCRIPTION>
        <PROFILE-NAME>PROFILE_02</PROFILE-NAME>
      </END-TO-END-TRANSFORMATION-DESCRIPTION></TRANSFORMATION-DESCRIPTIONS>
    </TRANSFORMATION-TECHNOLOGY>
    <I-SIGNAL-GROUP>
      <SHORT-NAME>Protected</SHORT-NAME>
      <I-SIGNAL-REFS><I-SIGNAL-REF DEST="I-SIGNAL">/ISignal/Counter</I-SIGNAL-REF></I-SIGNAL-REFS>
      <TRANSFORMATION-I-SIGNAL-PROPSS><END-TO-END-TRANSFORMATION-I-SIGNAL-PROPS>
        <TRANSFORMER-REF DEST="TRANSFORMATION-TECHNOLOGY">/ISignal/E2E</TRANSFORMER-REF>
        <DATA-IDS><DATA-ID>123</DATA-ID><DATA-ID>124</DATA-ID></DATA-IDS>
        <DATA-LENGTH>64</DATA-LENGTH>
      </END-TO-END-TRANSFORMATION-I-SIGNAL-PROPS></TRANSFORMATION-I-SIGNAL-PROPSS>
    </I-SIGNAL-GROUP>"""
    text = out.getvalue().decode().replace("<I-SIGNAL>", group + "<I-SIGNAL>", 1).replace(
        '<SIGNAL-REF DEST="I-SIGNAL">/ISignal/Group</SIGNAL-REF>',
        '<I-SIGNAL-GROUP-REF DEST="I-SIGNAL-GROUP">/ISignal/Protected</I-SIGNAL-GROUP-REF>')

    signal_group, = canmatrix.formats.loads_flat(text.encode(), "arxml").frames[0].signalGroups

    assert signal_group.name == "Protected"
    assert [signal.name for signal in signal_group] == ["Counter"]
    properties = signal_group.e2e_properties
    assert (properties.profile, properties.data_ids, properties.data_length) == ("PROFILE_02", [123, 124], 64)


def test_signal_group_of_contained_pdu():
    path = os.path.join(os.path.dirname(__file__), "files", "arxml", "ARXMLContainerTest.arxml")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    package = "/VectorAutosarExplorerGeneratedObjects/I_SIGNALS/"
    group = """<I-SIGNAL-GROUP>
      <SHORT-NAME>Group</SHORT-NAME>
      <I-SIGNAL-REFS><I-SIGNAL-REF DEST="I-SIGNAL">{}PDU_Contained_1_Signal1</I-SIGNAL-REF></I-SIGNAL-REFS>
    </I-SIGNAL-GROUP>""".format(package)
    last_mapping = "<START-POSITION>31</START-POSITION>\n                </I-SIGNAL-TO-I-PDU-MAPPING>"
    text = text.replace(last_mapping, last_mapping + """<I-SIGNAL-TO-I-PDU-MAPPING>
      <SHORT-NAME>GroupMapping</SHORT-NAME>
      <I-SIGNAL-GROUP-REF DEST="I-SIGNAL-GROUP">{}Group</I-SIGNAL-GROUP-REF>
    </I-SIGNAL-TO-I-PDU-MAPPING>""".format(package), 1).replace("<I-SIGNAL>", group + "<I-SIGNAL>", 1)

    pdu = canmatrix.formats.loads(text.encode("utf-8"), "arxml")["New_CanCluster"].frames[0].pdus[0]

    assert [(g.name, [signal.name for signal in g]) for g in pdu.signalGroups] == [
        ("Group", ["PDU_Contained_1_Signal1"])]


def test_decode_compu_method_1():
    test_file = "tests/files/arxml/ARXMLCompuMethod1.arxml"
    ea = canmatrix.formats.arxml.Earxml()
    ea.open(test_file)
    compu_method = ea.find("COMPU-METHOD")
    # default_float_factory = decimal.Decimal
    values, factor, offset, unit, const = canmatrix.formats.arxml.decode_compu_method(compu_method, ea, float)
    assert values == {'0': 'no trailer detected', '1': 'trailer detected'}
    assert factor == 42
    assert offset == 17


def test_decode_compu_method_with_empty_coefficient():
    import io

    with open("tests/files/arxml/ARXMLCompuMethod1.arxml", encoding="utf-8") as f:
        text = f.read()
    assert "</COMPU-DENOMINATOR>" in text
    ea = canmatrix.formats.arxml.Earxml()
    ea.open(io.BytesIO(text.replace("</COMPU-DENOMINATOR>", "<V/></COMPU-DENOMINATOR>").encode("utf-8")))
    values, factor, offset, unit, const = canmatrix.formats.arxml.decode_compu_method(
        ea.find("COMPU-METHOD"), ea, decimal.Decimal)
    assert (factor, offset) == (42, 17)


def test_decode_compu_method_ranges():
    """value-to-text rules with ranges (LOWER != UPPER) must not be dropped (#667)."""
    ea = canmatrix.formats.arxml.Earxml()
    ea.open("tests/files/arxml/ARXMLCompuMethodRanges.arxml")
    compu_method = ea.find("COMPU-METHOD")
    value_ranges = []
    values, factor, offset, unit, const = canmatrix.formats.arxml.decode_compu_method(
        compu_method, ea, float, value_ranges)
    assert values == {'0': 'off'}
    assert value_ranges == [
        {'min': 1, 'max': 5, 'label': 'low range'},
        {'min': 6, 'max': 10, 'label': 'high range'}]


def test_signal_scale_ranges_from_arxml():
    """range value-tables must reach the signal's scale_ranges (#667)."""
    matrix = canmatrix.formats.arxml.load("tests/files/arxml/ARXMLCompuMethodRanges.arxml")
    frames = [f for c in matrix.values() for f in c.frames]
    muxer = [s for f in frames for s in f.signals if s.name == 'myMuxer'][0]
    assert muxer.values == {0: 'off'}
    assert muxer.scale_ranges == [
        {'min': 1, 'max': 5, 'label': 'low range'},
        {'min': 6, 'max': 10, 'label': 'high range'}]
    # signals without value ranges keep empty scale_ranges
    others = [s for f in frames for s in f.signals if s.name != 'myMuxer']
    assert all(s.scale_ranges == [] for s in others)


@pytest.mark.parametrize("ar_version", ["3.2.3", "4.1.0"])
def test_arxml_export_unique_names(ar_version):
    import io

    # an ECU receives its own frame, and a signal has the name of the frame
    db = canmatrix.CanMatrix()
    for ecu in ("Gateway", "Dash"):
        db.add_ecu(canmatrix.Ecu(ecu))
    frame = canmatrix.Frame("Status", arbitration_id=1, size=8, transmitters=["Gateway"])
    frame.add_signal(canmatrix.Signal("Status", size=8, receivers=["Gateway", "Dash"]))
    frame.add_signal(canmatrix.Signal("Counter", start_bit=8, size=8, receivers=["Gateway"]))
    db.add_frame(frame)

    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml", arVersion=ar_version)

    imported = canmatrix.formats.loads_flat(out.getvalue(), "arxml").frames[0]
    assert imported.transmitters == ["Gateway"]
    assert {s.name: sorted(s.receivers) for s in imported.signals} == {
        "Status": ["Dash", "Gateway"], "Counter": ["Gateway"]}

    paths = []
    for short_name in lxml.etree.fromstring(out.getvalue()).iter("{*}SHORT-NAME"):
        parents = reversed(list(short_name.iterancestors()))
        paths.append("/".join(filter(None, (parent.findtext("{*}SHORT-NAME") for parent in parents))))
    assert len(paths) == len(set(paths))


def test_arxml_3_roundtrip():
    """dbc -> arxml 3.2.3 -> dbc must keep all frames (#813).

    AUTOSAR 3.x uses the generic PHYSICAL-CHANNEL element (CAN-PHYSICAL-CHANNEL
    exists only since AUTOSAR 4.x); the importer has to look for both.
    """
    import io

    with open("tests/files/dbc/test_frame_decoding.dbc", "rb") as dbc_file:
        db_source = canmatrix.formats.load(dbc_file, "dbc")
    out = io.BytesIO()
    canmatrix.formats.dump(db_source, out, "arxml", arVersion="3.2.3")

    matrix = canmatrix.formats.loads(out.getvalue(), "arxml")
    frames = {frame.name: frame for cluster in matrix.values() for frame in cluster.frames}
    assert len(frames) == 4
    assert "FRAME_testFrame1" in frames
    assert "FRAME_testFrame2" in frames
    assert "FRAME_testFrameFloat" in frames
    assert "FRAME_muxTestFrame" in frames
    assert frames["FRAME_testFrame1"].arbitration_id.id == 1
    assert frames["FRAME_testFrame2"].arbitration_id.id == 2


def test_arxml_3_roundtrip_keeps_type():
    import io

    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Msg", arbitration_id=canmatrix.ArbitrationId(1), size=64, is_fd=True)
    types = [("Signed", 12, True, False), ("Unsigned", 12, False, False), ("Signed2", 10, True, False),
             ("Single", 32, True, True), ("Double", 64, True, True)]
    for number, (name, size, is_signed, is_float) in enumerate(types):
        frame.add_signal(canmatrix.Signal(name, start_bit=64 * number, size=size, is_signed=is_signed,
                                          is_float=is_float))
    db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml", arVersion="3.2.3")

    loaded = canmatrix.formats.loads_flat(out.getvalue(), "arxml").frames[0]
    assert [(sig.name, sig.size, sig.is_signed, sig.is_float) for sig in loaded.signals] == types
    data = frame.encode({"Signed": -5, "Unsigned": 4095, "Signed2": -1, "Single": -1.5, "Double": 2.25})
    assert [value.raw_value for value in loaded.decode(data).values()] == [-5, 4095, -1, -1.5, 2.25]


def test_arxml_limits_with_negative_factor():
    import io

    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Steering", arbitration_id=canmatrix.ArbitrationId(0x100), size=8)
    frame.add_signal(canmatrix.Signal("Angle", size=12, factor="-0.5", offset=10, min=-90, max=60, initial_value=30))
    db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml", arVersion="4.1.0")
    xml = out.getvalue().decode("utf-8")
    limits = re.findall("<LOWER-LIMIT>(.*)</LOWER-LIMIT>\\s*<UPPER-LIMIT>(.*)</UPPER-LIMIT>", xml)
    assert limits == [("-100", "200"), ("-100", "200")]  # the COMPU-SCALE and the DATA-CONSTR

    # version 1.4.0 exported the raw limits in the wrong order
    old_xml = re.sub("LIMIT>(-100|200)<", lambda match: "LIMIT>%s<" % {"-100": "200", "200": "-100"}[match.group(1)], xml)
    assert "<LOWER-LIMIT>200</LOWER-LIMIT>" in old_xml
    for text in (xml, old_xml):
        signal = canmatrix.formats.loads_flat(text.encode("utf-8"), "arxml").frames[0].signals[0]
        assert (signal.min, signal.max) == (-90, 60)
        assert signal.phys2raw() == -40  # the start value


@pytest.mark.parametrize("ar_version", ["4.1.0", "3.2.3"])
def test_arxml_export_keeps_scaling_precision(ar_version):
    import io

    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("EngineData", arbitration_id=canmatrix.ArbitrationId(0x100), size=8)
    frame.add_signal(canmatrix.Signal("CoolantTemp", start_bit=0, size=16, factor="0.01", offset="-40.25"))
    db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml", arVersion=ar_version)

    signal = canmatrix.formats.loads_flat(out.getvalue(), "arxml").frames[0].signal_by_name("CoolantTemp")
    assert (str(signal.factor), str(signal.offset)) == ("0.01", "-40.25")


@pytest.mark.parametrize("ar_version", ["4.1.0", "3.2.3"])
def test_arxml_export_keeps_scaling_of_signal_with_values(ar_version):
    import io

    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("EngineData", arbitration_id=canmatrix.ArbitrationId(0x100), size=8)
    frame.add_signal(canmatrix.Signal(
        "State", start_bit=0, size=8, is_signed=False, factor="0.5", offset="-40", min="-40", max="87.5",
        values={0: "off", 1: "on"}))
    db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml", arVersion=ar_version)
    assert b"<CATEGORY>SCALE_LINEAR_AND_TEXTTABLE</CATEGORY>" in out.getvalue()
    # the limits of the linear scale are internal values
    assert b"<UPPER-LIMIT>255</UPPER-LIMIT>" in out.getvalue()

    signal = canmatrix.formats.loads_flat(out.getvalue(), "arxml").frames[0].signal_by_name("State")
    assert signal.factor == decimal.Decimal("0.5")
    assert signal.offset == decimal.Decimal("-40")
    assert signal.values == {0: "off", 1: "on"}


@pytest.mark.parametrize("number, text", [
    (decimal.Decimal("0.01"), "0.01"),
    (0.01, "0.01"),
    (decimal.Decimal("1.0000000000000000001"), "1.0000000000000000001"),
    (decimal.Decimal("-40"), "-40.0"),
])
def test_format_scaling(number, text):
    assert canmatrix.formats.arxml._format_scaling(number) == text


@pytest.mark.parametrize("name", ["ARXMLCompuMethodRanges.arxml", "ARXMLSignalGroupTest.arxml"])
def test_empty_display_name_unit(name, tmp_path):
    # empty <DISPLAY-NAME/> must give unit "" and not None, exporters call len()/strip() on it
    path = os.path.join(os.path.dirname(__file__), "files", "arxml", name)
    matrix = list(canmatrix.formats.loadp(path).values())[0]
    signals = [s for f in matrix.frames for s in f.signals]
    assert signals
    assert all(s.unit == "" for s in signals)
    for ext in ("sym", "kcd"):
        canmatrix.formats.dumpp({"": matrix}, str(tmp_path / ("out." + ext)))


@pytest.mark.parametrize("ar_version", ["3.2.3", "4.1.0"])
def test_arxml_export_signals_with_same_name(ar_version):
    import io

    db = canmatrix.CanMatrix()
    for ecu in ("Gateway", "Dash", "Brake"):
        db.add_ecu(canmatrix.Ecu(ecu))
    engine = canmatrix.Frame("Engine", arbitration_id=canmatrix.ArbitrationId(1), size=8, transmitters=["Gateway"])
    engine.add_signal(canmatrix.Signal("Temp", size=8, is_signed=False, factor="0.5", offset="-40", unit="degC",
                                       receivers=["Dash"], comment="coolant", values={1: "cold"}))
    gearbox = canmatrix.Frame("Gearbox", arbitration_id=canmatrix.ArbitrationId(2), size=8, transmitters=["Dash"])
    gearbox.add_signal(canmatrix.Signal("Temp", size=16, is_signed=False, factor="0.01", unit="K",
                                        receivers=["Brake"], comment="oil"))
    gearbox.add_signal(canmatrix.Signal("Speed", start_bit=16, size=12, is_signed=False, receivers=["Brake"], comment="rpm"))
    engine.add_signal_group("Data", 1, ["Temp"])
    gearbox.add_signal_group("Data", 1, ["Temp", "Speed"])
    db.add_frame(engine)
    db.add_frame(gearbox)

    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml", arVersion=ar_version)
    imported = canmatrix.formats.loads_flat(out.getvalue(), "arxml")

    for frame in db.frames:
        imported_frame = imported.frame_by_id(frame.arbitration_id)
        for signal in frame.signals:
            imported_signal = imported_frame.signal_by_name(signal.name)
            for attribute in ("size", "factor", "offset", "initial_value", "unit", "receivers", "comment", "values"):
                assert (attribute, getattr(imported_signal, attribute)) == (attribute, getattr(signal, attribute))
        assert [sorted(s.name for s in g.signals) for g in imported_frame.signalGroups] == [
            sorted(s.name for s in g.signals) for g in frame.signalGroups]


@pytest.mark.parametrize("ar_version", ["3.2.3", "4.1.0"])
def test_arxml_export_start_value(ar_version):
    import io

    signals = [
        canmatrix.Signal("Unsigned", start_bit=0, size=8, is_signed=False, initial_value=5),
        canmatrix.Signal("Signed", start_bit=8, size=8, is_signed=True, initial_value=-128),
        canmatrix.Signal("Zero", start_bit=16, size=8, is_signed=False, factor="0.5", offset=-40, initial_value=0),
        canmatrix.Signal("RawZero", start_bit=24, size=8, is_signed=False, factor="0.5", offset=-40, initial_value=-40),
        canmatrix.Signal("NotAvailable", start_bit=32, size=8, is_signed=False, max=250, initial_value=255),
        canmatrix.Signal("Float", start_bit=64, size=32, is_float=True, initial_value=1.5),
        canmatrix.Signal("TooLarge", start_bit=40, size=8, is_signed=False, initial_value=256),
        canmatrix.Signal("TooSmall", start_bit=48, size=8, is_signed=True, initial_value=-129),
        canmatrix.Signal("NoBits", start_bit=56, size=0),
    ]
    db = canmatrix.CanMatrix()
    db.add_frame(canmatrix.Frame("Frame", arbitration_id=1, size=12, signals=signals))

    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml", arVersion=ar_version)
    imported = canmatrix.formats.loads_flat(out.getvalue(), "arxml").frames[0]

    assert {signal.name: signal.initial_value for signal in imported.signals} == {
        "Unsigned": 5, "Signed": -128, "Zero": 0, "RawZero": -40, "NotAvailable": 255, "Float": 1.5,
        "TooLarge": 0, "TooSmall": 0, "NoBits": 0}
    # the order of the elements is a part of the schema
    signal_tag, init_tag = ("SYSTEM-SIGNAL", "INIT-VALUE-REF") if ar_version[0] == "3" else ("I-SIGNAL", "INIT-VALUE")
    elements = lxml.etree.fromstring(out.getvalue()).iter("{*}" + signal_tag)
    children = {element[0].text: [lxml.etree.QName(child).localname for child in element] for element in elements}
    assert children["Unsigned"][children["Unsigned"].index("LENGTH") - 1] == init_tag
    assert [name for name in children if init_tag not in children[name]] == ["TooLarge", "TooSmall"]


@pytest.mark.parametrize("ar_version", ["3.2.3", "4.1.0"])
def test_arxml_cycle_time_of_multiplexed_frame(ar_version):
    import io

    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Mux", arbitration_id=1, size=8, cycle_time=20)
    frame.add_signal(canmatrix.Signal("Selector", start_bit=0, size=8, is_signed=False, multiplex="Multiplexor"))
    frame.add_signal(canmatrix.Signal("First", start_bit=8, size=8, multiplex=0))
    frame.add_signal(canmatrix.Signal("Second", start_bit=8, size=8, multiplex=1))
    db.add_frame(frame)

    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml", arVersion=ar_version)
    assert canmatrix.formats.loads_flat(out.getvalue(), "arxml").frames[0].cycle_time == 20

    # move the timing to the dynamic parts, the fastest one counts
    root = lxml.etree.fromstring(out.getvalue())
    timing = next(root.iter("{*}I-PDU-TIMING-SPECIFICATION", "{*}I-PDU-TIMING-SPECIFICATIONS"))
    static_pdu = timing.getparent()
    static_pdu.remove(timing)
    dynamic_pdus = [pdu for pdu in root.iter(static_pdu.tag) if pdu is not static_pdu]
    for pdu, cycle_time in zip(dynamic_pdus, ("0.5", "0.1")):
        next(timing.iter("{*}VALUE")).text = cycle_time
        pdu.insert(2, copy.deepcopy(timing))
    assert canmatrix.formats.loads_flat(lxml.etree.tostring(root), "arxml").frames[0].cycle_time == 100


@pytest.mark.parametrize("ar_version", ["3.2.3", "4.1.0"])
def test_arxml_export_cycle_time(ar_version):
    import io

    cycle_times = {"Fast": 1, "Normal": 20, "Odd": 1001, "Slow": 10000, "Event": 0}
    db = canmatrix.CanMatrix()
    for number, (name, cycle_time) in enumerate(cycle_times.items(), 1):
        frame = canmatrix.Frame(name, arbitration_id=number, size=8, cycle_time=cycle_time)
        frame.add_signal(canmatrix.Signal("Signal%d" % number, size=8))
        db.add_frame(frame)

    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml", arVersion=ar_version)
    imported = canmatrix.formats.loads_flat(out.getvalue(), "arxml")

    assert {frame.name: frame.cycle_time for frame in imported.frames} == {
        "FRAME_" + name: cycle_time for name, cycle_time in cycle_times.items()}
    # the order of the elements is a part of the schema
    timing = "I-PDU-TIMING-SPECIFICATION" if ar_version[0] == "3" else "I-PDU-TIMING-SPECIFICATIONS"
    pdus = [pdu for pdu in lxml.etree.fromstring(out.getvalue()).iter("{*}SIGNAL-I-PDU", "{*}I-SIGNAL-I-PDU")]
    children = {pdu[0].text: [lxml.etree.QName(child).localname for child in pdu] for pdu in pdus}
    assert children["PDU_Normal"][:3] == ["SHORT-NAME", "LENGTH", timing]
    assert timing not in children["PDU_Event"]


@pytest.mark.parametrize("text, value", [
    ("0", 0), ("12", 12), (" 12 ", 12), ("-12", -12), ("0x1F", 31), ("0b101", 5), ("012", 10), ("00", 0), ("-012", -10)])
def test_parse_integer(text, value):
    assert canmatrix.formats.arxml._parse_integer(text) == value


def test_arxml_octal_numbers():
    import io

    db = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=1, size=8)
    frame.add_signal(canmatrix.Signal("Sig", start_bit=8, size=8))
    db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump({"": db}, out, "arxml")

    root = lxml.etree.fromstring(out.getvalue())
    for path in ("{*}IDENTIFIER", "{*}I-SIGNAL-TO-I-PDU-MAPPING/{*}START-POSITION"):
        root.find(".//" + path).text = "020"
    frame = canmatrix.formats.loads_flat(lxml.etree.tostring(root), "arxml").frames[0]
    assert frame.arbitration_id.id == 16
    assert frame.signals[0].start_bit == 16
