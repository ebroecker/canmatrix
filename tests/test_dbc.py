# -*- coding: utf-8 -*-
import io
import json
import logging
import time
import textwrap
import string
import pytest
import decimal
import canmatrix.formats.dbc


from canmatrix._canmatrix import CanMatrix
from canmatrix.Signal import Signal
from canmatrix.Frame import Frame
from canmatrix.Ecu import Ecu
from canmatrix.Define import Define

def test_long_signal_name_imports():
    long_signal_name = u'FAILURE_ZELL_UNTERTEMPERATUR_ENTLADEN_ALARM_IDX_01'
    assert len(long_signal_name) > 32
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 1 testFrame1: 1 TEST_ECU
     SG_ someShortenedDummyName: 1|2@0+ (1,0) [0|0] ""  CCL_TEST

    BA_ "SystemSignalLongSymbol" SG_ 1 someShortenedDummyName "{}";  
    ''').format(long_signal_name).encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc)

    assert matrix.frames[0].signals[0].name == long_signal_name
    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")
    long_name_found = False
    name_found = False

    for line in outdbc.getvalue().decode('utf8').split('\n'):
        if line.strip().startswith("SG_"):
            assert len(line.split()[1]) <= 32
            name_found = True
        if line.strip().startswith("BA_ "):
            assert line.split()[5][1:-2] == long_signal_name
            long_name_found = True
    assert long_name_found is True
    assert name_found is True


def test_extra_whitespace_frame_define_roundtrips():
    # A BA_DEF_ written with extra whitespace between tokens (as real exporters
    # emit) must not be silently dropped on import; otherwise the per-frame BA_
    # attribute is kept and dump() later raises KeyError on the missing define.
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 2147483648 FDFrame: 8 TEST_ECU
     SG_ sig1 : 0|8@1+ (1,0) [0|255] "" TEST_ECU

    BA_DEF_ BO_  "VFrameFormat" INT  0 15;
    BA_DEF_DEF_  "VFrameFormat" 0;
    BA_ "VFrameFormat" BO_ 2147483648 15;
    ''').encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc)
    assert "VFrameFormat" in matrix.frame_defines
    assert matrix.frame_defines["VFrameFormat"].type == "INT"

    out = io.BytesIO()
    canmatrix.formats.dump(matrix, out, "dbc")  # previously raised KeyError
    reloaded = canmatrix.formats.dbc.load(io.BytesIO(out.getvalue()))
    assert "VFrameFormat" in reloaded.frame_defines


@pytest.mark.parametrize("definition, default, expected", [
    ("INT 0 15", "0", {"Classic": "", "ClassicExtended": "", "Fd": "fd", "FdExtended": "fd", "J1939": "j1939",
                       "Default": "", "DefaultExtended": ""}),
    ("HEX 0 15", "15", {"Classic": "", "ClassicExtended": "", "Fd": "fd", "FdExtended": "fd", "J1939": "j1939",
                        "Default": "fd", "DefaultExtended": "fd"}),
    # the default cannot make a J1939 frame of a frame with a standard identifier
    ("INT 0 15", "3", {"Classic": "", "ClassicExtended": "", "Fd": "fd", "FdExtended": "fd", "J1939": "j1939",
                       "Default": "", "DefaultExtended": "j1939"}),
    ('ENUM "StandardCAN","ExtendedCAN","reserved","J1939PG",' + '"reserved",' * 10 + '"StandardCAN_FD","ExtendedCAN_FD"',
     '"J1939PG"', {"Classic": "", "ClassicExtended": "", "Fd": "fd", "FdExtended": "fd", "J1939": "j1939",
                   "Default": "", "DefaultExtended": "j1939"}),
])
def test_frame_format_number_and_default(definition, default, expected, caplog):
    frames = [("Classic", 1, 0), ("ClassicExtended", 0x80000001, 1), ("J1939", 0x98FEF100, 3), ("Fd", 2, 14),
              ("FdExtended", 0x80000002, 15), ("Default", 3, None), ("DefaultExtended", 0x98FEF200, None)]
    lines = ["BO_ {} {}: 8 Vector__XXX\n".format(arbitration_id, name) for name, arbitration_id, _ in frames]
    lines.append('BA_DEF_ BO_ "VFrameFormat" {};'.format(definition))
    lines.append('BA_DEF_DEF_ "VFrameFormat" {};'.format(default))
    lines += ['BA_ "VFrameFormat" BO_ {} {};'.format(arbitration_id, frame_format)
              for _, arbitration_id, frame_format in frames if frame_format is not None]

    def frame_formats(matrix):
        return {frame.name: "fd" * frame.is_fd + "j1939" * frame.is_j1939 for frame in matrix.frames}

    matrix = canmatrix.formats.loads_flat("\n".join(lines), "dbc")
    assert frame_formats(matrix) == expected
    # one warning for the file, and none for an enumeration
    warnings = [record.getMessage() for record in caplog.records if "VFrameFormat" in record.getMessage()]
    assert len(warnings) == (0 if definition.startswith("ENUM") else 1)
    assert all("defined as " + definition[:3] in warning and "3=J1939PG" in warning for warning in warnings)

    out = io.BytesIO()
    canmatrix.formats.dump(matrix, out, "dbc")
    assert frame_formats(canmatrix.formats.loads_flat(out.getvalue(), "dbc")) == expected
    # the file has numbers for all types of the attribute
    exported = [line.split()[-1] for line in out.getvalue().decode().splitlines() if line.startswith('BA_ "VFrameFormat"')]
    assert len(exported) == len(frames)
    assert all(value.rstrip(";").isdigit() for value in exported)


def test_unused_frame_format_number_has_no_warning(caplog):
    canmatrix.formats.loads_flat('BO_ 1 Classic: 8 Vector__XXX\n\nBA_DEF_ BO_ "VFrameFormat" INT 0 15;\n', "dbc")
    assert "VFrameFormat" not in caplog.text


def test_new_symbols_section_roundtrips():
    # The NS_ ("new symbols") section lists the DBC keywords a file uses. It was
    # never parsed, and dump() always wrote an empty NS_ :, so a dbc->dbc
    # conversion silently dropped the whole section.
    dbc = io.BytesIO(textwrap.dedent(u'''\
    VERSION "test"


    NS_ :
        NS_DESC_
        CM_
        BA_DEF_
        BA_

    BS_:

    BU_: TEST_ECU

    BO_ 100 TestFrame: 8 TEST_ECU
     SG_ sig1 : 0|8@1+ (1,0) [0|255] "" TEST_ECU
    ''').encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc)
    assert matrix.new_symbols == ["NS_DESC_", "CM_", "BA_DEF_", "BA_"]

    out = io.BytesIO()
    canmatrix.formats.dump(matrix, out, "dbc")
    reloaded = canmatrix.formats.dbc.load(io.BytesIO(out.getvalue()))
    assert reloaded.new_symbols == ["NS_DESC_", "CM_", "BA_DEF_", "BA_"]


def test_create_define():
    defaults = {}
    test_string = canmatrix.formats.dbc.create_define("my_data_type", Define('ENUM "A","B"'), "BA_", defaults)
    assert test_string == 'BA_DEF_ BA_ "my_data_type" ENUM "A","B";\n'


def test_create_attribute_string():
    test_string = canmatrix.formats.dbc.create_attribute_string("my_attribute", "BO_", "name", "value", True)
    assert test_string == 'BA_ "my_attribute" BO_ name "value";\n'
    test_string = canmatrix.formats.dbc.create_attribute_string("my_attribute", "BO_", "name", 1.23, False)
    assert test_string == 'BA_ "my_attribute" BO_ name 1.23;\n'


def test_create_comment_string():
    test_string = canmatrix.formats.dbc.create_comment_string("BO_", "ident", "some comment", "utf8", "utf8", "")
    assert test_string == b'CM_ BO_ ident "some comment";\n'


def test_parse_comment_from_dbc():
    dbc = io.BytesIO(textwrap.dedent(u'''\
        BO_ 1 someFrame: 1 someEcu
         SG_ someSignal: 1|2@0+ (1,0) [0|0] ""  CCL_TEST

        CM_ SG_ 1 someSignal "resistance setting (0-100%)" ; 
        ''').encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc)
    assert matrix.frames[0].signals[0].comment == "resistance setting (0-100%)"


