# -*- coding: utf-8 -*-

import decimal
import io
import json
import pytest

from canmatrix._canmatrix import CanMatrix
from canmatrix.Frame import Frame
from canmatrix.Signal import Signal
from canmatrix.ArbitrationId import ArbitrationId
from canmatrix.Define import Define
import canmatrix.formats


@pytest.fixture
def default_matrix():
    matrix = CanMatrix()
    some_define = Define("INT 0 65535")
    matrix.add_value_table("Options", {0: "North", 1: "South", 2: "East", 3: "West"})

    frame = Frame(name="test_frame", arbitration_id=10)
    frame.add_attribute("my_attribute1", "my_value1")
    signal = Signal(name="test_signal", size=8)
    signal.add_values(0xFF, "Init")
    signal.add_attribute("my_attribute2", "my_value2")
    frame.add_signal(signal)

    signal = Signal(name="multi", multiplex=True, size=3, unit="attosecond")
    frame.add_signal(signal)

    matrix.add_frame(frame)
    matrix.frame_defines["my_attribute1"] = some_define
    matrix.signal_defines["my_attribute2"] = some_define
    return matrix


def test_export_with_jsonall(default_matrix):
    """Check the jsonExportAll doesn't raise and export some additional field."""
    matrix = default_matrix
    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, "json", jsonExportAll=True)
    data = out_file.getvalue().decode("utf-8")
    assert "my_value1" in data
    assert "my_value2" in data
    assert "enumerations" in data
    assert "North" in data


def test_export_additional_frame_info(default_matrix):
    matrix = default_matrix
    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, "json", additionalFrameAttributes="my_attribute1")
    data = out_file.getvalue().decode("utf-8")
    assert "my_value1" in data


def test_export_long_signal_names():
    matrix = CanMatrix()
    frame = Frame(name="test_frame", arbitration_id=10)
    matrix.add_frame(frame)
    long_signal_name = "FAILURE_ZELL_UNTERTEMPERATUR_ENTLADEN_ALARM_IDX_01"
    assert len(long_signal_name) > 32
    signal = Signal(name=long_signal_name, size=8)
    frame.add_signal(signal)

    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, "json", jsonExportAll=True)
    data = json.loads(out_file.getvalue().decode("utf-8"))

    assert data['messages'][0]['signals'][0]['name'] == long_signal_name


def test_export_min_max():
    matrix = CanMatrix()
    frame = Frame(name="test_frame", size=6, arbitration_id=10)
    signal = Signal(name="someSigName", size=40, min=-5, max=42)
    frame.add_signal(signal)
    matrix.add_frame(frame)
    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, "json", jsonExportAll=True)
    data = json.loads(out_file.getvalue().decode("utf-8"))
    assert(data['messages'][0]['signals'][0]['min'] == '-5')
    assert(data['messages'][0]['signals'][0]['max'] == '42')


def test_import_min_max():
    json_input = """{
        "messages": [
            {
                "attributes": {},
                "comment": "",
                "id": 10,
                "is_extended_frame": false,
                "is_fd": false,
                "length": 6,
                "name": "test_frame",
                "signals": [
                    {
                        "attributes": {},
                        "bit_length": 40,
                        "comment": null,
                        "factor": "1",
                        "is_big_endian": false,
                        "is_float": false,
                        "is_signed": true,
                        "max": "42",
                        "min": "-5",
                        "name": "someSigName",
                        "offset": "0",
                        "start_bit": 0,
                        "values": {}
                    }
                ]
            }
        ]
    }"""
    matrix = canmatrix.formats.loads_flat(json_input, "json", jsonExportAll=True)
    assert matrix.frames[0].signals[0].min == -5
    assert matrix.frames[0].signals[0].max == 42


