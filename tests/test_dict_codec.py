# -*- coding: utf-8 -*-

import io
from decimal import Decimal

import pytest
yaml = pytest.importorskip("yaml")

from canmatrix._canmatrix import CanMatrix
from canmatrix.Frame import Frame
from canmatrix.Signal import Signal
from canmatrix.ArbitrationId import ArbitrationId
from canmatrix.Ecu import Ecu
from canmatrix.compare import compare_db
from canmatrix.FloatFactory import FloatFactory
import canmatrix.formats

EXPORT_ALL_OPTIONS = {"json": {"jsonExportAll": True}, "yaml": {"yamlExportAll": True}}


def round_trip(matrix, export_type):
    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, export_type, **EXPORT_ALL_OPTIONS[export_type])
    return canmatrix.formats.loads_flat(out_file.getvalue(), export_type)


@pytest.fixture
def rich_matrix():
    matrix = CanMatrix()
    matrix.add_ecu(Ecu(name="testBU"))

    matrix.add_global_defines("BusType", "STRING")
    matrix.global_defines["BusType"].set_default("CAN")
    matrix.add_ecu_defines("NodeLayer", "STRING")
    matrix.ecu_defines["NodeLayer"].set_default("base")
    matrix.add_frame_defines("GenMsgCycleTime", "INT 0 65535")
    matrix.frame_defines["GenMsgCycleTime"].set_default("50")
    matrix.add_signal_defines("GenSigStartValue", "INT 0 65535")
    matrix.signal_defines["GenSigStartValue"].set_default("0")

    frame = Frame(name="test_frame", arbitration_id=ArbitrationId(0x123), size=8)
    frame.is_fd = True
    frame.add_attribute("GenMsgCycleTime", "100")
    frame.add_transmitter("testBU")

    multiplexer = Signal(name="muxer", start_bit=0, size=8, is_little_endian=True, multiplex="Multiplexor")
    frame.add_signal(multiplexer)
    muxed_zero = Signal(name="muxed_zero", start_bit=8, size=8, is_little_endian=True, multiplex=0)
    muxed_zero.add_attribute("GenSigStartValue", "5")
    frame.add_signal(muxed_zero)
    muxed_one = Signal(name="muxed_one", start_bit=8, size=8, is_little_endian=True, multiplex=1)
    frame.add_signal(muxed_one)

    frame.add_signal_group("test_group", 1, ["muxer", "muxed_zero"])
    matrix.add_frame(frame)
    matrix.update_ecu_list()
    return matrix


@pytest.mark.parametrize("export_type", ["json", "yaml"])
def test_define_defaults_round_trip(rich_matrix, export_type):
    new_matrix = round_trip(rich_matrix, export_type)
    assert new_matrix.global_defines["BusType"].defaultValue == "CAN"
    assert new_matrix.ecu_defines["NodeLayer"].defaultValue == "base"
    assert new_matrix.frame_defines["GenMsgCycleTime"].defaultValue == "50"
    assert new_matrix.signal_defines["GenSigStartValue"].defaultValue == "0"


@pytest.mark.parametrize("export_type", ["json", "yaml"])
def test_only_explicit_attributes_round_trip(rich_matrix, export_type):
    new_matrix = round_trip(rich_matrix, export_type)
    new_frame = new_matrix.frames[0]
    # the explicitly set attributes survive ...
    assert dict(new_frame.attributes) == {"GenMsgCycleTime": "100"}
    assert dict(new_frame.signal_by_name("muxed_zero").attributes) == {"GenSigStartValue": "5"}
    # ... and define defaults are not materialized as explicit attributes
    assert dict(new_frame.signal_by_name("muxed_one").attributes) == {}
    # defaults still apply through attribute lookup
    assert new_frame.signal_by_name("muxed_one").attribute("GenSigStartValue", db=new_matrix) == "0"


@pytest.mark.parametrize("export_type", ["json", "yaml"])
def test_signal_group_round_trip(rich_matrix, export_type):
    new_matrix = round_trip(rich_matrix, export_type)
    group = new_matrix.frames[0].signal_group_by_name("test_group")
    assert group is not None
    assert group.id == 1
    assert sorted(signal.name for signal in group.signals) == ["muxed_zero", "muxer"]


@pytest.mark.parametrize("export_type", ["json", "yaml"])
def test_fd_flag_round_trip(rich_matrix, export_type):
    new_matrix = round_trip(rich_matrix, export_type)
    assert new_matrix.frames[0].is_fd is True


