# -*- coding: utf-8 -*-
import io
import struct
import textwrap

import pytest

import canmatrix.formats

pytest.importorskip("canopen")


def create_eds(*objects, **extra_keys):
    """Create an EDS file with (index, name, data type, size) variables, which are all mapped to one transmit PDO.

    :param extra_keys: more keys for each variable, like LowLimit
    """
    pdo_objects = [0x1800, 0x1A00]
    lines = [
        "[DeviceInfo]",
        "ProductName=Device",
        "[MandatoryObjects]",
        "SupportedObjects=0",
        "[OptionalObjects]",
        "SupportedObjects={}".format(len(pdo_objects)),
    ]
    lines += ["{}=0x{:04X}".format(i, index) for i, index in enumerate(pdo_objects, 1)]
    lines += ["[ManufacturerObjects]", "SupportedObjects={}".format(len(objects))]
    lines += ["{}=0x{:04X}".format(i, obj[0]) for i, obj in enumerate(objects, 1)]
    lines.append(textwrap.dedent("""\
        [1800]
        ParameterName=TPDO 1
        ObjectType=0x9
        SubNumber=2
        [1800sub0]
        ParameterName=Highest sub-index supported
        ObjectType=0x7
        DataType=0x0005
        AccessType=ro
        DefaultValue=1
        [1800sub1]
        ParameterName=COB-ID used by TPDO
        ObjectType=0x7
        DataType=0x0007
        AccessType=rw
        DefaultValue=0x181
        [1A00]
        ParameterName=TPDO 1 mapping
        ObjectType=0x9
        SubNumber={}
        [1A00sub0]
        ParameterName=Number of mapped objects
        ObjectType=0x7
        DataType=0x0005
        AccessType=rw
        DefaultValue={}""").format(len(objects) + 1, len(objects)))
    for i, (index, name, data_type, size) in enumerate(objects, 1):
        lines.append(textwrap.dedent("""\
            [1A00sub{:X}]
            ParameterName=Mapped object {}
            ObjectType=0x7
            DataType=0x0007
            AccessType=rw
            DefaultValue=0x{:04X}00{:02X}
            [{:04X}]
            ParameterName={}
            ObjectType=0x7
            DataType=0x{:04X}
            AccessType=ro
            PDOMapping=1""").format(i, i, index, size, index, name, data_type))
        lines += ["{}={}".format(key, value) for key, value in extra_keys.items()]
    return "\n".join(lines)


def load_eds(eds):
    return canmatrix.formats.loads_flat(eds.encode("ascii"), import_type="eds")


def load_objects(*objects, **extra_keys):
    return load_eds(create_eds(*objects, **extra_keys))


@pytest.mark.parametrize("data_type, size, is_signed, is_float", (
    (0x01, 1, False, False),
    (0x02, 8, True, False),
    (0x03, 16, True, False),
    (0x04, 32, True, False),
    (0x05, 8, False, False),
    (0x06, 16, False, False),
    (0x07, 32, False, False),
    (0x08, 32, True, True),
    (0x10, 24, True, False),
    (0x11, 64, True, True),
    (0x12, 40, True, False),
    (0x13, 48, True, False),
    (0x14, 56, True, False),
    (0x15, 64, True, False),
    (0x16, 24, False, False),
    (0x18, 40, False, False),
    (0x19, 48, False, False),
    (0x1A, 56, False, False),
    (0x1B, 64, False, False),
))
def test_data_types(data_type, size, is_signed, is_float):
    matrix = load_objects((0x2000, "Value", data_type, size))
    for frame_name in ("SDO_receive", "SDO_transmit", "TPDO_1"):
        signal = matrix.frame_by_name(frame_name).signal_by_name("Value")
        assert (signal.size, signal.is_signed, signal.is_float) == (size, is_signed, is_float)
        if not is_float:
            assert signal.min == (-2 ** (size - 1) if is_signed else 0)
            assert signal.max == 2 ** (size - is_signed) - 1


@pytest.mark.parametrize("data_type", (0x0C, 0x0D))
def test_time_types_are_only_loaded_in_pdos(data_type):
    matrix = load_objects((0x2000, "Time", data_type, 48))
    assert matrix.frame_by_name("SDO_receive").signal_by_name("Time") is None
    assert matrix.frame_by_name("TPDO_1").signal_by_name("Time").size == 48


def test_decode_pdo():
    matrix = load_objects(
        (0x2000, "Temperature", 0x02, 8),
        (0x2001, "Pressure", 0x08, 32),
        (0x2002, "Running", 0x01, 1),
    )
    frame = matrix.frame_by_name("TPDO_1")
    decoded = frame.decode(struct.pack("<bfB", -40, 1.5, 1))
    assert decoded["Temperature"].phys_value == -40
    assert decoded["Pressure"].phys_value == 1.5
    assert decoded["Running"].phys_value == 1