def test_import_native():
    json_input = """{
        "messages": [
            {
                "attributes": {},
                "comment": "",
                "id": 10,
                "is_extended_frame": false,
                "is_fd": false,
                "length": 6,
                "name": "test_frame",
                "signals": [
                    {
                        "attributes": {},
                        "bit_length": 40,
                        "comment": null,
                        "factor": 0.123,
                        "is_big_endian": false,
                        "is_float": false,
                        "is_signed": true,
                        "max": 42,
                        "min": -4.2,
                        "name": "someSigName",
                        "offset": 1,
                        "start_bit": 0,
                        "values": {}
                    }
                ]
            }
        ]
    }"""
    matrix = canmatrix.formats.loads_flat(json_input, "json", jsonExportAll=True)
    assert matrix.frames[0].signals[0].min == decimal.Decimal("-4.2")
    assert matrix.frames[0].signals[0].max == 42
    assert matrix.frames[0].signals[0].factor == decimal.Decimal("0.123")
    assert matrix.frames[0].signals[0].offset == 1


def test_import_export_enums():
    json_input = """{
        "enumerations": {
            "Options": {
                "0": "North",
                "1": "East",
                "2": "South",
                "3": "West"
            }
        },
        "messages": [
            {
                "attributes": {},
                "comment": "",
                "id": 10,
                "is_extended_frame": false,
                "is_fd": false,
                "length": 6,
                "name": "test_frame",
                "signals": [
                    {
                        "attributes": {},
                        "name": "someSigName",
                        "bit_length": 40,
                        "is_signed": true,
                        "start_bit": 0
                    }
                ]
            }
        ]
    }"""
    matrix = canmatrix.formats.loads_flat(json_input, "json")
    assert matrix.value_tables == {"Options": {0: "North", 1: "East", 2: "South", 3: "West"}}

    f_out = io.BytesIO()
    canmatrix.formats.json.dump(matrix, f_out, jsonExportAll=True)

    f_in = io.BytesIO(f_out.getvalue())
    new_matrix = canmatrix.formats.json.load(f_in)

    assert new_matrix.value_tables == {"Options": {"0": "North", "1": "East", "2": "South", "3": "West"}}


def test_export_native():
    matrix = CanMatrix()
    frame = Frame(name="test_frame", size=6, arbitration_id=10)
    signal = Signal(name="test_sig", size=40, is_float=True, min="-4.2", max=42, factor="0.123", offset=1)
    frame.add_signal(signal)
    matrix.add_frame(frame)
    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, "json", jsonNativeTypes=True)
    data = json.loads(out_file.getvalue().decode("utf-8"))
    assert (data['messages'][0]['signals'][0]['factor'] == 0.123)
    assert (data['messages'][0]['signals'][0]['offset'] == 1)


def test_export_canard():
    matrix = CanMatrix()
    frame = Frame(name="test_frame", size=6, arbitration_id=ArbitrationId(0x10))
    frame.add_signal(Signal("Speed", start_bit=8, size=16, factor="0.123", offset="-1"))
    matrix.add_frame(frame)
    outfile = io.BytesIO()
    canmatrix.formats.dump(matrix, outfile, "json", jsonExportCanard=True)

    assert json.loads(outfile.getvalue().decode("utf-8")) == {"messages": [{
        "name": "test_frame",
        "id": "0x10",
        "signals": {"8": {"name": "Speed", "bit_length": 16, "factor": 0.123, "offset": -1}},
    }]}


def test_export_all_native():
    matrix = CanMatrix()
    frame = Frame(name="test_frame", size=6, arbitration_id=10)
    signal = Signal(name="test_sig", size=40, is_float=True, min="-4.2", max=42, factor="0.123", offset=1)
    frame.add_signal(signal)
    matrix.add_frame(frame)
    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, "json", jsonExportAll=True, jsonNativeTypes=True)
    data = json.loads(out_file.getvalue().decode("utf-8"))
    assert (data['messages'][0]['signals'][0]['min'] == -4.2)
    assert (data['messages'][0]['signals'][0]['max'] == 42)
    assert (data['messages'][0]['signals'][0]['factor'] == 0.123)
    assert (data['messages'][0]['signals'][0]['offset'] == 1)
    assert (data['messages'][0]['is_fd'] is False)


def test_export_extended():
    matrix = CanMatrix()
    frame = Frame(name="test_frame", size=6, arbitration_id=ArbitrationId(extended=True, id=10))
    frame.pgn=22
    signal = Signal(name="someSigName", size=40)
    frame.add_signal(signal)
    matrix.add_frame(frame)
    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, "json")
