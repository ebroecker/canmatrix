# -*- coding: utf-8 -*-
import io
import textwrap

import pytest

import canmatrix.formats

pytest.importorskip("ldfparser")

LDF = textwrap.dedent("""\
    LIN_description_file;
    LIN_protocol_version = "2.1";
    LIN_language_version = "2.1";
    LIN_speed = 19.2 kbps;
    Nodes {
      Master: Control, 5 ms, 0.1 ms;
      Slaves: Sensor;
    }
    Signals {
      Temperature: 8, 80, Sensor, Control;
      Angle: 8, 10, Sensor, Control;
      Counter: 8, 7, Sensor, Control;
      Serial: 16, {1, 2}, Sensor, Control;
    }
    Frames {
      Status: 10, Sensor, 5 {
        Temperature, 0;
        Angle, 8;
        Counter, 16;
        Serial, 24;
      }
    }
    Node_attributes {
      Sensor {
        LIN_protocol = "2.1";
        configured_NAD = 0x1;
        product_id = 0x1, 0x1, 0;
        response_error = Counter;
        P2_min = 50 ms;
        ST_min = 0 ms;
        N_As_timeout = 1000 ms;
        N_Cr_timeout = 1000 ms;
        configurable_frames { Status; }
      }
    }
    Schedule_tables {
      Table { Status delay 10 ms; }
    }
    Signal_encoding_types {
      TemperatureEncoding {
        physical_value, 0, 250, 0.1, -8, "C";
        logical_value, 255, "invalid";
      }
      AngleEncoding { physical_value, 0, 200, -0.5, 50, "deg"; }
    }
    Signal_representation {
      TemperatureEncoding: Temperature;
      AngleEncoding: Angle;
    }
    """)


@pytest.fixture
def frame(tmp_path):
    path = tmp_path / "test.ldf"
    path.write_text(LDF)
    matrix = next(iter(canmatrix.formats.loadp(str(path)).values()))
    return matrix.frame_by_name("Status")


@pytest.mark.parametrize("name, minimum, maximum, initial_value, raw_initial_value", (
    ("Temperature", "-8", "17", "0", 80),
    ("Angle", "-50", "50", "45", 10),
    ("Counter", "0", "255", "7", 7),
    ("Serial", "0", "65535", "513", 0x0201),
))
def test_physical_values(frame, name, minimum, maximum, initial_value, raw_initial_value):
    signal = frame.signal_by_name(name)
    to_float = signal.float_factory
    assert signal.min == to_float(minimum)
    assert signal.max == to_float(maximum)
    assert signal.initial_value == to_float(initial_value)
    assert signal.phys2raw() == raw_initial_value


def test_export_to_dbc(frame):
    matrix = canmatrix.CanMatrix()
    matrix.add_frame(frame)
    output = io.BytesIO()
    canmatrix.formats.dump(matrix, output, "dbc")
    dbc = output.getvalue().decode("iso-8859-1")
    assert 'SG_ Temperature : 0|8@1+ (0.1,-8) [-8|17] "C"' in dbc
    assert 'BA_ "GenSigStartValue" SG_ 10 Temperature 80;' in dbc