def test_parse_multi_line_comment():
    dbc = io.BytesIO(textwrap.dedent(u'''\
        BO_ 1 someFrame: 1 someEcu
         SG_ someSignal: 1|2@0+ (1,0) [0|0] ""  CCL_TEST

        CM_ SG_ 1 someSignal "Debug request message from the ECU to the BMS.
** ignore for now, more definition to be provided in Rev 14 regarding which messages to change if we have this debug flag implemented. " ;
        ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc)
    assert matrix.frames[0].signals[0].comment == 'Debug request message from the ECU to the BMS.\n** ignore for now, more definition to be provided in Rev 14 regarding which messages to change if we have this debug flag implemented. '


@pytest.mark.parametrize("line_end", [b"\n", b"\r\n"])
@pytest.mark.parametrize("comment", [
    'Calibration  \n\t0 = -40 degrees',
    'state of the switch\n\n  0: off\n  1: on\n',
    '0 = "Off"; default\n1 = "On"',
    '0 = "Off";\nsee C:\\signals\\',
    'state of the switch:\n0 = "Off";\n1 = "On";',
    'see C:\\signals\\',
    'see\nC:\\signals\\',
])
def test_multi_line_comment_is_unchanged_after_export_and_import(comment, line_end):
    db = canmatrix.CanMatrix()
    db.add_ecu(canmatrix.Ecu("someEcu", comment=comment))
    frame = canmatrix.Frame("someFrame", arbitration_id=1, size=1, transmitters=["someEcu"], comment=comment)
    frame.add_signal(canmatrix.Signal("someSignal", size=2, comment=comment))
    frame.add_signal(canmatrix.Signal("otherSignal", start_bit=2, size=2, comment="other comment"))
    db.add_frame(frame)
    exported = io.BytesIO()
    canmatrix.formats.dump(db, exported, "dbc")

    matrix = canmatrix.formats.dbc.load(io.BytesIO(exported.getvalue().replace(b"\n", line_end)))

    assert matrix.ecu_by_name("someEcu").comment == comment
    assert matrix.frames[0].comment == comment
    assert matrix.frames[0].signal_by_name("someSignal").comment == comment
    assert matrix.frames[0].signal_by_name("otherSignal").comment == "other comment"


@pytest.mark.parametrize("comment_end", [b'\\";', b'\\"; // drive', b'\n\\";'])
@pytest.mark.parametrize("keyword", [b"BA_DEF_\tBO_ ", b"BA_DEF_ BO_ ", b"BA_DEF_BO_ "])
def test_comment_that_ends_with_backslash_keeps_next_statements(comment_end, keyword):
    dbc = io.BytesIO(
        b'BO_ 1 first: 1 someEcu\n\nBO_ 2 second: 1 someEcu\n\n'
        b'CM_ BO_ 1 "C:\\signals' + comment_end + b'\n'
        + keyword + b'"Color" STRING ;\n'
        b'CM_ BO_ 2 "second comment";\n')

    matrix = canmatrix.formats.dbc.load(dbc)

    expected = "C:\\signals" + ("\n" if comment_end.startswith(b"\n") else "") + "\\"
    assert matrix.frame_by_name("first").comment == expected
    assert "Color" in matrix.frame_defines
    assert matrix.frame_by_name("second").comment == "second comment"


@pytest.mark.parametrize("space", [b"\xa0", b"\x85", b"\t", b" \xa0\t"])
@pytest.mark.parametrize("comment", [b'start\nend', b'0 = \\"Off\\";\nend', b'see\nC:\\signals\\'])
def test_whitespace_after_comment_keeps_next_statements(comment, space):
    dbc = io.BytesIO(
        b'BO_ 1 first: 1 someEcu\n\nBO_ 2 second: 1 someEcu\n\n'
        b'CM_ BO_ 1 "' + comment + b'";' + space + b'\n'
        b'BA_DEF_ BO_ "Color" STRING ;\n'
        b'CM_ BO_ 2 "second comment";\n')

    matrix = canmatrix.formats.dbc.load(dbc)

    assert matrix.frame_by_name("first").comment == comment.decode("ascii").replace('\\"', '"')
    assert "Color" in matrix.frame_defines
    assert matrix.frame_by_name("second").comment == "second comment"


def test_comment_is_cut_if_its_end_is_not_found():
    dbc = io.BytesIO(
        b'BO_ 1 first: 1 someEcu\n\n'
        b'CM_ BO_ 1 "0 = \\"Off\\";\n' + b'some text\n' * 500 +
        b'BA_DEF_ BO_ "Color" STRING ;\n')

    matrix = canmatrix.formats.dbc.load(dbc)

    assert "some text" not in matrix.frame_by_name("first").comment
    assert "Color" in matrix.frame_defines


def test_long_frame_name_imports():
    long_frame_name = u'A_VERY_LONG_FRAME_NAME_WHICH_SHOULD_BE_SPLIT_SOMEHOW'
    assert len(long_frame_name) > 32
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 1 shortendeFrameName: 1 someEcu
     SG_ someSignal: 1|2@0+ (1,0) [0|0] ""  CCL_TEST

    BA_ "SystemMessageLongSymbol" BO_ 1 "{}";  
    ''').format(long_frame_name).encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc)
    long_name_found = False
    name_found = False

    assert matrix.frames[0].name == long_frame_name
    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")
    for line in outdbc.getvalue().decode('utf8').split('\n'):
        if line.strip().startswith("BO_"):
            assert len(line.split()[2][:-1]) <= 32
            name_found = True
        if line.strip().startswith("BA_ "):
            assert line.split()[4][1:-2] == long_frame_name
            long_name_found = True
    assert long_name_found is True
    assert name_found is True


def test_long_ecu_name_imports():
    long_ecu_name = u'A_VERY_LONG_ECU_NAME_WHICH_SHOULD_BE_SPLIT_SOMEHOW'
    assert len(long_ecu_name) > 32
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BU_: SoMEShortenedEcuName
    BO_ 1 testFrame1: 1 SoMEShortenedEcuName
     SG_ someSignal: 1|2@0+ (1,0) [0|0] ""  CCL_TEST

    BA_ "SystemNodeLongSymbol" BU_ SoMEShortenedEcuName "{}";  
    ''').format(long_ecu_name).encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc)
    long_name_found = False
    name_found = False

    assert matrix.ecus[0].name == long_ecu_name
    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")
    for line in outdbc.getvalue().decode('utf8').split('\n'):
        if line.strip().startswith("BU_"):
            assert len(line.split()[1]) <= 32
            name_found = True
        if line.strip().startswith("BA_ "):
            assert line.split()[4][1:-2] == long_ecu_name
            long_name_found = True
    assert long_name_found is True
    assert name_found is True


def test_long_envvar_name_imports():
    long_envvar_name = u'A_VERY_LONG_ENVIROMENT_NAME_WHICH_SHOULD_BE_SPLIT_SOMEHOW'
    assert len(long_envvar_name) > 32
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 1 frameName: 1 someEcu
     SG_ someSignal: 1|2@0+ (1,0) [0|0] ""  CCL_TEST

    EV_ someShortendEnvVar: 0 [0|0] "" 0 2 DUMMY_NODE_VECTOR0 Vector__XXX;
    
    BA_ "SystemEnvVarLongSymbol" EV_ someShortendEnvVar "{}";  
    ''').format(long_envvar_name).encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc)

    assert list(matrix.env_vars)[0] == long_envvar_name
    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")
    long_name_found = False
    name_found = False

    for line in outdbc.getvalue().decode('utf8').split('\n'):
        if line.strip().startswith("EV_"):
            assert len(line.split()[1]) <= 32
            name_found = True
        if line.strip().startswith("BA_ "):
            assert line.split()[3] == long_envvar_name[:32]
            assert line.split()[4][1:-2] == long_envvar_name
            long_name_found = True
    assert long_name_found is True
    assert name_found is True


def test_quotes_in_unit_and_attributes():
    matrix = canmatrix.CanMatrix()
    matrix.add_ecu(canmatrix.Ecu("someEcu"))
    frame = canmatrix.Frame("someFrame", arbitration_id=1, size=8, transmitters=["someEcu"])
    frame.add_signal(canmatrix.Signal("Diameter", size=8, is_signed=False, unit='"', receivers=["someEcu"]))
    matrix.add_frame(frame)
    matrix.add_global_defines("Note", "STRING")
    matrix.add_ecu_defines("Part", "STRING")
    matrix.add_frame_defines("Text", "STRING")
    matrix.add_signal_defines("Info", "STRING")
    matrix.add_define_default("Info", 'no "info"')
    matrix.add_attribute("Note", 'the "new" matrix')
    matrix.ecus[0].add_attribute("Part", '3" display')
    frame.add_attribute("Text", 'called "some"')
    frame.signals[0].add_attribute("Info", 'size in "')

    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")

    text = outdbc.getvalue().decode("utf8")
    assert r'[0|255] "\"" someEcu' in text
    assert r'BA_DEF_DEF_ "Info" "no \"info\"";' in text
    assert r'BA_ "Part" BU_ someEcu "3\" display";' in text
    outdbc.seek(0)
    loaded = canmatrix.formats.dbc.load(outdbc)
    signal = loaded.frames[0].signals[0]
    assert signal.unit == '"'
    assert loaded.signal_defines["Info"].defaultValue == 'no "info"'
    assert loaded.attributes["Note"] == 'the "new" matrix'
    assert loaded.ecus[0].attributes["Part"] == '3" display'
    assert loaded.frames[0].attributes["Text"] == 'called "some"'
    assert signal.attributes["Info"] == 'size in "'


def test_enum_with_comma():
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BA_DEF_ "example0" ENUM "Val1",",";
    BA_DEF_ BO_ "example1" ENUM "Val 1","vector_leerstring",""," ","'","(",")","[","]","/","-","|","{","}",";",":","<",">",".","?","!","@","#","$","%","^","&","=","`","~";
    BA_DEF_ SG_ "example2" ENUM "Val1",",";
    BA_DEF_ EV_ "example3" ENUM "Val1",",";
    BA_DEF_ BU_ "example4" ENUM "Val1",",";
    BA_DEF_DEF_ "example0" ",";
    BA_DEF_DEF_ "example1" ",";
    BA_DEF_DEF_ "example2" ",";
    BA_DEF_DEF_ "example3" ",";
    BA_DEF_DEF_ "example4" ",";
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")

    assert matrix.frame_defines[u'example1'].values == ["Val 1", "", ""] + list(" '()[]/-|{};:<>.?!@#$%^&=`~")
    assert matrix.signal_defines[u'example2'].values == ['Val1', ',']
    assert matrix.ecu_defines[u'example4'].values == ['Val1', ',']