def test_low_limit_is_not_an_offset():
    matrix = load_objects((0x2000, "Speed", 0x03, 16), LowLimit=-3000, HighLimit=3000)
    frame = matrix.frame_by_name("TPDO_1")
    signal = frame.signal_by_name("Speed")
    assert (signal.offset, signal.min, signal.max) == (0, -3000, 3000)
    assert frame.decode(struct.pack("<h", 1500))["Speed"].phys_value == 1500
    assert frame.encode({"Speed": -1500}) == struct.pack("<h", -1500)


def test_limits_are_scaled_by_the_factor():
    matrix = load_objects((0x2000, "Voltage", 0x06, 16), Factor=0.5, LowLimit=10, HighLimit=100)
    frame = matrix.frame_by_name("TPDO_1")
    signal = frame.signal_by_name("Voltage")
    assert (signal.factor, signal.min, signal.max) == (0.5, 5, 50)
    assert frame.decode(struct.pack("<H", 40))["Voltage"].phys_value == 20


def test_missing_limits_follow_the_factor():
    matrix = load_objects((0x2000, "Voltage", 0x06, 16), Factor=0.5)
    signal = matrix.frame_by_name("TPDO_1").signal_by_name("Voltage")
    assert (signal.min, signal.max) == (0, 32767.5)


@pytest.mark.parametrize("cob_id, arbitration_id, extended", (
    ("0x181", 0x181, False),
    ("0x40000181", 0x181, False),  # no RTR allowed
    ("0x38ABCDEF", 0x18ABCDEF, True),
    ("0x20000181", 0x181, True),
))
def test_cob_id(cob_id, arbitration_id, extended):
    eds = create_eds((0x2000, "Value", 0x05, 8)).replace("DefaultValue=0x181", "DefaultValue=" + cob_id)
    frame = load_eds(eds).frame_by_name("TPDO_1")
    assert (frame.arbitration_id.id, frame.arbitration_id.extended) == (arbitration_id, extended)


def test_mapped_object_that_is_not_in_the_dictionary():
    """The object keeps its place in the frame, also when it is the last one."""
    eds = create_eds((0x2000, "First", 0x05, 8), (0x2001, "Second", 0x06, 16), (0x2002, "Third", 0x07, 32))
    for missing, names in (("2001", ["First", "Third"]), ("2002", ["First", "Second"])):
        frame = load_eds(eds.replace("DefaultValue=0x" + missing, "DefaultValue=0x2FFF")).frame_by_name("TPDO_1")
        assert [signal.name for signal in frame.signals] == names
        assert frame.size == 7


@pytest.mark.parametrize("product_name", ("", "ProductName=\n"))
def test_missing_product_name(product_name):
    eds = create_eds((0x2000, "Value", 0x05, 8)).replace("ProductName=Device\n", product_name)
    matrix = load_eds(eds)
    assert sorted(ecu.name for ecu in matrix.ecus) == ["DUMMY", "PLC"]
    assert matrix.frame_by_name("TPDO_1").transmitters == ["DUMMY"]


def test_missing_number_of_mapped_objects():
    eds = create_eds((0x2000, "First", 0x05, 8), (0x2001, "Second", 0x06, 16))
    expected = load_eds(eds).frame_by_name("TPDO_1")
    frame = load_eds(eds.replace("DefaultValue=2\n", "")).frame_by_name("TPDO_1")
    assert [signal.name for signal in frame.signals] == ["First", "Second"]
    assert [signal.start_bit for signal in frame.signals] == [0, 8]
    assert frame.size == expected.size == 3


def test_compact_mapping_without_default_values():
    """Such a mapping does not tell which objects are mapped, but the file can be loaded."""
    eds = create_eds((0x2000, "Value", 0x05, 8))
    start = eds.index("[1A00]")
    eds = eds[:start] + textwrap.dedent("""\
        [1A00]
        ParameterName=TPDO 1 mapping
        ObjectType=0x8
        DataType=0x0007
        AccessType=rw
        CompactSubObj=1
        """) + eds[eds.index("[2000]"):]
    matrix = load_eds(eds)
    assert matrix.frame_by_name("TPDO_1").signals == []
    assert matrix.frame_by_name("SDO_receive").signal_by_name("Value").size == 8


@pytest.mark.parametrize("data_type", (0x00, 0x0E, 0x17))
def test_reserved_data_types_are_only_loaded_in_pdos(data_type):
    matrix = load_objects((0x2000, "Reserved", data_type, 8), (0x2001, "Value", 0x05, 8))
    assert matrix.frame_by_name("SDO_receive").signal_by_name("Reserved") is None
    frame = matrix.frame_by_name("TPDO_1")
    assert [(signal.name, signal.start_bit) for signal in frame.signals] == [("Reserved", 0), ("Value", 8)]