#    data = json.loads(out_file.getvalue().decode("utf-8"))
    matrix = canmatrix.formats.loads_flat(out_file.getvalue().decode("utf-8"), "json", jsonExportAll=True)


def test_import_null_frame_comment_and_export_dbc():
    json_input = """{
        "messages": [
            {
                "comment": null,
                "id": 10,
                "length": 1,
                "name": "test_frame",
                "signals": [
                    {
                        "bit_length": 8,
                        "comment": null,
                        "name": "someSigName",
                        "start_bit": 0
                    }
                ]
            }
        ]
    }"""
    matrix = canmatrix.formats.loads_flat(json_input, "json")
    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, "dbc")
    assert b"CM_ BO_" not in out_file.getvalue()


@pytest.mark.parametrize("export_format", ["json", "yaml"])
@pytest.mark.parametrize("size", [2, 64])
def test_default_export_keeps_frame_length(export_format, size):
    matrix = canmatrix.CanMatrix()
    matrix.add_frame(Frame(name="test_frame", size=size, arbitration_id=10, is_fd=size > 8))

    exported = io.BytesIO()
    canmatrix.formats.dump(matrix, exported, export_format)
    reloaded = canmatrix.formats.loads_flat(exported.getvalue(), export_format)

    assert reloaded.frames[0].size == size


def test_export_native_types_omits_none_min_max():
    """jsonExportAll + jsonNativeTypes: signals without min/max must not crash.

    None bounds mean "not specified" and are omitted from native exports
    (owner decision, #1119 round 5.5); set bounds export as native numbers.
    """
    matrix = CanMatrix()
    frame = Frame(name="test_frame", size=6, arbitration_id=10)
    frame.add_signal(Signal(name="no_bounds", size=8, min=None, max=None))
    frame.add_signal(Signal(name="bounded", size=8, min=1, max=5))
    matrix.add_frame(frame)

    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, "json", jsonExportAll=True, jsonNativeTypes=True)
    data = json.loads(out_file.getvalue().decode("utf-8"))
    signals = {s["name"]: s for s in data["messages"][0]["signals"]}

    assert "min" not in signals["no_bounds"]
    assert "max" not in signals["no_bounds"]
    assert signals["bounded"]["min"] == 1
    assert signals["bounded"]["max"] == 5


def test_export_non_native_keeps_none_min_max_string():
    """Legacy behavior: without jsonNativeTypes, None bounds export as 'None' strings."""
    matrix = CanMatrix()
    frame = Frame(name="test_frame", size=6, arbitration_id=10)
    frame.add_signal(Signal(name="no_bounds", size=8, min=None, max=None))
    matrix.add_frame(frame)

    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, "json", jsonExportAll=True)
    data = json.loads(out_file.getvalue().decode("utf-8"))
    signal = data["messages"][0]["signals"][0]

    assert signal["min"] == "None"
    assert signal["max"] == "None"

def test_import_none_min_max_string_becomes_unset():
    """Legacy roundtrip: the deliberate 'None' strings are read back as unset (None).

    Before this fix the import crashed with InvalidOperation on the 'None'
    string; simply skipping it would have silently kept the construction-time
    calculated defaults (fabricated limits), so the string is mapped to None
    (owner decision #1119 round 5.5, point 3 ripple).
    """
    matrix = CanMatrix()
    frame = Frame(name="test_frame", size=6, arbitration_id=10)
    frame.add_signal(Signal(name="no_bounds", size=8, min=None, max=None))
    frame.add_signal(Signal(name="bounded", size=8, min=1, max=5))
    matrix.add_frame(frame)

    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, "json", jsonExportAll=True)
    reloaded = canmatrix.formats.loads_flat(out_file.getvalue(), "json")
    signals = {s.name: s for s in reloaded.frames[0].signals}

    assert signals["no_bounds"].min is None
    assert signals["no_bounds"].max is None
    assert signals["bounded"].min == 1
    assert signals["bounded"].max == 5