@pytest.mark.parametrize(
    'character',
    [
        ['{}'.format(c if c != '"' else '\\"')]
        for c in string.punctuation
    ],
)
def test_enum_with_special_character(character):
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BA_DEF_ BO_ "example1" ENUM "Val 1","{}";
    ''').format(character[0]).encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix.frame_defines[u'example1'].values == ["Val 1", character[0]]


def test_export_of_unknown_defines():
    db = CanMatrix()

    db.add_frame_defines("Receivable", 'BOOL False True')
    db.add_frame_defines("Sendable", 'BOOL False True')
    for (dataType, define) in db.frame_defines.items():
        orig_definition = define.definition
        canmatrix.formats.dbc.check_define(define)
        assert orig_definition != define.definition

    db.add_signal_defines("LongName", 'STR')
    for (dataType, define) in db.signal_defines.items():
        orig_definition = define.definition
        canmatrix.formats.dbc.check_define(define)
        assert orig_definition != define.definition
    frame = Frame("someFrame")
    signal = Signal("SomeSignal")
    signal.add_attribute("LongName", "EnableCalcIDCTrip Calc. IDC trip")
    frame.add_signal(signal)
    db.add_frame(frame)

    db.add_ecu_defines("someName", 'STRING')
    for (dataType, define) in db.ecu_defines.items():
        orig_definition = define.definition
        canmatrix.formats.dbc.check_define(define)
        assert orig_definition == define.definition

    db.add_global_defines("someGlobaName", 'BOOL')
    for (dataType, define) in db.global_defines.items():
        orig_definition = define.definition
        canmatrix.formats.dbc.check_define(define)
        assert orig_definition != define.definition

    outdbc = io.BytesIO()
    canmatrix.formats.dump(db, outdbc, "dbc")
    for line in outdbc.getvalue().decode('utf8').split('\n'):
        if line.startswith("BA_DEF_ "):
            assert line.endswith("STRING;")
        if line.startswith("BA_ "):
            assert line.endswith('";')


def test_braces_in_attributes():
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 20 frameName: 1 someEcu
    SG_ sometext: 1|2@0+ (1,0) [0|0] ""  someOtherEcu
    
    BA_ "Signal Age [ms]" SG_ 20 sometext 5000;
     ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")


def test_defines_with_spaces():
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BU_: someOtherEcu

    BO_ 123 someFrame: 1 someOtherEcu

    EV_ someEnvVar: 0 [0|0] "" 0 2 DUMMY_NODE_VECTOR0 Vector__XXX;

    BA_DEF_ BU_ "Node Address" INT 0 255;
    BA_DEF_ BO_ "Period [ms]" INT 0 5000;
    BA_DEF_ BU_ "Description X" STRING;
    BA_DEF_ EV_ "some attrib" STRING;
    BA_ "Node Address" BU_ someOtherEcu 42;
    BA_ "Description X" BU_ someOtherEcu "Some Some Text";
    BA_ "Period [ms]" BO_ 123 3000;
    BA_ "some attrib" EV_ someEnvVar "some space";
     ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix.ecu_defines["Node Address"].type == "INT"
    assert matrix.ecu_defines["Node Address"].min == 0
    assert matrix.ecu_defines["Node Address"].max == 255
    assert matrix.frame_defines["Period [ms]"].min == 0
    assert matrix.frame_defines["Period [ms]"].max == 5000
    assert matrix.frames[0].attributes["Period [ms]"] == '3000'
    assert matrix.env_vars["someEnvVar"]["attributes"]["some attrib"] == '"some space"'
    assert matrix.ecus[0].attributes["Description X"] == "Some Some Text"


def test_export_attributes_without_define():
    dbc = io.BytesIO(textwrap.dedent(u'''\
        BU_: someEcu

        BO_ 1 someFrame: 8 someEcu
         SG_ someSignal : 0|8@1+ (1,0) [0|255] "" someEcu

        BA_ "Project" 7;
        BA_ "Address" BU_ someEcu 1;
        BA_ "Length" BO_ 1 2;
        BA_ "Sensor" SG_ 1 someSignal 3;
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc)

    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")

    outdbc.seek(0)
    loaded = canmatrix.formats.dbc.load(outdbc)
    assert loaded.attributes == {"Project": "7"}
    assert loaded.ecus[0].attributes == {"Address": "1"}
    assert loaded.frames[0].attributes == {"Length": "2"}
    assert loaded.frames[0].signals[0].attributes == {"Sensor": "3"}
    assert loaded.frame_defines["Length"].type == "STRING"


def test_writing_complex_multiplex():
    db = CanMatrix()
    frame = Frame("someFrame", size=2, is_complex_multiplexed=True)
    frame.add_signal(Signal(
        "mux", start_bit=0, size=8, is_signed=False, multiplex="Multiplexor"))
    signal = Signal("mx", start_bit=8, size=8, is_signed=False, multiplex=1)
    signal.add_multiplexer_condition("mux", [[1, 5]])
    frame.add_signal(signal)
    db.add_frame(frame)
    outdbc = io.BytesIO()
    canmatrix.formats.dump(db, outdbc, "dbc")
    assert b"SG_MUL_VAL_ 0 mx mux 1-5;" in outdbc.getvalue()


def test_defines_with_special_cars():
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BU_: someOtherEcu

    BO_ 123 someFrame: 1 someOtherEcu
     SG_ someSignal: 1|2@0+ (1,0) [0|0] ""  CCL_TEST

    BA_DEF_ SG_ "Accuracy" STRING;
    BA_ "Accuracy" SG_ 123 someSignal "+/- 10.2 at 55.1%";
     ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix.frames[0].signals[0].attributes["Accuracy"] == "+/- 10.2 at 55.1%"

#@pytest.mark.skip(reason="J1939 functionality is only partially implemented and currently breaks test chain")
def test_j1939_frametype():
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BU_: someOtherEcu

    BO_ 2147483648 someFrame: 1 someOtherEcu
     SG_ someSignal: 1|2@0+ (1,0) [0|0] ""  CCL_TEST
    
    BA_DEF_ BO_ "VFrameFormat" ENUM "StandardCAN","ExtendedCAN","J1939PG";
    BA_ "VFrameFormat" BO_ 2147483648 2;
     ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix.frames[0].is_j1939 == True

    # negative test
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BU_: someOtherEcu

    BO_ 2147483648 someFrame: 1 someOtherEcu
     SG_ someSignal: 1|2@0+ (1,0) [0|0] ""  CCL_TEST

    BA_DEF_ BO_ "VFrameFormat" ENUM "StandardCAN","ExtendedCAN","J1939PG";
    BA_ "VFrameFormat" BO_ 2147483648 0;
     ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix.frames[0].is_j1939 == False

def test_multiplex_frame():
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BU_: someOtherEcu
    
    BO_ 123 someFrame: 8 someOtherEcu
     SG_ someSignal m2 : 8|8@1+ (1,0) [0|9] ""  CCL_TEST
     SG_ someOtherSignal m1 : 8|8@0+ (1,0) [0|9] ""  CCL_TEST
     SG_ someMultiplexor M : 0|8@1+ (1,0) [0|2] ""  CCL_TEST
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix.frames[0].is_multiplexed

    assert matrix.frames[0].signal_by_name("someSignal").muxer_for_signal == "someMultiplexor"


def test_attributes_with_spaces_before_semicolumn():
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 8 Frame_1: 8 Vector__XXX
    BO_ 9 Frame_2: 8 Vector__XXX
    BA_DEF_ BO_ "someAttribute" STRING ;
    BA_ "someAttribute" BO_ 8 "str" ;
    BA_DEF_DEF_ "someAttribute" "asd" ;
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix.frames[0].attributes["someAttribute"] == 'str'
    assert matrix.frames[1].attribute("someAttribute", matrix) == 'asd'


@pytest.mark.parametrize("name, value", [
    ("Manufacturer", "Example Company"),
    ("Version", "1.0; released"),
    ("Remark", 'the "new" bus'),
    ("Net.Name", "Body"),
    ("Net Name", "Body"),
])
def test_network_attribute_with_spaces(name, value):
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 8 Frame_1: 8 Vector__XXX
    BA_DEF_ "{0}" STRING ;
    BA_ "{0}" "{1}";
    ''').format(name, value).encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix.attributes[name] == value

    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, "dbc")
    matrix = canmatrix.formats.loads_flat(out_file.getvalue(), import_type="dbc")
    assert matrix.attributes[name] == value


def test_cycle_time_handling():
    dbc = io.BytesIO(textwrap.dedent(u'''\
        BO_ 17 Frame_1: 8 Vector__XXX
        SG_ sig2 : 8|8@1- (1,0) [0|0] "" Vector__XXX
        SG_ sig1 : 0|8@1- (1,0) [0|0] "" Vector__XXX
        
        
        BA_DEF_ BO_  "GenMsgCycleTime" INT 0 3600000;
        BA_DEF_ SG_  "GenSigCycleTime" INT 0 3600000;
        BA_DEF_DEF_  "GenMsgCycleTime" 0;
        BA_DEF_DEF_  "GenSigCycleTime" 0;
        BA_ "GenMsgCycleTime" BO_ 17 100;
        BA_ "GenSigCycleTime" SG_ 17 sig2 20;
        BA_ "GenSigCycleTime" SG_ 17 sig1 10;
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")

    assert matrix.frames[0].cycle_time == 100
    assert matrix.frames[0].signal_by_name("sig1").cycle_time == 10
    assert matrix.frames[0].signal_by_name("sig2").cycle_time == 20

