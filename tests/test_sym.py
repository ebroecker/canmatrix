# -*- coding: utf-8 -*-
import decimal
import io
import os
import struct
import sys
import textwrap
from itertools import chain
from pprint import pprint

import pytest

from canmatrix._canmatrix import CanMatrix
from canmatrix.Frame import Frame
from canmatrix.Signal import Signal
import canmatrix.formats.dbc
import canmatrix.formats.sym


def test_export_multiplexor_without_multiplexed_signals():
    dbc = io.BytesIO(textwrap.dedent(u'''\
        BO_ 2 OnlyMultiplexor: 8 Vector__XXX
         SG_ Page M : 0|8@1+ (1,0) [0|255] "" Vector__XXX
         SG_ Speed : 8|16@1+ (0.5,0) [0|100] "km/h" Vector__XXX
        ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc)

    f = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f)
    f.seek(0)
    frame = canmatrix.formats.sym.load(f).frame_by_name("OnlyMultiplexor")

    assert frame.size == 8
    assert [signal.name for signal in frame.signals] == ["Page", "Speed"]
    decoded = frame.decode(bytearray([3, 40, 0, 0, 0, 0, 0, 0]))
    assert decoded["Page"].raw_value == 3
    assert decoded["Speed"].phys_value == 20


def test_colliding_mux_values():
    f = io.BytesIO(
        textwrap.dedent(
            '''\
            FormatVersion=5.0 // Do not edit this line!
            Title="a file"

            {SEND}

            [MuxedId]
            ID=0h
            Mux=TheMux 0,1 0h
            Var=Signal unsigned 1,1

            [MuxedId]
            Mux=FirstMux 0,1 1h
            Var=Signal unsigned 1,1

            [MuxedId]
            Mux=SecondMux 0,1 1h
            Var=Signal unsigned 1,1
            ''',
        ).encode('utf-8'),
    )

    matrix = canmatrix.formats.sym.load(f)
    error, = matrix.load_errors
    line_number = 16

    assert len(matrix.load_errors) == 1

    assert isinstance(error, canmatrix.formats.sym.DuplicateMuxIdError)

    assert error.line_number == line_number

    error_string = str(error)
    assert error_string.startswith(
        'line {line_number}: '.format(line_number=line_number),
    )

    assert 'FirstMux' in error_string
    assert 'SecondMux' in error_string


def test_parse_longname_with_colon():
    f = io.BytesIO(
        textwrap.dedent(
            '''\
            FormatVersion=5.0 // Do not edit this line!
            Title="a file"

            {SEND}

            [pass]
            DLC=8
            Var=Password unsigned 16,16 /ln:"Access Level : Password"
            ''',
        ).encode('utf-8'),
    )

    matrix = canmatrix.formats.sym.load(f)
    frame = matrix.frames[0]
    signal = frame.signals[0]
    assert signal.attributes['LongName'] == 'Access Level : Password'


@pytest.mark.parametrize(
    'is_float, value, expected',
    (
        (False, '37', '37'),
        (True, '37.1', '37.1'),
    ),
)
def test_export_default_decimal_places(is_float, value, expected):
    matrix = CanMatrix()

    frame = Frame()
    matrix.add_frame(frame)

    signal = Signal(
        size=32,
        is_float=is_float,
        is_signed=False,
        initial_value=value,
    )
    frame.add_signal(signal)

    s = canmatrix.formats.sym.create_signal(db=matrix, signal=signal)

    start = '/d:'

    d, = (
        segment
        for segment in s.split()
        if segment.startswith(start)
    )
    d = d[len(start):]

    assert d == expected


@pytest.mark.parametrize(
    'variable_type, bit_length',
    (
        ('float', 32),
        ('double', 64),
    )
)
def tests_parse_float(variable_type, bit_length):
    f = io.BytesIO(
        textwrap.dedent(
            '''\
            FormatVersion=5.0 // Do not edit this line!
            Title="Untitled"

            {{SENDRECEIVE}}

            [Symbol1]
            ID=000h
            DLC=8
            Var=a_signal {variable_type} 0,{bit_length}
            '''.format(
                variable_type=variable_type,
                bit_length=bit_length,
            ),
        ).encode('utf-8'),
    )

    matrix = canmatrix.formats.sym.load(f)
    assert matrix.load_errors == []
    frame = matrix.frames[0]
    signal = frame.signals[0]
    assert signal.is_float


@pytest.mark.parametrize("sign", ["-", "+"])
@pytest.mark.parametrize("size,value_type,sym_type,packing", [
    (32, 1, "float", "<f"),
    (64, 2, "double", "<d"),
])
def test_dbc_float_to_sym(sign, size, value_type, sym_type, packing):
    dbc = (
        'BO_ 256 Battery: 8 ECU\n'
        ' SG_ Voltage : 0|{}@1{} (1,0) [0|1000] "V" Logger\n'
        'SIG_VALTYPE_ 256 Voltage : {};\n'
    ).format(size, sign, value_type)
    matrix = canmatrix.formats.loads_flat(dbc, import_type="dbc")
    exported = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, exported)
    assert "Var=Voltage {} 0,{}".format(sym_type, size) in exported.getvalue().decode("ascii")

    exported.seek(0)
    restored = canmatrix.formats.sym.load(exported)
    payload = struct.pack(packing, 402.5).ljust(8, b"\x00")
    assert restored.frames[0].decode(payload)["Voltage"].phys_value == 402.5


def test_unterminated_enum():
    f = io.BytesIO(
        textwrap.dedent(
            '''\
            FormatVersion=5.0 // Do not edit this line!
            Title="Untitled
            
            {ENUMS}
            enum Categories(0="Animal", 1="Vegetable", 3="Mineral"
            
            {SENDRECEIVE}
            
            [Symbol1]
            ID=000h
            DLC=8
            Var=Signal unsigned 0,16
            
            '''
        ).encode('utf-8'),
    )
    # Missing ')' at the end of enum used to cause infinite loop

    matrix = canmatrix.formats.sym.load(f)

    assert len(matrix.load_errors) == 1
    if sys.version_info > (3, 0):
        assert isinstance(matrix.load_errors[0], EOFError)
    else:
        assert isinstance(matrix.load_errors[0], StopIteration)


def test_read_version_6():
    """Version 6 defines signals in an own section and gives only the start bit in the frames."""
    f = io.BytesIO(textwrap.dedent(u"""\
        FormatVersion=6.0 // Do not edit this line!
        Title="Example"

        {ENUMS}
        Enum=Gear(0="neutral", 1="first", // more in the next line
          2="second") // all gears
        Enum=Empty()

        {SENDRECEIVE}

        ["Engine"]
        ID=1ABCDEFh // engine data
        Type=FDExtended
        Len=12
        CycleTime=100 -p
        Sig="Speed" 0
        Sig="Gear" 16
        Sig="Torque" 32
        Sig="Temp" 64

        ["Page"]
        ID=123h
        Len=4
        Mux="First" 0,8 1
        Sig="Speed" 8

        ["Page"]
        Len=4
        Mux="Second" 0,8 2
        Sig="Gear" 8

        {SIGNALS}
        Sig="Speed" unsigned 16 /u:"km/h" /f:0.1 /max:250 // vehicle speed
        Sig="Gear" unsigned 4 /e:Gear
        Sig="Torque" signed 12 -m /u:Nm /o:5
        Sig="Temp" float /min:-40 /max:150
        """).encode("iso-8859-1"))

    matrix = canmatrix.formats.sym.load(f)

    assert matrix.load_errors == []
    engine, page = matrix.frames
    assert (engine.arbitration_id.id, engine.arbitration_id.extended) == (0x1ABCDEF, True)
    assert (engine.size, engine.is_fd, engine.cycle_time, engine.comment) == (12, True, 100, "engine data")
    assert [(s.name, s.start_bit, s.size, s.is_little_endian, s.is_signed, s.is_float) for s in engine.signals] == [
        ("Speed", 0, 16, True, False, False),
        ("Gear", 16, 4, True, False, False),
        ("Torque", 32, 12, False, True, False),
        ("Temp", 64, 32, True, False, True),
    ]
    speed, gear, torque, temp = engine.signals
    assert (speed.unit, speed.factor, speed.max, speed.comment) == ("km/h", decimal.Decimal("0.1"), 250, "vehicle speed")
    assert gear.values == {0: "neutral", 1: "first", 2: "second"}
    assert (torque.unit, torque.offset) == ("Nm", 5)
    assert (temp.min, temp.max) == (-40, 150)
    assert (page.size, page.is_fd) == (4, False)
    assert [(s.name, s.start_bit, s.size, s.multiplex) for s in page.signals] == [
        ("Page_MUX", 0, 8, "Multiplexor"), ("Speed", 8, 16, 1), ("Gear", 8, 4, 2)]


def test_title_read_and_write():
    f = io.BytesIO(
        textwrap.dedent(
            '''\
            FormatVersion=5.0 // Do not edit this line!
            Title="An Example Title"

            '''
        ).encode('utf-8'),
    )

    matrix = canmatrix.formats.sym.load(f)
    assert matrix.attribute("Title") == "An Example Title"
    f_out = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f_out)
    assert f_out.getvalue().decode('utf-8').splitlines()[1] == 'Title="An Example Title"'

@pytest.mark.parametrize(
    'enum_str, enum_dict, enum_label',
    (
        ('enum Animal(0="Dog", 1="Cat", 2="Fox")', {"Animal": {0: "Dog", 1: "Cat", 2: "Fox"}}, "Simple enum"),
        ('''\
enum Animal(0="Dog", //A Comment
1="Cat",
2="Fox")''',
         {"Animal": {0: "Dog", 1: "Cat", 2: "Fox"}}, "Multiline enum"),
        ('enum Animal(0="Dog",1="Cat",2="Fox")', {"Animal": {0: "Dog", 1: "Cat", 2: "Fox"}}, "No Space  in Separator"),
    )
)
def test_enums_read(enum_str, enum_dict, enum_label):
        f = io.BytesIO('''\
FormatVersion=5.0 // Do not edit this line!
Title="An Example Title"

{{ENUMS}}
{}
'''.format(enum_str).encode('utf-8'),
    )

        matrix = canmatrix.formats.sym.load(f)
        assert matrix.load_errors == [], "Failed to load canmatrix, when testing enum case : '{}'".format(enum_label)
        assert matrix.value_tables == enum_dict, "Enum not parsed correctly : '{}'".format(enum_label)


def test_enums_export():
    f = io.BytesIO('''\
FormatVersion=5.0 // Do not edit this line!
Title="An Example Title"

{ENUMS}
enum Animal(0="Dog",1="Cat",2="Fox")

{SENDRECEIVE}

[Frame1]
ID=000h
DLC=8
Var=Signal1 unsigned 0,16
'''.encode('utf-8'),
    )

    matrix = canmatrix.formats.sym.load(f)
    assert matrix.load_errors == [], "Failed to load canmatrix"

    # Add an enum to Signal1
    matrix.frame_by_name("Frame1").signal_by_name("Signal1").enumeration = "Plants"
    matrix.frame_by_name("Frame1").signal_by_name("Signal1").values = {0: "Grass", 1: "Flower", 2: "Tree"}

    # Export and reimport
    f_out = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f_out)
    f_in = io.BytesIO(f_out.getvalue())
    new_matrix = canmatrix.formats.sym.load(f_in)

    # Check that Enums from Enums table exported and reimported correctly
    assert new_matrix.value_tables["Animal"] == {0: "Dog", 1: "Cat", 2: "Fox"}

    # Check that Enums from a Signal.Values property exported and reimported correctly
    assert new_matrix.value_tables["Plants"] == {0: "Grass", 1: "Flower", 2: "Tree"}


def test_export_keeps_different_value_tables_with_the_same_name():
    tables = {
        "Engine": {0: "Stopped", 1: "Running"},
        "Gear": {0: "Neutral", 1: "Drive", 2: "Reverse"},
        "Pump": {0: "Stopped", 1: "Running"},
    }
    matrix = CanMatrix()
    matrix.add_value_table("State", {0: "Off", 1: "On"})
    for number, (name, values) in enumerate(tables.items(), 1):
        frame = Frame(name, arbitration_id=number, size=8)
        frame.add_signal(Signal("State", size=2, is_signed=False, values=values))
        matrix.add_frame(frame)

    f_out = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f_out)
    new_matrix = canmatrix.formats.sym.load(io.BytesIO(f_out.getvalue()))

    assert new_matrix.load_errors == []
    assert {frame.name: frame.signals[0].values for frame in new_matrix.frames} == tables
    # equal tables share one enum
    assert new_matrix.value_tables == {
        "State": {0: "Off", 1: "On"},
        "State_2": tables["Engine"],
        "State_3": tables["Gear"],
    }


def test_export_changed_values_of_signals_with_an_enum_as_type():
    matrix = canmatrix.formats.sym.load(io.BytesIO(b'''\
FormatVersion=5.0 // Do not edit this line!
Title="An Example Title"

{ENUMS}
enum State(0="Off", 1="Idle")

{SENDRECEIVE}

[Engine]
ID=001h
DLC=8
Var=Engine State 0,2
Var=State State 2,2
Var=Pump State 4,2

[Gear]
ID=002h
DLC=8
Mux=Forward 0,2 1
Var=Mode State 2,2
'''))
    assert matrix.load_errors == []
    changed = {"State": {0: "On", 1: "Run"}, "Pump": {0: "Closed", 1: "Open"}}
    for name, values in changed.items():
        matrix.frames[0].signal_by_name(name).values = values
    matrix.frames[1].signal_by_name("Mode").values = {0: "Eco", 1: "Sport"}

    for _ in range(2):  # the second export doesn't need another enum
        f_out = io.BytesIO()
        canmatrix.formats.sym.dump(matrix, f_out)
        matrix = canmatrix.formats.sym.load(io.BytesIO(f_out.getvalue()))

        assert matrix.load_errors == []
        assert {signal.name: signal.values for signal in matrix.frames[0].signals} == {
            "Engine": {0: "Off", 1: "Idle"}, **changed}
        assert [signal.type_label for signal in matrix.frames[0].signals] == ["State", "State_2", "State_3"]
        assert matrix.frames[1].signal_by_name("Mode").values == {0: "Eco", 1: "Sport"}


def test_export_keeps_the_type_of_signals_with_values():
    text = b'''\
FormatVersion=5.0 // Do not edit this line!
Title="An Example Title"

{ENUMS}
enum Other(0="Off", 1="Idle")
enum State(0="Off", 1="Idle")

{SENDRECEIVE}

[Engine]
ID=001h
DLC=8
Var=signed State 0,8
Var=Pump State 8,2 /e:Other
Var=Level signed 16,8 /e:Other
'''
    for _ in range(3):
        matrix = canmatrix.formats.sym.load(io.BytesIO(text))
        assert matrix.load_errors == []
        assert [(signal.type_label, signal.is_signed) for signal in matrix.frames[0].signals] == [
            ("State", False), ("State", False), ("signed", True)]
        assert all(signal.values == {0: "Off", 1: "Idle"} for signal in matrix.frames[0].signals)
        assert matrix.frames[0].signal_by_name("Pump").enumeration == "Other"
        f_out = io.BytesIO()
        canmatrix.formats.sym.dump(matrix, f_out)
        text = f_out.getvalue()


def test_export_empty_enumeration_name():
    matrix = CanMatrix()
    frame = Frame("Engine", arbitration_id=1, size=8)
    frame.add_signal(Signal("Engine State", size=2, is_signed=False, enumeration="", values={0: "Off"}))
    matrix.add_frame(frame)

    f_out = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f_out)
    new_matrix = canmatrix.formats.sym.load(io.BytesIO(f_out.getvalue()))

    assert new_matrix.load_errors == []
    assert new_matrix.frames[0].signals[0].values == {0: "Off"}
    assert new_matrix.frames[0].signals[0].enumeration == ""



@pytest.mark.parametrize("name", ("Engine Speed", "Engine-Speed", "Speed.1", "1st"))
def test_export_names_in_quotes(name):
    sym = io.BytesIO(textwrap.dedent(u"""\
        FormatVersion=5.0 // Do not edit this line!
        Title="a file"

        {{SENDRECEIVE}}

        ["{0}"]
        ID=010h
        DLC=8
        Mux="{0} A" 0,8 1
        Var="{0} B" unsigned 8,8

        ["{0}"]
        DLC=8
        Mux="{0} C" 0,8 2
        Var="{0} D" unsigned 8,8
        """).format(name).encode('utf-8'))
    matrix = canmatrix.formats.sym.load(sym)
    assert matrix.load_errors == []
    matrix.frame_by_name(name).signal_by_name(name + " B").values = {0: "off", 1: "on"}

    f = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f)
    lines = f.getvalue().decode('utf-8').splitlines()
    assert lines.count('["{}"]'.format(name)) == 2
    f.seek(0)
    loaded = canmatrix.formats.sym.load(f)

    assert loaded.load_errors == []
    frame = loaded.frame_by_name(name)
    assert frame.mux_names == {1: name + " A", 2: name + " C"}
    assert {signal.name: signal.multiplex for signal in frame.signals} == {
        name + "_MUX": "Multiplexor",
        name + " B": 1,
        name + " D": 2,
    }
    assert frame.signal_by_name(name + " B").values == {0: "off", 1: "on"}


def test_types_read():
    f = io.BytesIO('''\
FormatVersion=5.0 // Do not edit this line!
Title="Types Test"

{ENUMS}
enum EnumAnimals(0="Cat", // An enum value for cats
  1="Dog", // An enum value for dogs
  2="Horse", 3="Monkey", 
  4="Lion")// An enum with a comment for the final value

{SENDRECEIVE}

[SymbolLengths]
ID=000h
DLC=8
Var="1Bit" unsigned 0,1
Var="3Bits" unsigned 1,3
Var="4Bits" unsigned 4,4
Var="21Bits" unsigned 8,21
Var="6Bits" unsigned 29,6
Var="29Bits" unsigned 35,29

[SymbolTypes]
ID=001h
DLC=8
Var=Bit bit 0,1
Var=Char char 1,8
Var=String string 16,16
Var=Signed signed 32,4
Var=Unsigned unsigned 36,4
Var=Enum EnumAnimals 40,4

Var=Raw raw 48,16

[SymbolDouble]
ID=002h
DLC=8
Var=Double double 0,64	// Must be 8 Bytes according to PCAN Symbol Editor V5

[SymbolFloat]
ID=003h
DLC=4
Var=Float float 0,32	// Must be 4 Bytes according to PCAN Symbol Editor V5
'''.encode('utf-8'),
                   )
    matrix = canmatrix.formats.sym.load(f)
    # Check no errors loading the matrix
    assert matrix.load_errors == []

    f_out = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f_out)
    f_out_bytes = f_out.getvalue()
    f_out_string = f_out_bytes.decode("utf-8")

    # Check that types are preserved when saving back to .SYM format
    assert "Var=Bit bit" in f_out_string
    assert "Var=Char char" in f_out_string
    assert "Var=String string" in f_out_string
    assert "Var=Signed signed" in f_out_string
    assert 'Var="21Bits" unsigned' in f_out_string
    assert 'Var=Float float' in f_out_string
    assert 'Var=Double double' in f_out_string

    # Read matrix back in to check all symbols/frames preserved
    f_in = io.BytesIO(f_out_bytes)
    new_matrix = canmatrix.formats.sym.load(f_in)

    # Check no errors loading the matrix
    assert new_matrix.load_errors == []

    # Check that both matrices have the same Frames
    frames = [f.name for f in matrix.frames]
    new_frames = [f.name for f in new_matrix.frames]
    assert sorted(frames) == sorted(new_frames)

    # Check that both matrices have the same signals, and that all the expected signals are present
    signals = chain(*[[s.name for s in frame.signals] for frame in matrix.frames])
    new_signals = chain(*[[s.name for s in frame.signals] for frame in new_matrix.frames])
    assert sorted(signals) == sorted(new_signals) == sorted([
                                                            "1Bit",
                                                            "3Bits",
                                                            "4Bits",
                                                            "21Bits",
                                                            "6Bits",
                                                            "29Bits",
                                                            "Bit",
                                                            "Char",
                                                            "String",
                                                            "Signed",
                                                            "Unsigned",
                                                            "Enum",
                                                            "Raw",
                                                            "Double",
                                                            "Float", ])

@pytest.mark.parametrize(
    'var_name,data,raw_value',
    (
        ('VarMux1',   bytearray([1,  12,  0,  0,  0,  0,  0,  0]), 12),
        ('VarMux2',   bytearray([2,  0,  0,  0,  23,  0,  0,  0]), 23),
        ('VarMux200', bytearray([200,  0,  0,  0,  0,  0,  34,  0]), 34),
    )
)
def test_mux_decode(var_name,data,raw_value):
    f = io.BytesIO('''\
    FormatVersion=5.0 // Do not edit this line!
    Title="Types Test"

FormatVersion=5.0 // Do not edit this line!
Title="Test Symbols File"

{SENDRECEIVE}

[MuxTestFrame]
ID=002h
DLC=8
Mux=Mux1 0,8 1 
Var=VarMux1 unsigned 8,8

[MuxTestFrame]
DLC=8
Mux=Mux2 0,8 2 
Var=VarMux2 unsigned 32,8

[MuxTestFrame]
DLC=8
Mux=Mux200 0,8 C8h
Var=VarMux200 unsigned 48,8
    '''.encode('utf-8'),
                   )

    matrix = canmatrix.formats.sym.load(f)
    # Check no errors loading the matrix
    assert matrix.load_errors == []

    frame = matrix.frame_by_name("MuxTestFrame")
    r = frame.decode(data)
    assert var_name in r.keys(), "Signal {}, not decoded. Only : {}".format(var_name, ','.join(r for r in r.keys()))
    assert r[var_name].raw_value == raw_value


def test_sym_val_table():
    sym = io.BytesIO(textwrap.dedent(u'''\
        FormatVersion=5.0 // Do not edit this line!
        Title="Test-CAN"

        {ENUMS}
        enum Status_val(0="R", 1="B", 2="E")

        {SENDRECEIVE}

        [Flow_extCAN]
        ID=700h
        DLC=6
        Var=status Status_val 36,2
        ''').encode('utf-8'))
    matrix = canmatrix.formats.sym.load(sym)
    assert matrix.frames[0].signals[0].values == {0: 'R', 1: 'B', 2: 'E'}


@pytest.mark.parametrize('separator', [' ', '  '])
def test_mux_motorola_flag(separator):
    sym = io.BytesIO(textwrap.dedent(u'''\
        FormatVersion=5.0 // Do not edit this line!
        Title="Test-CAN"

        {{SENDRECEIVE}}

        [MuxTestFrame]
        ID=002h
        DLC=8
        Mux=Mux258 0,16 0102h{}-m
        Var=Value unsigned 16,8
        ''').format(separator).encode('utf-8'))
    matrix = canmatrix.formats.sym.load(sym)
    assert matrix.load_errors == []

    frame = matrix.frame_by_name("MuxTestFrame")
    mux = frame.signal_by_name("MuxTestFrame_MUX")
    assert not mux.is_little_endian

    decoded = frame.decode(bytearray([0x01, 0x02, 42, 0, 0, 0, 0, 0]))
    assert decoded["MuxTestFrame_MUX"].raw_value == 0x0102
    assert decoded["Value"].raw_value == 42


@pytest.mark.parametrize("value_name", ("U=0V", "mode = 1", "=", "a==b"))
def test_equals_sign_in_value_name(value_name):
    matrix = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Frame1", arbitration_id=canmatrix.ArbitrationId(0x10), size=8)
    signal = canmatrix.Signal("Signal1", size=8)
    signal.add_values(0, value_name)
    signal.add_values(1, "on")
    frame.add_signal(signal)
    matrix.add_frame(frame)

    f = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f)
    f.seek(0)
    loaded = canmatrix.formats.sym.load(f)

    assert loaded.load_errors == []
    assert loaded.frame_by_name("Frame1").signal_by_name("Signal1").values == {0: value_name, 1: "on"}


@pytest.mark.parametrize(
    'mux_definition,signal_definition,data',
    (
        ('7|16@0+', '16|8@1+', bytearray([0x01, 0x02, 42, 0, 0, 0, 0, 0])),
        ('0|16@1+', '23|8@0+', bytearray([0x02, 0x01, 42, 0, 0, 0, 0, 0])),
    )
)
def test_export_mux_byte_order(mux_definition, signal_definition, data):
    # The Mux line takes the byte order of the multiplexer, not the one of
    # the multiplexed signals
    dbc = io.BytesIO(textwrap.dedent(u'''\
        BO_ 2 MuxTestFrame: 8 Vector__XXX
         SG_ Mux M : {} (1,0) [0|0] "" Vector__XXX
         SG_ Value m258 : {} (1,0) [0|0] "" Vector__XXX
        ''').format(mux_definition, signal_definition).encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc)
    frame = matrix.frame_by_name("MuxTestFrame")
    expected = frame.decode(data)

    f = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f)
    f.seek(0)
    exported = canmatrix.formats.sym.load(f).frame_by_name("MuxTestFrame")

    exported_mux = exported.signal_by_name("MuxTestFrame_MUX")
    assert exported_mux.is_little_endian == frame.signal_by_name("Mux").is_little_endian
    decoded = exported.decode(data)
    assert decoded["MuxTestFrame_MUX"].raw_value == expected["Mux"].raw_value
    assert decoded["Value"].raw_value == expected["Value"].raw_value == 42


@pytest.mark.parametrize("text", ("km//h", "see http://example.com", "//"))
def test_double_slash_in_quotes_is_no_comment(text):
    matrix = canmatrix.CanMatrix()
    matrix.add_signal_defines("LongName", "STR")
    frame = canmatrix.Frame("Frame1", arbitration_id=canmatrix.ArbitrationId(0x10), size=8)
    signal = canmatrix.Signal("Signal1", size=8, unit=text[:16], comment="the // comment")
    signal.add_values(0, text)
    signal.add_values(1, "on")
    signal.add_attribute("LongName", text)
    frame.add_signal(signal)
    matrix.add_frame(frame)

    f = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f)
    f.seek(0)
    loaded = canmatrix.formats.sym.load(f)

    assert loaded.load_errors == []
    loaded_signal = loaded.frame_by_name("Frame1").signal_by_name("Signal1")
    assert loaded_signal.values == {0: text, 1: "on"}
    assert loaded_signal.unit == text[:16]
    assert loaded_signal.attributes["LongName"] == text
    assert loaded_signal.comment == "the // comment"


@pytest.mark.parametrize("text", ('"', '17" rim', 'say "hi"', '18", wide // new', "'C", "5'", "a\\b", "a\\"))
def test_quotes_in_texts(text):
    matrix = canmatrix.CanMatrix()
    matrix.add_signal_defines("LongName", "STR")
    frame = canmatrix.Frame("Frame1", arbitration_id=canmatrix.ArbitrationId(0x10), size=8)
    signal = canmatrix.Signal("Signal1", size=8, unit=text, comment="the comment")
    signal.add_values(0, text)
    signal.add_values(1, "on")
    signal.add_attribute("LongName", text)
    frame.add_signal(signal)
    matrix.add_frame(frame)

    f = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f)
    f.seek(0)
    loaded = canmatrix.formats.sym.load(f)

    assert loaded.load_errors == []
    loaded_signal = loaded.frame_by_name("Frame1").signal_by_name("Signal1")
    assert loaded_signal.unit == text
    assert loaded_signal.values == {0: text, 1: "on"}
    assert loaded_signal.attributes["LongName"] == text
    assert loaded_signal.comment == "the comment"


def test_read_quotes_in_texts():
    sym = io.BytesIO(textwrap.dedent(u"""\
        FormatVersion=5.0 // Do not edit this line!
        Title="a file"

        {ENUMS}
        enum Rim(0="17\\" rim", // a \\"small\\" one
          1="18\\", // wide", 2="none")

        {SENDRECEIVE}

        [Frame1]
        ID=010h
        DLC=8
        Var=Signal1 unsigned 0,8 /u:"\\"" /e:Rim /ln:"the \\"rim\\"" // in "inches"
        Var=Signal2 unsigned 8,8 /u:" /ln:"Signal 2"
        Var=Signal3 unsigned  16,8  -m /u:'C
        """).encode('utf-8'))
    matrix = canmatrix.formats.sym.load(sym)

    assert matrix.load_errors == []
    signal1, signal2, signal3 = matrix.frame_by_name("Frame1").signals
    assert signal1.unit == '"'
    assert signal1.values == {0: '17" rim', 1: '18", // wide', 2: "none"}
    assert signal1.attributes["LongName"] == 'the "rim"'
    assert signal1.comment == 'in "inches"'
    assert signal2.unit == '"'
    assert signal2.attributes["LongName"] == "Signal 2"
    assert signal3.unit == "'C"
    assert not signal3.is_little_endian


def test_comments_in_enum():
    sym = io.BytesIO(textwrap.dedent(u'''\
        FormatVersion=5.0 // Do not edit this line!
        Title="a file"

        {ENUMS}
        enum Mode(0="off", // the "default" mode
          1="see http://example.com", // with a link
          2="on") // the end

        {SENDRECEIVE}

        [Frame1]
        ID=010h // a frame
        DLC=8
        Var=Signal1 unsigned 0,8 /e:Mode // it's a "signal"
        ''').encode('utf-8'))
    matrix = canmatrix.formats.sym.load(sym)

    assert matrix.load_errors == []
    signal = matrix.frame_by_name("Frame1").signal_by_name("Signal1")
    assert signal.values == {0: "off", 1: "see http://example.com", 2: "on"}
    assert signal.comment == 'it\'s a "signal"'


@pytest.mark.parametrize(
    'definition,data,exported',
    (
        ('string 0,64 -m /d:"ICUx-03i"', b"ICUx-03i", '/d:"ICUx-03i"'),
        ('string 0,64 /d:"ICUx-03i"', b"ICUx-03i", '/d:"ICUx-03i"'),
        ('string 0,64 -m /d:AB', b"AB\0\0\0\0\0\0", '/d:"AB"'),
        ('string 0,16 /d:rAB', b"rA\0\0\0\0\0\0", '/d:"rA"'),
        ('string 0,32 /d:1.20', b"1.20\0\0\0\0", '/d:"1.20"'),
        ('string 0,64 /d:"5\\" 6"', b'5" 6\0\0\0\0', '/d:"5\\" 6"'),
        # the start value of a char is a number
        ('char 0,8 /d:65', b"A\0\0\0\0\0\0\0", '/d:65'),
        # canmatrix used to write this for signals without a start value
        ('string 0,64 /d:0.0', b"\0\0\0\0\0\0\0\0", None),
        ('string 0,64', b"\0\0\0\0\0\0\0\0", None),
    )
)
def test_start_value_of_text_signals(definition, data, exported):
    sym = io.BytesIO(textwrap.dedent(u"""\
        FormatVersion=5.0 // Do not edit this line!
        Title="a file"

        {{SENDRECEIVE}}

        [Frame1]
        ID=010h
        DLC=8
        Var=Signal1 {}
        """).format(definition).encode('utf-8'))
    matrix = canmatrix.formats.sym.load(sym)

    for _ in range(2):
        assert matrix.load_errors == []
        frame = matrix.frame_by_name("Frame1")
        signal = frame.signal_by_name("Signal1")
        assert signal.is_ascii
        assert frame.encode({"Signal1": signal.initial_value}) == data

        f = io.BytesIO()
        canmatrix.formats.sym.dump(matrix, f)
        line = [line for line in f.getvalue().decode('utf-8').splitlines() if line.startswith("Var=Signal1")][0]
        assert line.partition("/d:")[2] == (exported or '/d:').partition("/d:")[2]
        f.seek(0)
        matrix = canmatrix.formats.sym.load(f)


def test_load_sample_file_without_errors():
    path = os.path.join(os.path.dirname(__file__), "files", "sym", "test.sym")
    with open(path, "rb") as f:
        matrix = canmatrix.formats.sym.load(f)
    assert matrix.load_errors == []
    assert matrix.frame_by_name("justString").decode(b"ICUx-03i")["rev"].raw_value \
        == matrix.frame_by_name("justString").signal_by_name("rev").initial_value


def test_export_can_fd():
    matrix = canmatrix.CanMatrix()
    for name, arbitration_id, extended, is_fd, size in (
            ("Standard", 0x123, False, False, 8),
            ("FdStandard", 0x124, False, True, 64),
            ("FdExtended", 0x1ABCDE, True, True, 12)):
        frame = canmatrix.Frame(
            name, arbitration_id=canmatrix.ArbitrationId(arbitration_id, extended=extended), size=size, is_fd=is_fd)
        signal = canmatrix.Signal(name + "Signal", start_bit=8 * size - 8, size=8)
        signal.add_values(0, "off")
        frame.add_signal(signal)
        matrix.add_frame(frame)

    f = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f)
    lines = f.getvalue().decode("iso-8859-1").splitlines()
    # version 6 is the first one with CAN FD, it has other keywords for enums and the length
    assert lines[0].startswith("FormatVersion=6.0 ")
    assert 'Enum=FdStandardSignal(0="off")' in lines
    assert [line for line in lines if line.startswith(("Type", "Len", "DLC"))] == [
        "Type=Standard", "Len=8", "Type=FDStandard", "Len=64", "Type=FDExtended", "Len=12"]

    f.seek(0)
    loaded = canmatrix.formats.sym.load(f)
    assert loaded.load_errors == []
    assert [(frame.name, frame.is_fd, frame.size, bool(frame.arbitration_id.extended)) for frame in loaded.frames] == [
        ("Standard", False, 8, False), ("FdStandard", True, 64, False), ("FdExtended", True, 12, True)]
    assert all(frame.signals[0].values == {0: "off"} for frame in loaded.frames)


def test_export_multiplexed_can_fd_frame():
    matrix = canmatrix.CanMatrix()
    frame = canmatrix.Frame("Frame", arbitration_id=canmatrix.ArbitrationId(0x123), size=12, is_fd=True)
    frame.add_signal(canmatrix.Signal("Mode", size=8, is_signed=False, multiplex="Multiplexor"))
    frame.add_signal(canmatrix.Signal("First", start_bit=8, size=8, multiplex=1))
    frame.add_signal(canmatrix.Signal("Second", start_bit=8, size=16, multiplex=2))
    matrix.add_frame(frame)

    f = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f)
    f.seek(0)
    loaded = canmatrix.formats.sym.load(f)
    assert loaded.load_errors == []
    assert loaded.frames[0].is_fd
    assert loaded.frames[0].size == 12
    assert {signal.name: signal.multiplex for signal in loaded.frames[0].signals if not signal.is_multiplexer} == {
        "First": 1, "Second": 2}


def test_export_without_can_fd_is_version_5():
    matrix = canmatrix.CanMatrix()
    matrix.add_frame(canmatrix.Frame("Frame", arbitration_id=canmatrix.ArbitrationId(0x123), size=8))
    f = io.BytesIO()
    canmatrix.formats.sym.dump(matrix, f)
    lines = f.getvalue().decode("iso-8859-1").splitlines()
    assert lines[0].startswith("FormatVersion=5.0 ")
    assert "DLC=8" in lines