def test_sdo_directions():
    matrix = load_objects((0x2000, "Value", 0x06, 16))
    node = matrix.frame_by_name("TPDO_1").transmitters[0]
    request = matrix.frame_by_name("SDO_receive")
    response = matrix.frame_by_name("SDO_transmit")
    node_id = response.arbitration_id.id - 0x580
    # the client sends requests with 0x600 + node id, the node answers with 0x580 + node id
    assert (request.arbitration_id.id, response.arbitration_id.id) == (0x600 + node_id, 0x580 + node_id)
    client = request.transmitters[0]
    assert client != node
    assert request.transmitters == [client]
    assert response.transmitters == [node]
    for signal in request.signals:
        assert signal.receivers == [node], signal.name
    for signal in response.signals:
        assert signal.receivers == [client], signal.name
    assert response.signal_by_name("Value") is not None


def create_group_object(index, name, object_type, *members):
    lines = [
        "[{:04X}]".format(index),
        "ParameterName={}".format(name),
        "ObjectType=0x{:X}".format(object_type),
        "SubNumber={}".format(len(members)),
    ]
    for subindex, (member_name, data_type) in enumerate(members):
        lines += [
            "[{:04X}sub{:X}]".format(index, subindex),
            "ParameterName={}".format(member_name),
            "ObjectType=0x7",
            "DataType=0x{:04X}".format(data_type),
            "AccessType=rw",
        ]
    return "\n".join(lines)


def test_signal_groups_of_records_and_arrays():
    eds = create_eds((0x2000, "Value", 0x06, 16))
    eds = eds.replace("[ManufacturerObjects]\nSupportedObjects=1\n",
                      "[ManufacturerObjects]\nSupportedObjects=4\n2=0x2001\n3=0x2002\n4=0x2003\n")
    eds = "\n".join((
        eds,
        create_group_object(0x2001, "Motor", 0x9, ("Number of entries", 0x05), ("Speed", 0x04), ("Label", 0x09)),
        create_group_object(0x2002, "Limits", 0x8, ("Number of entries", 0x05), ("Limit 1", 0x06), ("Limit 2", 0x06)),
        create_group_object(0x2003, "Pump", 0x9, ("Number of entries", 0x05), ("Speed", 0x06)),
    ))
    groups = {group.name: group for group in load_eds(eds).frame_by_name("SDO_receive").signalGroups}

    # the names repeat, but each group has the signals of its own object. mux_val is sub-index and index
    assert [(signal.name, signal.mux_val) for signal in groups["SG_R_Motor"].signals] == [
        ("Number_of_entries", 0x002001), ("Speed", 0x012001)]
    assert [(signal.name, signal.mux_val) for signal in groups["SG_A_Limits"].signals] == [
        ("Number_of_entries", 0x002002), ("Limit_1", 0x012002), ("Limit_2", 0x022002)]
    assert [(signal.name, signal.mux_val) for signal in groups["SG_R_Pump"].signals] == [
        ("Number_of_entries", 0x002003), ("Speed", 0x012003)]
    assert len({group.id for group in groups.values()}) == len(groups)


def test_nmt_response_signals_have_different_names():
    eds = create_eds((0x2000, "Value", 0x06, 16))
    matrix = canmatrix.formats.loads_flat(eds.encode("ascii"), import_type="eds", generic=True)
    frame = matrix.frame_by_name("NMT_Response_Frame_In")
    assert [(signal.name, signal.start_bit) for signal in frame.signals] == [
        ("NMT_Response_1", 0), ("NMT_Response_2", 32)]


@pytest.mark.parametrize("via_dbc", [False, True])
def test_decode_sdo_frames(via_dbc):
    eds = create_eds((0x2000, "Value", 0x06, 16))
    eds = eds.replace("[ManufacturerObjects]\nSupportedObjects=1\n",
                      "[ManufacturerObjects]\nSupportedObjects=2\n2=0x2001\n")
    members = [("Number of entries", 0x05)] + [("Entry {}".format(i), 0x06) for i in range(1, 0x82)]
    matrix = load_eds(eds + "\n" + create_group_object(0x2001, "List", 0x8, *members))
    if via_dbc:
        out = io.BytesIO()
        canmatrix.formats.dump(matrix, out, "dbc")
        matrix = canmatrix.formats.loads_flat(out.getvalue(), import_type="dbc")

    def decode(frame_name, *data):
        decoded = matrix.frame_by_name(frame_name).decode(bytearray(data))
        return {name: signal.raw_value for name, signal in decoded.items()}

    # write 0x0201 to 0x2000, sub-index 0
    assert decode("SDO_receive", 0x2B, 0x00, 0x20, 0x00, 0x01, 0x02, 0, 0) == {"CCS": 1, "IDX": 0x2000, "Value": 0x201}
    # read the same object, and the response
    assert decode("SDO_receive", 0x40, 0x00, 0x20, 0x00, 0, 0, 0, 0)["IDX"] == 0x2000
    assert decode("SDO_transmit", 0x4B, 0x00, 0x20, 0x00, 0x01, 0x02, 0, 0) == {"SCS": 2, "IDX": 0x2000, "Value": 0x201}
    # a sub-index above 0x7F
    assert decode("SDO_receive", 0x2B, 0x01, 0x20, 0x80, 0x01, 0x02, 0, 0) == {
        "CCS": 1, "IDX": 0x802001, "Entry_128": 0x201}