#    assert "GenMsgCycleTime" not in matrix.frame_defines
#    assert "GenSigCycleTime" not in matrix.signal_defines

    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")

    assert 'BA_ "GenMsgCycleTime" BO_ 17 100;' in outdbc.getvalue().decode('utf8')
    assert 'BA_ "GenSigCycleTime" SG_ 17 sig2 20;' in outdbc.getvalue().decode('utf8')
    assert 'BA_ "GenSigCycleTime" SG_ 17 sig1 10;' in outdbc.getvalue().decode('utf8')

    outdbc = io.BytesIO()
    canmatrix.formats.dump({"aa":matrix}, outdbc, "kcd")


CYCLE_TIME_DEFAULTS = textwrap.dedent(u'''\
    BO_ 1 Default: 8 Vector__XXX
     SG_ sig1 : 0|8@1+ (1,0) [0|0] "" Vector__XXX
     SG_ sig2 : 8|8@1+ (1,0) [0|0] "" Vector__XXX

    BO_ 2 Own: 8 Vector__XXX
     SG_ sig1 : 0|8@1+ (1,0) [0|0] "" Vector__XXX

    BO_ 3 Zero: 8 Vector__XXX
     SG_ sig1 : 0|8@1+ (1,0) [0|0] "" Vector__XXX

    BA_DEF_ BO_ "GenMsgCycleTime" INT 0 65535;
    BA_DEF_ SG_ "GenSigCycleTime" INT 0 65535;
    BA_DEF_DEF_ "GenMsgCycleTime" 100;
    BA_DEF_DEF_ "GenSigCycleTime" 50;
    BA_ "GenMsgCycleTime" BO_ 2 20;
    BA_ "GenMsgCycleTime" BO_ 3 0;
    BA_ "GenSigCycleTime" SG_ 1 sig2 10;
    BA_ "GenSigCycleTime" SG_ 3 sig1 0;
''')


def _cycle_times(matrix):
    return {frame.name: [frame.cycle_time] + [signal.cycle_time for signal in frame.signals] for frame in matrix.frames}


def test_cycle_time_from_default():
    matrix = canmatrix.formats.loads_flat(CYCLE_TIME_DEFAULTS, "dbc")

    # the frame default applies (#1082), the signal default does not (#1087):
    # signals without an own GenSigCycleTime keep a cycle time of 0
    assert _cycle_times(matrix) == {"Default": [100, 0, 10], "Own": [20, 0], "Zero": [0, 0]}


@pytest.mark.parametrize("export_type", ["dbc", "dbf"])
def test_export_cycle_time_with_default(export_type):
    matrix = canmatrix.formats.loads_flat(CYCLE_TIME_DEFAULTS, "dbc")

    out = io.BytesIO()
    canmatrix.formats.dump(matrix, out, export_type)
    exported = canmatrix.formats.loads_flat(out.getvalue(), export_type)
    # the default is enough for the first frame
    assert "GenMsgCycleTime" not in exported.frame_by_name("Default").attributes
    assert _cycle_times(exported) == _cycle_times(matrix)

    matrix.frame_by_name("Default").cycle_time = 0
    matrix.frame_by_name("Own").cycle_time = 100
    matrix.frame_by_name("Own").signals[0].cycle_time = 0
    matrix.frame_by_name("Zero").cycle_time = 5
    out = io.BytesIO()
    canmatrix.formats.dump(matrix, out, export_type)
    exported = canmatrix.formats.loads_flat(out.getvalue(), export_type)
    assert _cycle_times(exported) == {"Default": [0, 0, 10], "Own": [100, 0], "Zero": [5, 0]}


def test_gensigcycletime_default_ignored():
    """Phase-1-Nachweis zu #1087: ein GenSigCycleTime-Default (BA_DEF_DEF_) darf
    Signalen ohne eigene BA_-Zeile keine Zykluszeit geben.

    Gemessen auf development mit #1082 (vor diesem Fix): das Signal bekam
    cycle_time 100 statt 0, und effective_cycle_time kippte per gcd von 30
    auf 10 (gcd(30, 100)), obwohl Frame und Datei unveraendert korrekt waren.
    """
    dbc = textwrap.dedent(u'''\
        BO_ 256 Status: 8 Vector__XXX
         SG_ Speed : 0|8@1+ (1,0) [0|255] "" Vector__XXX

        BO_ 257 Slow: 8 Vector__XXX
         SG_ Speed : 0|8@1+ (1,0) [0|255] "" Vector__XXX

        BO_ 258 Defaulted: 8 Vector__XXX
         SG_ Speed : 0|8@1+ (1,0) [0|255] "" Vector__XXX

        BA_DEF_ BO_ "GenMsgCycleTime" INT 0 65535;
        BA_DEF_ SG_ "GenSigCycleTime" INT 0 65535;
        BA_DEF_DEF_ "GenMsgCycleTime" 100;
        BA_DEF_DEF_ "GenSigCycleTime" 100;
        BA_ "GenMsgCycleTime" BO_ 256 10;
        BA_ "GenMsgCycleTime" BO_ 257 30;
    ''')
    matrix = canmatrix.formats.loads_flat(dbc, "dbc")

    status = matrix.frame_by_name("Status")
    assert status.cycle_time == 10
    assert status.signals[0].cycle_time == 0
    assert status.effective_cycle_time == 10

    # gcd(30, 100) waere 10: ohne Fix aenderte der Signal-Default die
    # effective_cycle_time eines korrekten Frames
    slow = matrix.frame_by_name("Slow")
    assert slow.cycle_time == 30
    assert slow.signals[0].cycle_time == 0
    assert slow.effective_cycle_time == 30

    # Kernfeature aus #1082 bleibt: Frame ohne eigene Zeile bekommt den Default
    defaulted = matrix.frame_by_name("Defaulted")
    assert defaulted.cycle_time == 100
    assert defaulted.signals[0].cycle_time == 0


@pytest.mark.parametrize("define, default", [
    ('ENUM "NoCycle","Fast"', '"NoCycle"'),
    ('STRING', '"unknown"'),
])
def test_cycle_time_ignores_a_default_without_a_number(define, default):
    """Guard aus #1087: ein nicht-numerischer Define-Default ergibt 0, kein Crash."""
    dbc = textwrap.dedent(u'''\
        BO_ 17 Frame_1: 8 Vector__XXX
         SG_ sig1 : 0|8@1- (1,0) [0|0] "" Vector__XXX

        BA_DEF_ BO_ "GenMsgCycleTime" {};
        BA_DEF_DEF_ "GenMsgCycleTime" {};
    ''').format(define, default)
    matrix = canmatrix.formats.loads_flat(dbc, "dbc")
    assert matrix.frames[0].cycle_time == 0


@pytest.mark.parametrize("default", ['', 'BA_DEF_DEF_ "GenMsgCycleTime" "";'])
def test_cycle_time_without_usable_default(default):
    matrix = canmatrix.formats.loads_flat(textwrap.dedent(u'''\
        BO_ 1 Frame_1: 8 Vector__XXX
         SG_ sig1 : 0|8@1+ (1,0) [0|0] "" Vector__XXX

        BA_DEF_ BO_ "GenMsgCycleTime" STRING ;
        {}
    ''').format(default), "dbc")

    assert matrix.frames[0].cycle_time == 0