@pytest.mark.parametrize("export_type", ["json", "yaml"])
def test_zero_max_round_trip(export_type):
    matrix = CanMatrix()
    frame = Frame(name="test_frame", arbitration_id=ArbitrationId(0x123), size=8)
    frame.add_signal(Signal(name="negative_only", start_bit=0, size=16, is_signed=True,
                            factor=0.1, min=-500, max=0))
    matrix.add_frame(frame)
    new_signal = round_trip(matrix, export_type).frames[0].signal_by_name("negative_only")
    # a max of 0 is falsy and must not be replaced by the computed raw range maximum
    assert new_signal.min == -500
    assert new_signal.max == 0


@pytest.mark.parametrize("export_type, options", [
    ("json", {"jsonExportAll": True, "jsonNativeTypes": True}),
    ("yaml", {"yamlExportAll": True}),
])
def test_native_numbers_round_trip(export_type, options):
    matrix = CanMatrix()
    frame = Frame(name="test_frame", arbitration_id=ArbitrationId(0x123), size=8)
    frame.add_signal(Signal(name="voltage", start_bit=0, size=16, is_signed=False,
                            factor="0.1", offset="-0.3", min="0.7", max="20.3", initial_value="1.1"))
    matrix.add_frame(frame)
    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, export_type, **options)
    new_signal = canmatrix.formats.loads_flat(out_file.getvalue(), export_type).frames[0].signal_by_name("voltage")
    assert new_signal.factor == Decimal("0.1")
    assert new_signal.offset == Decimal("-0.3")
    assert new_signal.min == Decimal("0.7")
    assert new_signal.max == Decimal("20.3")
    assert new_signal.initial_value == Decimal("1.1")


@pytest.mark.parametrize("export_type, options", [
    ("json", {"jsonExportAll": True, "jsonNativeTypes": True}),
    ("yaml", {"yamlExportAll": True}),
])
def test_native_whole_numbers_round_trip(export_type, options):
    # exact in a float, but the shortest text of this float is 1.152921504606847e+18
    number = 2 ** 60
    matrix = CanMatrix()
    frame = Frame(name="test_frame", arbitration_id=ArbitrationId(0x123), size=8)
    frame.add_signal(Signal(name="counter", start_bit=0, size=64, is_signed=True, factor=number, offset=-number,
                            min=-number, max=2 * number, initial_value=number))
    matrix.add_frame(frame)
    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, export_type, **options)
    new_signal = canmatrix.formats.loads_flat(out_file.getvalue(), export_type).frames[0].signal_by_name("counter")
    assert new_signal.factor == new_signal.initial_value == number
    assert new_signal.offset == new_signal.min == -number
    assert new_signal.max == 2 * number


@pytest.mark.parametrize("text, export_type", [
    (b'{"messages": [{"name": "F", "id": 1, "length": 8, "signals": [{"name": "S", "start_bit": 0,'
     b' "bit_length": 8, "factor": 0.1, "min": 0.0, "max": 0.3, "initial_value": 0.3}]}]}', export_type)
    for export_type in ("json", "yaml")  # yaml can read json
])
def test_initial_value_with_float_factory(text, export_type):
    float_factory = FloatFactory.get_float_factory()
    try:
        signal = canmatrix.formats.loads_flat(text, export_type, float_factory=float).frames[0].signals[0]
        # not above the maximum, which would be replaced by the minimum
        assert signal.phys2raw() == 3
    finally:
        FloatFactory.set_float_factory(float_factory)


@pytest.mark.parametrize("export_type", ["json", "yaml"])
def test_multiplexing_round_trip(rich_matrix, export_type):
    new_matrix = round_trip(rich_matrix, export_type)
    new_frame = new_matrix.frames[0]
    assert new_frame.signal_by_name("muxer").is_multiplexer is True
    # a selector value of 0 is falsy and must not be dropped
    assert new_frame.signal_by_name("muxed_zero").mux_val == 0
    assert new_frame.signal_by_name("muxed_one").mux_val == 1


def _collect_differences(result):
    differences = []
    if result.type is not None and result.result not in (None, "equal"):
        differences.append("%s %s" % (result.result, result.type))
    for child in result.children:
        differences.extend(_collect_differences(child))
    return differences


@pytest.mark.parametrize("export_type", ["json", "yaml"])
def test_round_trip_compares_equal(rich_matrix, export_type):
    new_matrix = round_trip(rich_matrix, export_type)
    assert _collect_differences(compare_db(rich_matrix, new_matrix)) == []