def test_keep_cycle_time_defines():
    dbc = io.BytesIO(textwrap.dedent(u'''\
        BO_ 17 Frame_1: 8 Vector__XXX
        SG_ sig1 : 0|8@1- (1,0) [0|0] "" Vector__XXX
        
        BA_DEF_ BO_ "GenMsgCycleTime" INT 0 50000 ;
        BA_DEF_DEF_ "GenMsgCycleTime" 0 ;
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")

    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")
    assert 'BA_DEF_ BO_ "GenMsgCycleTime" INT 0 50000' in outdbc.getvalue().decode('utf8')
    assert 'BA_DEF_DEF_ "GenMsgCycleTime" 0' in outdbc.getvalue().decode('utf8')


def test_unique_signal_names():
    db = CanMatrix()
    frame = Frame("some Frame")
    frame.add_signal(Signal("signal_name", size=1, start_bit=1))
    frame.add_signal(Signal("signal_name", size=2, start_bit=9))
    db.add_frame(frame)
    outdbc = io.BytesIO()
    canmatrix.formats.dump(db, outdbc, "dbc")
    assert "signal_name0" in outdbc.getvalue().decode('utf8')
    assert "signal_name1" in outdbc.getvalue().decode('utf8')

    outdbc = io.BytesIO()
    canmatrix.formats.dump(db, outdbc, "dbc", dbcUniqueSignalNames=False)
    assert "signal_name0" not in outdbc.getvalue().decode('utf8')
    assert "signal_name1" not in outdbc.getvalue().decode('utf8')
    assert "signal_name" in outdbc.getvalue().decode('utf8')


def test_signal_inital_value():
    dbc = io.BytesIO(textwrap.dedent(u'''\
        BO_ 17 Frame_1: 8 Vector__XXX
        SG_ sig1 : 0|8@1- (1,0) [0|0] "" Vector__XXX


        BA_DEF_ SG_  "GenSigStartValue" FLOAT 0 100000000000;
        BA_ "GenSigStartValue" SG_ 17 sig1 2.7;
        
        SIG_VALTYPE_ 17 sig1 : 1;
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix.frames[0].signal_by_name("sig1").initial_value == decimal.Decimal("2.7")
#    assert "GenSigStartValue" not in matrix.signal_defines

    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")
    assert 'BA_ "GenSigStartValue" SG_ 17 sig1 2.7;' in outdbc.getvalue().decode('utf8')


def test_candbpp_startbit():
    dbc = io.BytesIO(textwrap.dedent(u'''\
        BO_ 1809 MSG: 8 DEV2
 SG_ SIG1 : 39|4@0+ (1,0) [0|1] ""  DEV1
 SG_ SIG2 : 52|1@0+ (1,0) [0|1] ""  DEV1
 SG_ SIG3 : 51|12@0+ (0.1,0) [0|360] "°"  DEV1
 SG_ SIG4 : 6|1@0+ (1,0) [0|1] ""  DEV1
 SG_ SIG5 : 5|1@0+ (1,0) [0|1] ""  DEV1
 SG_ SIG6 : 23|3@0+ (1,0) [0|1] ""  DEV1
 SG_ SIG7 : 7|1@0+ (1,0) [0|1] ""  DEV1
 SG_ SIG8 : 34|11@0+ (0.1,-102.4) [-32|32] "A"  DEV1
 SG_ SIG9 : 18|11@0+ (0.1,-102.4) [-62.5|62.5] "A"  DEV1
 SG_ SIG10 : 4|13@0+ (0.1,0) [350|450] "V"  DEV1
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    # Motorola forward LSB
    assert matrix.frames[0].signal_by_name("SIG1").get_startbit(True, True) == 36
    assert matrix.frames[0].signal_by_name("SIG2").get_startbit(True, True) == 52
    assert matrix.frames[0].signal_by_name("SIG3").get_startbit(True, True) == 56
    assert matrix.frames[0].signal_by_name("SIG4").get_startbit(True, True) == 6
    assert matrix.frames[0].signal_by_name("SIG5").get_startbit(True, True) == 5
    assert matrix.frames[0].signal_by_name("SIG6").get_startbit(True, True) == 21
    assert matrix.frames[0].signal_by_name("SIG7").get_startbit(True, True) == 7
    assert matrix.frames[0].signal_by_name("SIG8").get_startbit(True, True) == 40
    assert matrix.frames[0].signal_by_name("SIG9").get_startbit(True, True) == 24
    assert matrix.frames[0].signal_by_name("SIG10").get_startbit(True, True) == 8
    # Motorola forward MSB
    assert matrix.frames[0].signal_by_name("SIG1").get_startbit(True, False) == 39
    assert matrix.frames[0].signal_by_name("SIG2").get_startbit(True, False) == 52
    assert matrix.frames[0].signal_by_name("SIG3").get_startbit(True, False) == 51
    assert matrix.frames[0].signal_by_name("SIG4").get_startbit(True, False) == 6
    assert matrix.frames[0].signal_by_name("SIG5").get_startbit(True, False) == 5
    assert matrix.frames[0].signal_by_name("SIG6").get_startbit(True, False) == 23
    assert matrix.frames[0].signal_by_name("SIG7").get_startbit(True, False) == 7
    assert matrix.frames[0].signal_by_name("SIG8").get_startbit(True, False) == 34
    assert matrix.frames[0].signal_by_name("SIG9").get_startbit(True, False) == 18
    assert matrix.frames[0].signal_by_name("SIG10").get_startbit(True, False) == 4
    
    
def test_missing_space():
    dbc = io.BytesIO(textwrap.dedent(u'''\
        BO_ 17 Frame_1: 8 Vector__XXX
        SG_ sig1 : 0|8@1-(1,0)[0|0] "" Vector__XXX
        ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix.frames[0].signals[0].name == "sig1"


def test_escaped_quotes():
    dbc = io.BytesIO(textwrap.dedent(r'''
        BO_ 17 Frame_1: 8 Vector__XXX
        SG_ Signal : 0|8@1-(1,0)[0|0] "" Vector__XXX
        
        VAL_ 17 Signal 0 "zero" 1 "one " 2 "string with \"escaped\" double quotes";
        ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix.frames[0].signals[0].values[2] == r'string with "escaped" double quotes'


def test_escaped_quotes_in_value_table():
    dbc = io.BytesIO(textwrap.dedent(r'''
        VAL_TABLE_ Gear 0 "neutral" 1 "say \"one\"" 2 "two";
        ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix.value_tables["Gear"] == {0: "neutral", 1: 'say "one"', 2: "two"}


def test_value_table_with_quotes_round_trip():
    matrix = CanMatrix()
    matrix.add_value_table("Gear", {0: "neutral", 1: 'say "one"'})
    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")
    assert b'1 "say \\"one\\""' in outdbc.getvalue()

    reloaded = canmatrix.formats.dbc.load(io.BytesIO(outdbc.getvalue()), dbcImportEncoding="utf8")
    assert reloaded.value_tables["Gear"] == {0: "neutral", 1: 'say "one"'}


def test_float_cycle_time():
    dbc = io.BytesIO(textwrap.dedent(u'''\
        BO_ 17 Frame_1: 8 Vector__XXX
        SG_ sig2 : 8|8@1- (1,0) [0|0] "" Vector__XXX
        SG_ sig1 : 0|8@1- (1,0) [0|0] "" Vector__XXX


        BA_DEF_ BO_  "GenMsgCycleTime" INT 10 3600000;
        BA_ "GenMsgCycleTime" BO_ 17 100.0;
''').encode('utf-8'))


    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")

    assert matrix.frames[0].cycle_time == 100


def test_without_ecu():
    dbc = io.BytesIO(textwrap.dedent(u'''\
            BO_ 17 Frame_1: 8 Vector__XXX
            SG_ A_B_C_D_E: 39|16@0+ (0.01,0) [0|655.35] "km/h"
    ''').encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    matrix.frames[0].signals[0].name == "A_B_C_D_E"


def test_default_initial_value():
    dbc = io.BytesIO(textwrap.dedent(u'''\
            BO_ 560 ECU1_Message: 1 ECU1
              SG_ ECU2_Signal : 0|8@0+ (1,-5) [-2|250] "g" ECU2

            BA_DEF_ SG_ "GenSigStartValue" FLOAT 0.0 100.0;
            
            BA_DEF_DEF_ "GenSigStartValue" 10.0;
    ''').encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix.frames[0].signals[0].initial_value == 5

def test_keep_individual_inital_value():
    dbc = io.BytesIO(textwrap.dedent(u'''\
        BO_ 561 ECU1_Message2: 1 ECU1
            SG_ ECU2_Signal2 : 0|8@0+ (2,0) [-2|250] "g" ECU2

        BA_DEF_ SG_ "GenSigStartValue" FLOAT 0.0 100.0;
        
        BA_DEF_DEF_ "GenSigStartValue" 10.0;
        BA_ "GenSigStartValue" SG_ 561 ECU2_Signal2 42;
    ''').encode('utf-8'))
    matrix1 = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    assert matrix1.frames[0].signals[0].initial_value == decimal.Decimal('84')  # in matrix should be the physical value!
    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix1, outdbc, "dbc")
    # in dbc should be the raw value
    assert  'BA_ "GenSigStartValue" SG_ 561 ECU2_Signal2 42' in outdbc.getvalue().decode('utf8')


def test_individual_initial_value_merge():
    dbc1 = io.BytesIO(textwrap.dedent(u'''\
            BO_ 560 ECU1_Message: 1 ECU1
              SG_ ECU2_Signal : 0|8@0+ (1,-5) [-2|250] "g" ECU2

            BA_DEF_ SG_ "GenSigStartValue" FLOAT 0.0 100.0;
            
            BA_DEF_DEF_ "GenSigStartValue" 10.0;
    ''').encode('utf-8'))

    dbc2 = io.BytesIO(textwrap.dedent(u'''\
            BO_ 561 ECU1_Message2: 1 ECU1
              SG_ ECU2_Signal2 : 0|8@0+ (1,0) [-2|250] "g" ECU2

            BA_DEF_ SG_ "GenSigStartValue" FLOAT 0.0 100.0;
            
            BA_DEF_DEF_ "GenSigStartValue" 10.0;
            BA_ "GenSigStartValue" SG_ 561 ECU2_Signal2 42;
    ''').encode('utf-8'))

    matrix1 = canmatrix.formats.dbc.load(dbc1, dbcImportEncoding="utf8")
    matrix2 = canmatrix.formats.dbc.load(dbc2, dbcImportEncoding="utf8")
    matrix1.merge([matrix2])
    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix1, outdbc, "dbc")

    assert  'BA_ "GenSigStartValue" SG_ 561 ECU2_Signal2 42' in outdbc.getvalue().decode('utf8')

def test_no_initial_value():
    dbc = io.BytesIO(textwrap.dedent(u'''\
            BO_ 560 ECU1_Message: 1 ECU1
              SG_ ECU2_Signal : 0|8@0+ (1,-5) [-2|250] "g" ECU2

            BA_DEF_ SG_ "GenSigStartValue" FLOAT 0.0 100.0;
    ''').encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")
    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")
    assert 'BA_ "GenSigStartValue" SG_ 560 ECU2_Signal 5;' in outdbc.getvalue().decode('utf8')
#    assert matrix.frames[0].signals[0].initial_value == 10


def test_start_value_of_every_signal():
    db = CanMatrix()
    frame = Frame("Msg", arbitration_id=0x123, size=8)
    for number, initial_value in enumerate([0, -10, 5]):
        frame.add_signal(Signal("Sig{}".format(number), start_bit=8 * number, size=8, is_signed=False,
                                offset=-40, initial_value=initial_value))
    db.add_frame(frame)

    outdbc = io.BytesIO()
    canmatrix.formats.dump(db, outdbc, "dbc")

    lines = [line for line in outdbc.getvalue().decode("utf8").splitlines() if line.startswith("BA_ ")]
    assert lines == ['BA_ "GenSigStartValue" SG_ 291 Sig{} {};'.format(*item) for item in enumerate([40, 30, 45])]
    signals = canmatrix.formats.loads_flat(outdbc.getvalue(), "dbc").frames[0].signals
    assert [signal.initial_value for signal in signals] == [0, -10, 5]


@pytest.mark.parametrize("default", ["", 'BA_DEF_DEF_ "GenSigStartValue" 10;'])
def test_changed_start_value(default):
    dbc = textwrap.dedent(u'''\
        BO_ 1 Msg: 8 Vector__XXX
         SG_ Own : 0|8@1+ (0.5,-20) [-20|100] "" Vector__XXX
         SG_ Default : 8|8@1+ (0.5,-20) [-20|100] "" Vector__XXX

        BA_DEF_ SG_ "GenSigStartValue" FLOAT 0 255;
        {}
        BA_ "GenSigStartValue" SG_ 1 Own 50;
    ''').format(default)

    def export(matrix):
        out = io.BytesIO()
        canmatrix.formats.dump(matrix, out, "dbc")
        return out.getvalue()

    matrix = canmatrix.formats.loads_flat(dbc, "dbc")
    own, other = matrix.frames[0].signals
    assert (own.initial_value, other.initial_value) == (5, -15 if default else 0)
    # the default of the attribute is enough for a signal that nobody changed
    assert (b"SG_ 1 Default" in export(matrix)) == (not default)

    # -20 has the raw value 0
    for start_values in ((30, 40), (-20, -20), (-15, 5)):
        own.initial_value, other.initial_value = start_values
        signals = canmatrix.formats.loads_flat(export(matrix), "dbc").frames[0].signals
        assert tuple(signal.initial_value for signal in signals) == start_values


def test_start_value_with_raw_value_zero():
    db = CanMatrix()
    frame = Frame("Msg", arbitration_id=0x123, size=8)
    frame.add_signal(Signal("Temp", size=8, is_signed=False, offset=-40, initial_value=-40))
    db.add_frame(frame)

    out = io.BytesIO()
    canmatrix.formats.dump(db, out, "dbc")

    assert b'BA_ "GenSigStartValue" SG_ 291 Temp 0;' in out.getvalue()
    assert canmatrix.formats.loads_flat(out.getvalue(), "dbc").frames[0].signals[0].initial_value == -40


@pytest.mark.parametrize("default", [None, "", "5", "unknown"])
@pytest.mark.parametrize("value", ["", "n/a", "0x10", "7"])
def test_keep_start_value_attribute(default, value):
    db = CanMatrix()
    frame = Frame("Msg", arbitration_id=0x123, size=8)
    signal = Signal("Sig", size=8, is_signed=False)
    signal.add_attribute("GenSigStartValue", value)
    frame.add_signal(signal)
    db.add_frame(frame)
    db.add_signal_defines("GenSigStartValue", "STRING")
    if default is not None:
        db.add_define_default("GenSigStartValue", default)

    out = io.BytesIO()
    canmatrix.formats.dump(db, out, "dbc")
    assert 'BA_ "GenSigStartValue" SG_ 291 Sig "{}";'.format(value) in out.getvalue().decode("utf8")

    signal.initial_value = 20
    out = io.BytesIO()
    canmatrix.formats.dump(db, out, "dbc")
    assert 'BA_ "GenSigStartValue" SG_ 291 Sig "20";' in out.getvalue().decode("utf8")
    assert canmatrix.formats.loads_flat(out.getvalue(), "dbc").frames[0].signals[0].initial_value == 20


def test_start_value_that_is_no_number_from_dbf():
    dbf = textwrap.dedent(u'''\
        [START_MSG] Msg,291,8,1,1,S,testBU
        [START_SIGNALS] Sig,8,1,0,U,255,0,1,0,1,,,
        [END_MSG]
        [START_PARAM]
        [START_PARAM_SIG]
        "GenSigStartValue",STRING,
        [END_PARAM_SIG]
        [END_PARAM]
        [START_PARAM_VAL]
        [START_PARAM_SIG_VAL]
        291,S,Sig,"GenSigStartValue",n/a
        [END_PARAM_SIG_VAL]
        [END_PARAM_VAL]
    ''')
    matrix = canmatrix.formats.loads_flat(dbf.encode("utf-8"), "dbf")

    out = io.BytesIO()
    canmatrix.formats.dump(matrix, out, "dbc")

    assert b'BA_ "GenSigStartValue" SG_ 291 Sig "n/a";' in out.getvalue()
    assert canmatrix.formats.loads_flat(out.getvalue(), "dbc").frames[0].signals[0].initial_value == 0


def test_int_attribute_zero():
    db = CanMatrix()
    frame = Frame("some Frame")
    frame.add_signal(Signal("signal_name", size=1, start_bit=1))
    db.add_frame(frame)
    db.add_ecu_defines("ecu_define", "INT 0 10")
    db.add_ecu_defines("ecu_define2", "INT 0 10")
    db.add_ecu_defines("ecu_define3", "INT 0 10")

    db.add_frame_defines("test", "INT 0 10")
    db.add_frame_defines("test2", "INT 0 10")
    frame.add_attribute("test", 7)
    frame.add_attribute("test2", 0)

    ecu = Ecu('TestEcu')
    ecu.add_attribute('ecu_define', 1)
    ecu.add_attribute('ecu_define2', 0)

    db.add_ecu(ecu)

    outdbc = io.BytesIO()
    canmatrix.formats.dump(db, outdbc, "dbc")
    assert 'BO_ 0 7' in outdbc.getvalue().decode('utf8')
    assert 'BO_ 0 0' in outdbc.getvalue().decode('utf8')
    assert 'TestEcu 1' in outdbc.getvalue().decode('utf8')
    assert 'TestEcu 0' in outdbc.getvalue().decode('utf8')

def test_env_var_with_val():

    dbc = io.BytesIO(textwrap.dedent(u'''\
        EV_ XYZ2_RADAR__LDWwarningStatusFl11: 0 [1|3] "km/h" 2 1 DUMMY_NODE_VECTOR0 Vector__XXX;
        BA_ "SystemEnvVarLongSymbol" EV_ XYZ2_RADAR__LDWwarningStatusFl11 "XYZ2_RADAR__LDWwarningStatus__RADAR_XYZ2";
        VAL_ XYZ2_RADAR__LDWwarningStatusFl11 0 "on" 1 "off" 2 "reserved" 3 "error" ;
    ''').encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc)    
    key, var = next(iter(matrix.env_vars.items()))
    assert key == 'XYZ2_RADAR__LDWwarningStatus__RADAR_XYZ2'
    assert var['min'] == '1'
    assert var['max'] == '3'
    assert var['initialValue'] == '2'
    assert var['unit'] == 'km/h'
    assert len(var['values']) == 4
    assert var['values']['0'] == 'on'
    assert var['values']['1'] == 'off'


def test_export_env_var_attributes_and_values():
    dbc = io.BytesIO(textwrap.dedent(u'''\
        EV_ Temperature: 1 [-40|125] "degC" 20 3 DUMMY_NODE_VECTOR0 Vector__XXX;
        BA_DEF_ EV_ "Kind" STRING ;
        BA_DEF_ EV_ "Priority" INT 0 10;
        BA_DEF_DEF_ "Priority" 5;
        BA_ "Kind" EV_ Temperature "outside sensor";
        BA_ "Priority" EV_ Temperature 7;
        VAL_ Temperature 126 "not \\"valid\\"" 127 "error" ;
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc)

    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")

    lines = outdbc.getvalue().decode('utf8').splitlines()
    assert 'BA_DEF_DEF_ "Priority" 5;' in lines
    assert 'BA_ "Kind" EV_ Temperature "outside sensor";' in lines
    assert 'BA_ "Priority" EV_ Temperature 7;' in lines
    outdbc.seek(0)
    env_vars = canmatrix.formats.dbc.load(outdbc).env_vars
    assert env_vars == matrix.env_vars
    assert env_vars["Temperature"]["values"] == {'126': 'not "valid"', '127': 'error'}


def test_ecu_attribute_for_unknown_ecu():
    # "BA_" for an ECU not listed in "BU_:" - attribute must not get lost (#827)
    dbc = io.BytesIO(textwrap.dedent(u'''\
        BO_ 100 testFrame: 8 Vector__XXX
         SG_ someSignal: 0|8@1+ (1,0) [0|255] "" Vector__XXX

        BA_ "Node Address" BU_ SOME_UNKNOWN_ECU 42;
        ''').encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc)

    ecu = matrix.ecu_by_name("SOME_UNKNOWN_ECU")
    assert ecu is not None
    assert ecu.attribute("Node Address") is not None

    
def test_signal_line_with_many_spaces_is_parsed_fast():
    # a "SG_" line with many spaces and no ':' must not cause catastrophic
    # regex backtracking while loading (#951)
    payload = b'VERSION ""\nBS_:\nBU_: E\nBO_ 100 M: 8 E\n SG_ ' + b' ' * 300 + b'x\n'

    start = time.perf_counter()
    matrix = canmatrix.formats.dbc.load(io.BytesIO(payload), dbcImportEncoding="utf8")
    elapsed = time.perf_counter() - start

    assert elapsed < 1.0
    assert len(matrix.frames[0].signals) == 0


@pytest.mark.parametrize("indicator, is_multiplexer, multiplex, mux_val", [
    ("M", True, "Multiplexor", None),
    ("m0", False, 0, 0),
    ("m1M", True, "Multiplexor", 1),
])
def test_multiplexer_indicator_in_signal_line(indicator, is_multiplexer, multiplex, mux_val):
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 123 someFrame: 8 someOtherEcu
     SG_ someSignal {} : 8|8@1+ (1,0) [0|9] ""  CCL_TEST
    ''').format(indicator).encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")

    signal = matrix.frames[0].signal_by_name("someSignal")
    assert signal is not None
    assert signal.is_multiplexer == is_multiplexer
    assert signal.multiplex == multiplex
    assert signal.mux_val == mux_val
    assert signal.start_bit == 8
    assert signal.size == 8
    assert signal.receivers == ["CCL_TEST"]


@pytest.mark.parametrize("line", [
    b'BO_ 200 ' + b':' * 20000,
    b'BA_DEF_ ' + b'" ' * 20000,
    b'BA_DEF_ SG_ ' + b'" ' * 20000,
    b'BA_DEF_DEF_ ' + b'" ' * 20000,
    b'BA_ "a" BO_ 100 1' + b' " BO_ 100 1' * 5000,
    b'BA_DEF_ "a" INT' + b' ' * 100000 + b'x',
    b'BA_DEF_DEF_ "a" 1' + b' ' * 100000 + b'x',
    b'BA_ "Baudrate" 1' + b' ' * 100000 + b'x',
    b'VAL_ ' + b'1' * 40000,
    b'VAL_ 100 s 0 "a"' + b' ' * 100000 + b'x',
    b'VAL_TABLE_ t 0 "a"' + b' ' * 100000 + b'x',
    b'BO_TX_BU_ 100 : E' + b' ' * 100000 + b'x',
    b'SIG_GROUP_ 100 g 1 : s' + b' ' * 100000 + b'x',
    b'SG_MUL_VAL_ 100 s m 1-1' + b' ' * 100000 + b'x',
    b'BO_TX_BU_ 100 : ' + b' ' * 100000 + b'x',
    b'VAL_ 100 s ' + b' ' * 100000 + b'x',
    b'VAL_TABLE_ t ' + b' ' * 100000 + b'x',
    b'BA_DEF_ "a" ' + b' ' * 100000 + b'x',
    b'BA_DEF_ BO_ "a" ' + b' ' * 100000 + b'x',
    b'BA_ "a" BO_ 100 ' + b' ' * 100000 + b'x',
    b'BA_ "a" SG_ 100 s ' + b' ' * 100000 + b'x',
    b'BA_ "a" BU_ E ' + b' ' * 100000 + b'x',
    b'BA_ "a" ' + b' ' * 100000 + b'x',
    b'SG_MUL_VAL_ 100 s m ' + b' ' * 100000 + b'x',
    b'SIG_VALTYPE_ 100 s' + b':' * 40000,
    b'EV_ a: 0 [0|1] "" 0 1 x ' + b' ' * 100000 + b'x',
    b'EV_ a: 0 [0|1] ""' + b'" 1 1 x ' * 10000,
    # pytest writes the id to an environment variable, which is limited to 32767 characters on Windows
], ids=lambda line: line[:24].decode())
def test_long_lines_without_semicolon_are_parsed_fast(line):
    # lines without the closing ';' must not cause polynomial regex
    # backtracking while loading (see also #951)
    payload = b'VERSION ""\nBS_:\nBU_: E\nBO_ 100 M: 8 E\n SG_ s : 0|8@1+ (1,0) [0|1] "" E\n' + line + b'\n'

    start = time.perf_counter()
    matrix = canmatrix.formats.dbc.load(io.BytesIO(payload), dbcImportEncoding="utf8")
    elapsed = time.perf_counter() - start

    assert elapsed < 1.0
    assert matrix.frames[0].name == "M"


def test_define_default_and_baudrate_ignore_spaces_before_semicolon():
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BA_DEF_ BO_ "GenMsgCycleTime" INT 0 65535 ;
    BA_DEF_DEF_ "GenMsgCycleTime" 100   ;
    BA_ "Baudrate" 500000   ;
    ''').encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")

    assert matrix.frame_defines["GenMsgCycleTime"].defaultValue == "100"
    assert matrix.attributes["Baudrate"] == "500000"


def test_ecu_with_one_letter_name_keeps_comment_and_attribute():
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BU_: A GW
    CM_ BU_ A "engine controller";
    BA_DEF_ BU_ "NodeAddress" INT 0 255;
    BA_ "NodeAddress" BU_ A 7;
    ''').encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")

    assert [ecu.name for ecu in matrix.ecus] == ["A", "GW"]
    assert matrix.ecu_by_name("A").comment == "engine controller"
    assert matrix.ecu_by_name("A").attribute("NodeAddress") == "7"


def test_long_ecu_name_is_used_for_transmitters_and_receivers():
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BU_: Short_Gateway_Name Short_Display_Name OTHER
    BO_ 1 Speed: 1 Short_Gateway_Name
     SG_ Value : 0|8@1+ (1,0) [0|0] "" Short_Display_Name,OTHER
    BO_TX_BU_ 1 : Short_Gateway_Name,OTHER;
    EV_ Mode: 0 [0|1] "" 0 1 DUMMY_NODE_VECTOR0 Short_Gateway_Name;
    BA_DEF_ BU_ "SystemNodeLongSymbol" STRING ;
    BA_ "SystemNodeLongSymbol" BU_ Short_Gateway_Name "Gateway_with_a_name_of_more_than_32_characters";
    BA_ "SystemNodeLongSymbol" BU_ Short_Display_Name "Display_with_a_name_of_more_than_32_characters";
    ''').encode('utf-8'))
    gateway = "Gateway_with_a_name_of_more_than_32_characters"
    display = "Display_with_a_name_of_more_than_32_characters"

    matrix = canmatrix.formats.dbc.load(dbc, dbcImportEncoding="utf8")

    assert [ecu.name for ecu in matrix.ecus] == [gateway, display, "OTHER"]
    frame = matrix.frames[0]
    assert frame.transmitters == [gateway, "OTHER"]
    assert frame.receivers == [display, "OTHER"]
    assert frame.signals[0].receivers == [display, "OTHER"]
    assert matrix.env_vars["Mode"]["accessNodes"] == [gateway]


def test_long_ecu_names_with_same_start_are_exported_with_unique_short_names():
    sender = "Battery_management_controller_unit_front"
    receiver = "Battery_management_controller_unit_rear"
    assert sender[:32] == receiver[:32]
    matrix = canmatrix.CanMatrix()
    matrix.add_ecu(Ecu(sender))
    matrix.add_ecu(Ecu(receiver))
    frame = Frame("Status", arbitration_id=1, size=1, transmitters=[sender])
    frame.add_signal(Signal("Value", size=8, receivers=[receiver]))
    matrix.add_frame(frame)

    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")

    lines = [line.split() for line in outdbc.getvalue().decode("iso-8859-1").splitlines()]
    nodes = next(line[1:] for line in lines if line[:1] == ["BU_:"])
    assert len(set(nodes)) == 2
    assert all(len(name) <= 32 for name in nodes)
    assert next(line[-1] for line in lines if line[:1] == ["BO_"]) == nodes[0]
    assert next(line[-1] for line in lines if line[:1] == ["SG_"]) == nodes[1]

    outdbc.seek(0)
    loaded = canmatrix.formats.dbc.load(outdbc)
    assert [ecu.name for ecu in loaded.ecus] == [sender, receiver]
    assert loaded.frames[0].transmitters == [sender]
    assert loaded.frames[0].signals[0].receivers == [receiver]


def test_free_signals_frame_keeps_its_id():
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 3221225472 VECTOR__INDEPENDENT_SIG_MSG: 0 Vector__XXX
     SG_ loaded : 0|8@1+ (1,0) [0|255] "" Vector__XXX

    CM_ SG_ 3221225472 loaded "a comment";
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc)
    matrix.add_signal(Signal("added", size=8))

    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")

    lines = outdbc.getvalue().decode("iso-8859-1").splitlines()
    assert [line for line in lines if line.startswith("BO_ ")] == [
        "BO_ 3221225472 VECTOR__INDEPENDENT_SIG_MSG: 0 Vector__XXX"]
    assert [line.split()[1] for line in lines if line.startswith(" SG_ ")] == ["loaded", "added"]
    assert 'CM_ SG_ 3221225472 loaded "a comment";' in lines


def test_string_cycle_times_are_read_without_quotes():
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 1 testFrame1: 1 TEST_ECU
     SG_ someSignal : 0|8@1+ (1,0) [0|255] "" CCL_TEST

    BA_DEF_ BO_ "GenMsgCycleTime" STRING ;
    BA_DEF_ SG_ "GenSigCycleTime" STRING ;
    BA_ "GenMsgCycleTime" BO_ 1 "100";
    BA_ "GenSigCycleTime" SG_ 1 someSignal "50";
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc)

    assert matrix.frames[0].cycle_time == 100
    assert matrix.frames[0].signals[0].cycle_time == 50


def test_cycle_time_survives_json_round_trip():
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 1 testFrame1: 1 TEST_ECU
     SG_ someSignal : 0|8@1+ (1,0) [0|255] "" CCL_TEST

    BA_DEF_ BO_ "GenMsgCycleTime" INT 0 65535;
    BA_ "GenMsgCycleTime" BO_ 1 100;
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc)

    json_file = io.BytesIO()
    canmatrix.formats.dump(matrix, json_file, "json", additionalFrameAttributes="GenMsgCycleTime")
    json_file.seek(0)
    from_json = canmatrix.formats.load_flat(json_file, "json")

    outdbc = io.BytesIO()
    canmatrix.formats.dump(from_json, outdbc, "dbc")
    outdbc.seek(0)
    reloaded = canmatrix.formats.dbc.load(outdbc)

    assert reloaded.frames[0].cycle_time == 100


@pytest.mark.parametrize("bad_frame_line", [
    "BO_ 257 NoTransmitter: 2",
    "BO_ 274923520 IdTooLong: 2 ECU1",
])
def test_signals_of_an_unreadable_frame_are_not_added_to_the_previous_frame(bad_frame_line):
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 256 Good: 2 ECU1
     SG_ GoodSig : 0|8@1+ (1,0) [0|255] "" Vector__XXX

    {}
     SG_ OtherSig : 0|16@1+ (1,0) [0|65535] "" Vector__XXX
    ''').format(bad_frame_line).encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc)

    assert [frame.name for frame in matrix.frames] == ["Good"]
    assert [signal.name for signal in matrix.frames[0].signals] == ["GoodSig"]


def test_sig_group_id_imported_as_int():
    """SIG_GROUP_ group id is stored as int (owner decision, #1119 round 5.5).

    Matches the Frame.add_signal_group annotation and all other importers.
    The dbc export writes str(id) either way, so the dbc roundtrip is unchanged.
    """
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 100 testFrame: 8 Vector__XXX
     SG_ s1: 0|8@1+ (1,0) [0|255] "" Vector__XXX
     SG_ s2: 8|8@1+ (1,0) [0|255] "" Vector__XXX
    SIG_GROUP_ 100 group1 5 : s1 s2;
    ''').encode('utf-8'))

    matrix = canmatrix.formats.dbc.load(dbc)
    group = matrix.frames[0].signalGroups[0]
    assert group.name == "group1"
    assert group.id == 5
    assert isinstance(group.id, int)
    assert [s.name for s in group.signals] == ["s1", "s2"]

    # dbc roundtrip: the export writes str(id), the reload yields the same int id
    outdbc = io.BytesIO()
    canmatrix.formats.dump(matrix, outdbc, "dbc")
    assert b"SIG_GROUP_ 100 group1 5 : s1 s2;" in outdbc.getvalue()
    reloaded = canmatrix.formats.dbc.load(io.BytesIO(outdbc.getvalue()))
    assert reloaded.frames[0].signalGroups[0].id == 5
    assert isinstance(reloaded.frames[0].signalGroups[0].id, int)


def test_sig_group_id_type_change_in_json_export():
    """Documented type change: the json export shows the group id as int, not str.

    Before the #1119 round 5.5 decision a dbc import stored the id as str, so
    json/yaml exports wrote "5"; they now write 5, consistent with all other
    importers and the Frame.add_signal_group annotation.
    """
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 100 testFrame: 8 Vector__XXX
     SG_ s1: 0|8@1+ (1,0) [0|255] "" Vector__XXX
    SIG_GROUP_ 100 group1 5 : s1;
    ''').encode('utf-8'))
    matrix = canmatrix.formats.dbc.load(dbc)

    out_file = io.BytesIO()
    canmatrix.formats.dump(matrix, out_file, "json", jsonExportAll=True)
    data = json.loads(out_file.getvalue().decode("utf-8"))
    group = data["messages"][0]["signal_groups"][0]
    assert group["name"] == "group1"
    assert group["id"] == 5
    assert isinstance(group["id"], int)


def test_dbc_export_without_min_max_limits_writes_zero_bounds_and_warns(caplog):
    """dbc export of None-limit signals: no crash, [0|0] bounds, one warning.

    dbc mandates numeric [min|max] in every SG_ line; per the owner decision
    (#1119 round 5.5, point 3) an unset bound is exported as 0 and the import
    maps [0|0] back to None. Before this fix the export crashed (phys2raw()
    in the GenSigStartValue check, then format_float(None) in the SG_ line).
    Such signals still get no start value export (#1113 decision).
    """
    matrix = CanMatrix()
    frame = Frame(name="test_frame", size=8, arbitration_id=10)
    frame.add_signal(Signal(name="no_limits", size=8, min=None, max=None))
    frame.add_signal(Signal(name="limited", size=8, min=0, max=100))
    matrix.add_frame(frame)

    with caplog.at_level(logging.WARNING):
        out = io.BytesIO()
        canmatrix.formats.dump(matrix, out, "dbc")

    # one summarized warning naming the affected signal
    assert "without min/max limits" in caplog.text
    assert "no_limits" in caplog.text
    # the export completed and contains both signals
    assert b"no_limits" in out.getvalue()
    assert b"limited" in out.getvalue()
    # the None-limit signal was exported with [0|0], the limited one unchanged
    sg_lines = [l for l in out.getvalue().decode("utf-8").splitlines() if l.strip().startswith("SG_")]
    no_limits_line = [l for l in sg_lines if "no_limits" in l][0]
    limited_line = [l for l in sg_lines if "limited" in l][0]
    assert "[0|0]" in no_limits_line
    assert "[0|100]" in limited_line
    # no start value export was produced (None-limit signals are skipped per the
    # #1113 decision; dump() works on a deepcopy, so assert on the output bytes)
    assert b"GenSigStartValue" not in out.getvalue()


def test_dbc_import_zero_bounds_become_none():
    """Import maps the dbc [0|0] bounds convention back to unset (None) limits."""
    dbc = io.BytesIO(textwrap.dedent(u'''\
    BO_ 10 test_frame: 8 TEST_ECU
     SG_ no_limits : 0|8@1+ (1,0) [0|0] "" TEST_ECU
     SG_ limited : 8|8@1+ (1,0) [0|100] "" TEST_ECU
     SG_ negative : 16|8@1+ (1,0) [-5|5] "" TEST_ECU
    ''').encode("utf-8"))

    matrix = canmatrix.formats.dbc.load(dbc)
    signals = {s.name: s for s in matrix.frames[0].signals}

    assert signals["no_limits"].min is None
    assert signals["no_limits"].max is None
    # regression: real bounds are imported unchanged
    assert signals["limited"].min == 0
    assert signals["limited"].max == 100
    assert signals["negative"].min == -5
    assert signals["negative"].max == 5


def test_dbc_none_limits_roundtrip():
    """Roundtrip: None limits -> export [0|0] -> import None again."""
    matrix = CanMatrix()
    frame = Frame(name="test_frame", size=8, arbitration_id=10)
    frame.add_signal(Signal(name="no_limits", size=8, min=None, max=None))
    frame.add_signal(Signal(name="limited", size=8, min=0, max=100))
    matrix.add_frame(frame)

    out = io.BytesIO()
    canmatrix.formats.dump(matrix, out, "dbc")
    out.seek(0)
    reimported = canmatrix.formats.dbc.load(out)
    signals = {s.name: s for s in reimported.frames[0].signals}

    assert signals["no_limits"].min is None
    assert signals["no_limits"].max is None
    assert signals["limited"].min == 0
    assert signals["limited"].max == 100


def test_dbc_export_start_value_define_still_written_for_limited_signals():
    """Regression: limited signals with a non-zero start value still get define+attribute."""
    matrix = CanMatrix()
    frame = Frame(name="test_frame", size=8, arbitration_id=10)
    frame.add_signal(Signal(name="with_start", size=8, min=0, max=100, initial_value=5))
    matrix.add_frame(frame)

    out = io.BytesIO()
    canmatrix.formats.dump(matrix, out, "dbc")

    # dump() works on a deepcopy, so assert on the output bytes
    assert b"GenSigStartValue" in out.getvalue()
    ba_lines = [l for l in out.getvalue().decode("utf-8").splitlines()
                if l.strip().startswith('BA_ "GenSigStartValue"')]
    assert len(ba_lines) == 1
    assert "with_start" in ba_lines[0]
