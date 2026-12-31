import canmatrix.formats.dbc
import decimal
import io
import logging
import textwrap
import pytest

from canmatrix._canmatrix import CanMatrix
from canmatrix.ArbitrationId import ArbitrationId
from canmatrix.Ecu import Ecu
from canmatrix.Frame import Frame
from canmatrix.Signal import Signal

def test_empty_matrix_export():
    db = CanMatrix()
    outdbf = io.BytesIO()
    canmatrix.formats.dump(db, outdbf, "dbf")


def test_import_extended_frame():
    dbf = io.BytesIO(textwrap.dedent(u'''\
        [PROTOCOL] CAN
        [START_MSG] extFrame,19088743,8,1,1,X,testBU
        [START_SIGNALS] sig,8,1,0,U,255,0,1,0,1,,,
        [END_MSG]

        [START_DESC]
        [START_DESC_MSG]
        19088743 X "frame comment";
        [END_DESC_MSG]
        [START_DESC_SIG]
        19088743 X sig "signal comment";
        [END_DESC_SIG]
        [END_DESC]

        [START_PARAM_VAL]
        [START_PARAM_MSG_VAL]
        19088743,X,"frameAttr","1"
        [END_PARAM_MSG_VAL]
        [START_PARAM_SIG_VAL]
        19088743,X,sig,"sigAttr","2"
        [END_PARAM_SIG_VAL]
        [END_PARAM_VAL]
        ''').encode("iso-8859-1"))
    db = canmatrix.formats.load_flat(dbf, "dbf")
    frame = db.frames[0]
    assert frame.arbitration_id == ArbitrationId(id=0x1234567, extended=True)
    assert frame.comment == "frame comment"
    assert frame.attributes["frameAttr"] == "1"
    assert frame.signals[0].comment == "signal comment"
    assert frame.signals[0].attributes["sigAttr"] == "2"


@pytest.mark.parametrize("nodes, receivers", [("ECU2,ECU3", ["ECU2", "ECU3"]), ("ECU2", ["ECU2"]), ("", [])])
def test_import_signal_receivers(nodes, receivers):
    dbf = io.BytesIO((u"[PROTOCOL] CAN\n"
                      u"[START_MSG] Msg,100,8,1,1,S,ECU1\n"
                      u"[START_SIGNALS] Speed,8,1,0,U,255,0,1,0,1,km/h,," + nodes + u"\n"
                      u"[END_MSG]\n"
                      u"[NODE] ECU1,ECU2,ECU3\n").encode("utf-8"))
    db = canmatrix.formats.load_flat(dbf, "dbf")
    assert db.frames[0].signals[0].receivers == receivers
    assert db.frames[0].receivers == receivers


def test_extended_frame_round_trip():
    db = CanMatrix()
    frame = Frame("extFrame", arbitration_id=ArbitrationId(id=0x1234567, extended=True), size=8)
    signal = Signal("sig", start_bit=0, size=8, is_little_endian=True)
    signal.add_comment("signal comment")
    signal.add_attribute("sigAttr", "2")
    frame.add_signal(signal)
    frame.add_comment("frame comment")
    frame.add_attribute("frameAttr", "1")
    db.add_frame(frame)

    outdbf = io.BytesIO()
    canmatrix.formats.dump(db, outdbf, "dbf")
    db2 = canmatrix.formats.load_flat(io.BytesIO(outdbf.getvalue()), "dbf")

    frame2 = db2.frames[0]
    assert frame2.arbitration_id == ArbitrationId(id=0x1234567, extended=True)
    assert frame2.comment == "frame comment"
    assert frame2.attributes["frameAttr"] == "1"
    assert frame2.signals[0].comment == "signal comment"
    assert frame2.signals[0].attributes["sigAttr"] == "2"



def test_comments_round_trip():
    db = CanMatrix()
    db.add_ecu(canmatrix.Ecu("Sender"))
    db.ecus[0].add_comment('board 1; board 2')
    frame = Frame("Msg", arbitration_id=ArbitrationId(1), size=8, transmitters=["Sender"], comment='on; "cyclic" message')
    frame.add_signal(Signal("Real power", size=8, comment="positive: load; negative: source"))
    db.add_frame(frame)
    out = io.BytesIO()
    canmatrix.formats.dump(db, out, "dbf")

    loaded = canmatrix.formats.loads_flat(out.getvalue(), "dbf")

    assert loaded.ecus[0].comment == 'board 1; board 2'
    assert loaded.frames[0].comment == 'on; "cyclic" message'
    assert loaded.frames[0].signal_by_name("Real power").comment == "positive: load; negative: source"


def test_import_attribute_values_without_quotes():
    dbf = io.BytesIO(textwrap.dedent(u'''\
        [START_MSG] testFrame,291,8,1,1,S,testBU
        [START_SIGNALS] sig,8,1,0,U,255,0,1,0,1,,,
        [END_MSG]

        [NODE] testBU

        [START_PARAM]
        [START_PARAM_NET]
        "Baudrate",INT,500000,0,1000000
        "DBName",STRING,
        [END_PARAM_NET]
        [START_PARAM_NODE]
        "NetworkNode",INT,0,0,65535
        [END_PARAM_NODE]
        [END_PARAM]

        [START_PARAM_VAL]
        [START_PARAM_NET_VAL]
        "Baudrate",250000
        "DBName","Body"
        [END_PARAM_NET_VAL]
        [START_PARAM_NODE_VAL]
        testBU,"NetworkNode",273
        [END_PARAM_NODE_VAL]
        [END_PARAM_VAL]
        ''').encode("iso-8859-1"))
    db = canmatrix.formats.load_flat(dbf, "dbf")

    assert db.attributes == {"Baudrate": "250000", "DBName": "Body"}
    assert db.ecu_by_name("testBU").attributes == {"NetworkNode": "273"}


@pytest.mark.parametrize("default, attributes, initial_value", [
    ("5", ['291,S,sig,"GenSigStartValue","25"'], 10),
    ("5", [], -30),
    ("", [], 0),
])
def test_import_initial_value(default, attributes, initial_value):
    lines = [
        "[PROTOCOL] CAN",
        "[START_MSG] testFrame,291,8,1,1,S,testBU",
        "[START_SIGNALS] sig,8,1,0,U,255,0,1,-40,2,,,",
        "[END_MSG]",
        "[START_PARAM_SIG]",
        '"GenSigStartValue",FLOAT,{},0,255'.format(default),
        "[END_PARAM_SIG]",
        "[START_PARAM_SIG_VAL]",
        *attributes,
        "[END_PARAM_SIG_VAL]",
    ]

    signal = canmatrix.formats.loads_flat("\n".join(lines), "dbf").frames[0].signals[0]

    assert signal.initial_value == initial_value


def test_gensigcycletime_default_ignored():
    """DBF-Gegenstueck zum DBC-Test gleichen Namens (#1087):
    der GenSigCycleTime-Default darf Signalen ohne eigenen Wert keine
    Zykluszeit geben; der GenMsgCycleTime-Default fuer Frames bleibt (#1082).

    Gemessen auf development mit #1082 (vor diesem Fix): signal.cycle_time
    100 statt 0 und effective_cycle_time 10 statt 30 (gcd(30, 100)).
    """
    lines = [
        "[PROTOCOL] CAN",
        "[START_MSG] Status,256,8,1,1,S,Vector__XXX",
        "[START_SIGNALS] Speed,8,1,0,U,255,0,1,0,1,,,",
        "[END_MSG]",
        "[START_MSG] Slow,257,8,1,1,S,Vector__XXX",
        "[START_SIGNALS] Speed,8,1,0,U,255,0,1,0,1,,,",
        "[END_MSG]",
        "[START_MSG] Defaulted,258,8,1,1,S,Vector__XXX",
        "[START_SIGNALS] Speed,8,1,0,U,255,0,1,0,1,,,",
        "[END_MSG]",
        "[START_PARAM_MSG]",
        '"GenMsgCycleTime",INT,100,0,65535',
        "[END_PARAM_MSG]",
        "[START_PARAM_SIG]",
        '"GenSigCycleTime",INT,100,0,65535',
        "[END_PARAM_SIG]",
        "[START_PARAM_MSG_VAL]",
        '256,S,"GenMsgCycleTime","10"',
        '257,S,"GenMsgCycleTime","30"',
        "[END_PARAM_MSG_VAL]",
    ]
    db = canmatrix.formats.loads_flat("\n".join(lines), "dbf")

    status = db.frame_by_name("Status")
    assert status.cycle_time == 10
    assert status.signals[0].cycle_time == 0
    assert status.effective_cycle_time == 10

    slow = db.frame_by_name("Slow")
    assert slow.cycle_time == 30
    assert slow.signals[0].cycle_time == 0
    assert slow.effective_cycle_time == 30

    # Kernfeature aus #1082 bleibt: Frame ohne eigene Zeile bekommt den Default
    defaulted = db.frame_by_name("Defaulted")
    assert defaulted.cycle_time == 100
    assert defaulted.signals[0].cycle_time == 0


def test_initial_values_round_trip():
    db = CanMatrix()
    frame = Frame("testFrame", arbitration_id=ArbitrationId(id=0x123), size=8)
    for number, initial_value in enumerate([0, -40, 10]):
        frame.add_signal(Signal("sig{}".format(number), start_bit=8 * number, size=8, is_signed=False,
                                offset=-40, initial_value=initial_value))
    db.add_frame(frame)

    outdbf = io.BytesIO()
    canmatrix.formats.dump(db, outdbf, "dbf")
    db2 = canmatrix.formats.load_flat(io.BytesIO(outdbf.getvalue()), "dbf")

    assert [signal.initial_value for signal in db2.frames[0].signals] == [0, -40, 10]


def test_network_attributes_round_trip():
    db = CanMatrix()
    db.add_frame(Frame("testFrame", arbitration_id=ArbitrationId(id=0x123), size=8))
    db.add_global_defines("Baudrate", "INT 0 1000000")
    db.add_attribute("Baudrate", "250000")
    db.add_global_defines("Manufacturer", "STRING")
    db.add_attribute("Manufacturer", "Example Company")

    outdbf = io.BytesIO()
    canmatrix.formats.dump(db, outdbf, "dbf")
    db2 = canmatrix.formats.load_flat(io.BytesIO(outdbf.getvalue()), "dbf")

    assert db2.attributes == {"Baudrate": "250000", "Manufacturer": "Example Company"}


def test_import_define_defaults():
    dbf = io.BytesIO(textwrap.dedent(u'''\
        [PROTOCOL] CAN
        [START_MSG] testFrame,291,8,1,1,S,testBU
        [START_SIGNALS] sig,8,1,0,U,255,0,1,0,1,,,
        [END_MSG]

        [START_PARAM]
        [START_PARAM_NET]
        "Baudrate",INT,500000,0,1000000
        [END_PARAM_NET]
        [START_PARAM_NODE]
        "NodeAddress",HEX,16,0,255
        [END_PARAM_NODE]
        [START_PARAM_MSG]
        "GenMsgCycleTime",INT,100,0,65535
        [END_PARAM_MSG]
        [START_PARAM_SIG]
        "GenSigStartValue",FLOAT,1.5,-10,100
        [END_PARAM_SIG]
        [END_PARAM]
        ''').encode("iso-8859-1"))
    db = canmatrix.formats.load_flat(dbf, "dbf")

    assert db.global_defines["Baudrate"].definition == "INT 0 1000000"
    assert db.global_defines["Baudrate"].defaultValue == "500000"
    assert db.ecu_defines["NodeAddress"].definition == "HEX 0 255"
    assert db.ecu_defines["NodeAddress"].defaultValue == "16"
    assert db.frame_defines["GenMsgCycleTime"].definition == "INT 0 65535"
    assert db.frame_defines["GenMsgCycleTime"].defaultValue == "100"
    assert db.signal_defines["GenSigStartValue"].definition == "FLOAT -10 100"
    assert db.signal_defines["GenSigStartValue"].defaultValue == "1.5"


def test_define_defaults_round_trip():
    db = CanMatrix()
    frame = Frame("testFrame", arbitration_id=ArbitrationId(id=0x123), size=8, cycle_time=100)
    frame.add_signal(Signal("sig", start_bit=0, size=8, is_little_endian=True))
    db.add_frame(frame)
    db.add_global_defines("Baudrate", "INT 0 1000000")
    db.add_define_default("Baudrate", "500000")
    db.add_frame_defines("GenMsgSendType", "INT 0 7")
    db.add_define_default("GenMsgSendType", "3")

    outdbf = io.BytesIO()
    canmatrix.formats.dump(db, outdbf, "dbf")
    db2 = canmatrix.formats.load_flat(io.BytesIO(outdbf.getvalue()), "dbf")

    assert db2.global_defines["Baudrate"].definition == "INT 0 1000000"
    assert db2.global_defines["Baudrate"].defaultValue == "500000"
    assert db2.frame_defines["GenMsgSendType"].definition == "INT 0 7"
    assert db2.frame_defines["GenMsgSendType"].defaultValue == "3"
    assert db2.frame_defines["GenMsgCycleTime"].definition == "INT 0 65535"


def test_sym_to_dbf():
    """The defines of a SYM file have types that dbf does not have."""
    matrix = canmatrix.formats.loadp_flat("tests/files/sym/test.sym")
    out = io.BytesIO()
    canmatrix.formats.dump(matrix, out, "dbf")

    imported = canmatrix.formats.loads_flat(out.getvalue(), "dbf")

    assert imported.frame_defines["Sendable"].type == "STRING"
    assert imported.signal_defines["LongName"].defaultValue == ""
    assert len(imported.frames) == len(matrix.frames)
    assert imported.frames[0].attributes["Sendable"] == matrix.frames[0].attributes["Sendable"]


@pytest.mark.parametrize("line", [
    # BUSMASTER writes the default before the values
    '"GenMsgSendType",ENUM,"Cyclic","NoMsgSendType","not available","Cyclic"',
    # canmatrix <= 1.3.2 wrote the default after the values
    '"GenMsgSendType",ENUM,,"NoMsgSendType","not available","Cyclic",Cyclic',
    '"GenMsgSendType",ENUM,"NoMsgSendType","not available","Cyclic",Cyclic',
])
def test_import_enum_define(line):
    dbf = io.BytesIO(textwrap.dedent(u'''\
        [START_MSG] testFrame,291,8,1,1,S,testBU
        [START_SIGNALS] sig,8,1,0,U,255,0,1,0,1,,,
        [END_MSG]

        [START_PARAM]
        [START_PARAM_MSG]
        {}
        [END_PARAM_MSG]
        [END_PARAM]

        [START_PARAM_VAL]
        [START_PARAM_MSG_VAL]
        291,S,"GenMsgSendType","1"
        [END_PARAM_MSG_VAL]
        [END_PARAM_VAL]
        ''').format(line).encode("iso-8859-1"))
    db = canmatrix.formats.load_flat(dbf, "dbf")

    assert db.frame_defines["GenMsgSendType"].values == ["NoMsgSendType", "not available", "Cyclic"]
    assert db.frame_defines["GenMsgSendType"].defaultValue == "Cyclic"
    assert db.frames[0].attributes["GenMsgSendType"] == "not available"


@pytest.mark.parametrize("definition", [
    'ENUM "NoMsgSendType","not available","Cyclic"',
    'ENUM  "NoMsgSendType","not available","Cyclic"',
])
def test_enum_define_round_trip(definition):
    db = CanMatrix()
    frame = Frame("testFrame", arbitration_id=ArbitrationId(id=0x123), size=8)
    frame.add_attribute("GenMsgSendType", "not available")
    db.add_frame(frame)
    db.add_frame_defines("GenMsgSendType", definition)
    db.add_define_default("GenMsgSendType", "Cyclic")

    outdbf = io.BytesIO()
    canmatrix.formats.dump(db, outdbf, "dbf")
    assert b'"GenMsgSendType",ENUM,"Cyclic","NoMsgSendType","not available","Cyclic"\n' in outdbf.getvalue()

    db2 = canmatrix.formats.load_flat(io.BytesIO(outdbf.getvalue()), "dbf")
    assert db2.frame_defines["GenMsgSendType"].values == ["NoMsgSendType", "not available", "Cyclic"]
    assert db2.frame_defines["GenMsgSendType"].defaultValue == "Cyclic"
    assert db2.frames[0].attributes["GenMsgSendType"] == "not available"


def test_cycle_times_round_trip():
    db = CanMatrix()
    frame = Frame("cyclic", arbitration_id=ArbitrationId(id=0x123), size=8, cycle_time=100)
    frame.add_signal(Signal("cyclicSig", start_bit=0, size=8, is_little_endian=True, cycle_time=50))
    frame.add_signal(Signal("sig", start_bit=8, size=8, is_little_endian=True))
    db.add_frame(frame)
    db.add_frame(Frame("event", arbitration_id=ArbitrationId(id=0x124), size=8))

    outdbf = io.BytesIO()
    canmatrix.formats.dump(db, outdbf, "dbf")
    db2 = canmatrix.formats.load_flat(io.BytesIO(outdbf.getvalue()), "dbf")

    assert db2.frame_by_name("cyclic").cycle_time == 100
    assert db2.frame_by_name("event").cycle_time == 0
    assert db2.frame_by_name("cyclic").signal_by_name("cyclicSig").cycle_time == 50
    assert db2.frame_by_name("cyclic").signal_by_name("sig").cycle_time == 0


@pytest.mark.parametrize("value, cycle_time", [
    ('"50"', 50),
    ('50', 50),
    ('1250', 1250),
    ('"None"', 0),
    ('""', 0),
    ('', 0),
])
def test_import_cycle_times(value, cycle_time):
    dbf = io.BytesIO(textwrap.dedent(u'''\
        [PROTOCOL] CAN
        [START_MSG] testFrame,291,8,1,1,S,testBU
        [START_SIGNALS] sig,8,1,0,U,255,0,1,0,1,,,
        [END_MSG]

        [START_PARAM_VAL]
        [START_PARAM_MSG_VAL]
        291,S,"GenMsgCycleTime",VALUE
        [END_PARAM_MSG_VAL]
        [START_PARAM_SIG_VAL]
        291,S,sig,"GenSigCycleTime",VALUE
        [END_PARAM_SIG_VAL]
        [END_PARAM_VAL]
        ''').replace("VALUE", value).encode("iso-8859-1"))
    db = canmatrix.formats.load_flat(dbf, "dbf")

    assert db.frames[0].cycle_time == cycle_time
    assert db.frames[0].signals[0].cycle_time == cycle_time


def test_signal_min_max_round_trip_without_rounding():
    db = CanMatrix()
    frame = Frame("frame", arbitration_id=ArbitrationId(id=0x123), size=8)
    frame.add_signal(Signal("big", start_bit=0, size=32, is_little_endian=True, is_signed=False,
                            min=0, max=4294967295))
    frame.add_signal(Signal("neg", start_bit=32, size=32, is_little_endian=True, is_signed=True,
                            min=-2147483648, max=2147483647))
    db.add_frame(frame)

    outdbf = io.BytesIO()
    canmatrix.formats.dump(db, outdbf, "dbf")
    db2 = canmatrix.formats.load_flat(io.BytesIO(outdbf.getvalue()), "dbf")

    big = db2.frames[0].signal_by_name("big")
    neg = db2.frames[0].signal_by_name("neg")
    assert (big.min, big.max) == (0, 4294967295)
    assert (neg.min, neg.max) == (-2147483648, 2147483647)


def _dbf_round_trip_min_max(factor, min_value, max_value, size=32):
    db = CanMatrix()
    frame = Frame("frame", arbitration_id=ArbitrationId(id=0x123), size=8)
    frame.add_signal(Signal("sig", start_bit=0, size=size, is_little_endian=True, is_signed=False,
                            factor=factor, min=min_value, max=max_value))
    db.add_frame(frame)

    outdbf = io.BytesIO()
    canmatrix.formats.dump(db, outdbf, "dbf")
    db2 = canmatrix.formats.load_flat(io.BytesIO(outdbf.getvalue()), "dbf")
    sig = db2.frames[0].signal_by_name("sig")
    return sig.min, sig.max


@pytest.mark.parametrize("max_value", ["0.7", "0.3"])
def test_signal_min_max_inexact_raw_division_round_trip(max_value):
    # max / factor is not exact: 0.7 / 0.1 == 6.999999999999999
    assert _dbf_round_trip_min_max(decimal.Decimal("0.1"), 0, decimal.Decimal(max_value)) == (0, decimal.Decimal(max_value))


@pytest.mark.parametrize("max_value", [0.30000000000000004, 2.0 ** 64])
def test_signal_min_max_needs_more_than_15_digits_round_trip(max_value):
    # no tolerance when factor is 1, so '{:.15g}' (0.3, 1.84467440737096e+19) is not good enough
    min_loaded, max_loaded = _dbf_round_trip_min_max(1, 0, max_value, size=64)
    assert (min_loaded, float(max_loaded)) == (0, max_value)


@pytest.mark.parametrize("comment", ['set to "on"', '"on" is set', "in km/h;", 'the "fast" mode', "plain", '"', ""])
def test_quotes_and_semicolon_in_comments(comment):
    db = CanMatrix()
    db.add_ecu(Ecu("ecu"))
    db.ecus[0].add_comment(comment)
    frame = Frame("frame", arbitration_id=ArbitrationId(id=0x123), size=8, comment=comment)
    frame.add_signal(Signal("sig", size=8, comment=comment))
    db.add_frame(frame)

    outdbf = io.BytesIO()
    canmatrix.formats.dump(db, outdbf, "dbf")
    db2 = canmatrix.formats.load_flat(io.BytesIO(outdbf.getvalue()), "dbf")

    assert db2.ecus[0].comment == comment
    assert db2.frames[0].comment == comment
    assert db2.frames[0].signal_by_name("sig").comment == comment


@pytest.mark.parametrize("text, comment", [('"a comment";', "a comment"), ('"a comment"', "a comment"),
                                           ('"a comment" ;', "a comment"), (' "a comment";', "a comment"),
                                           ("a comment;", "a comment")])
def test_decode_comment(text, comment):
    assert canmatrix.formats.dbf.decode_comment(text) == comment


def test_export_free_signals():
    db = CanMatrix()
    db.add_signal(Signal("freeSignal", size=8))

    outdbf = io.BytesIO()
    canmatrix.formats.dump(db, outdbf, "dbf")

    content = outdbf.getvalue().decode("iso-8859-1")
    assert "[START_MSG] VECTOR__INDEPENDENT_SIG_MSG,1073741824,0,1,0,X," in content
    assert "[START_SIGNALS] freeSignal,8," in content


@pytest.mark.parametrize("default", [None, "0", "10"])
def test_changed_start_value(default):
    db = CanMatrix()
    frame = Frame("frame", arbitration_id=ArbitrationId(id=0x123), size=8)
    for number, start_value in enumerate((0, 10, 42)):
        frame.add_signal(Signal("sig%d" % number, size=8, start_bit=8 * number, is_signed=False, initial_value=start_value))
    db.add_frame(frame)
    db.add_signal_defines("GenSigStartValue", "INT 0 255")
    db.add_define_default("GenSigStartValue", default)
    # the value from a loaded file, before it was changed to 42
    frame.signals[2].add_attribute("GenSigStartValue", "20")

    outdbf = io.BytesIO()
    canmatrix.formats.dump(db, outdbf, "dbf")
    db2 = canmatrix.formats.load_flat(io.BytesIO(outdbf.getvalue()), "dbf")
    assert [signal.initial_value for signal in db2.frames[0].signals] == [0, 10, 42]


def _dbf_signal_fields(content, signal_name):
    """Fields of the [START_SIGNALS] line of a signal: name, size, start byte,
    start bit, sign, max, min, byteorder, offset, factor, unit, multiplex, ..."""
    prefix = "[START_SIGNALS] " + signal_name + ","
    line = next(line for line in content.splitlines() if line.startswith(prefix))
    return line[len("[START_SIGNALS] "):].split(",")


def test_dbf_export_min_max_none_and_set():
    db = CanMatrix()
    frame = Frame("frame", arbitration_id=ArbitrationId(id=0x123), size=8)
    # explicit None: the attrs defaults do not run, min/max stay None (the crash case)
    frame.add_signal(Signal("NoRange", start_bit=0, size=8, is_signed=False, min=None, max=None))
    frame.add_signal(Signal("WithRange", start_bit=8, size=8, is_signed=False, min=1, max=5))
    db.add_frame(frame)

    outdbf = io.BytesIO()
    canmatrix.formats.dump(db, outdbf, "dbf")  # crashed with TypeError on float(None) before
    content = outdbf.getvalue().decode("iso-8859-1")

    # decision #1107: not specified -> empty cell each (max is field 5, min field 6)
    no_range = _dbf_signal_fields(content, "NoRange")
    assert (no_range[5], no_range[6]) == ("", "")
    # regression: set min/max are exported unchanged
    with_range = _dbf_signal_fields(content, "WithRange")
    assert (with_range[5], with_range[6]) == ("5", "1")


_DBF_HEADER = (u"[PROTOCOL] CAN\n"
               u"[NODE] testBU\n"
               u"[START_MSG] knownFrame,291,8,1,1,S,testBU\n"
               u"[START_SIGNALS] sig,8,1,0,U,255,0,1,0,1,,,\n"
               u"[END_MSG]\n")


def _load_dbf_with_warnings(text, caplog):
    with caplog.at_level(logging.WARNING):
        return canmatrix.formats.load_flat(io.BytesIO(text.encode("iso-8859-1")), "dbf")


def test_dbf_import_unknown_frame_warns_and_continues(caplog):
    db = _load_dbf_with_warnings(_DBF_HEADER + textwrap.dedent(u'''\
        [START_DESC]
        [START_DESC_SIG]
        999 S sig "comment for unknown frame";
        291 S sig "good signal comment";
        [END_DESC_SIG]
        [END_DESC]
        [START_PARAM_VAL]
        [START_PARAM_MSG_VAL]
        999,S,"frameAttr","1"
        291,S,"goodAttr","2"
        [END_PARAM_MSG_VAL]
        [END_PARAM_VAL]
        '''), caplog)
    assert "unknown frame" in caplog.text
    frame = db.frame_by_name("knownFrame")
    assert frame.signal_by_name("sig").comment == "good signal comment"
    assert frame.attributes["goodAttr"] == "2"
    assert "frameAttr" not in frame.attributes


def test_dbf_import_unknown_ecu_warns_and_continues(caplog):
    db = _load_dbf_with_warnings(_DBF_HEADER + textwrap.dedent(u'''\
        [START_DESC]
        [START_DESC_NODE]
        unknownEcu "comment for unknown ECU";
        testBU "good ecu comment";
        [END_DESC_NODE]
        [END_DESC]
        [START_PARAM_VAL]
        [START_PARAM_NODE_VAL]
        unknownEcu,"nodeAttr","1"
        testBU,"goodNodeAttr","2"
        [END_PARAM_NODE_VAL]
        [END_PARAM_VAL]
        '''), caplog)
    assert "unknown ECU" in caplog.text
    ecu = db.ecu_by_name("testBU")
    assert ecu.comment == "good ecu comment"
    assert ecu.attributes["goodNodeAttr"] == "2"
    assert "nodeAttr" not in ecu.attributes


def test_dbf_import_unknown_signal_warns_and_continues(caplog):
    db = _load_dbf_with_warnings(_DBF_HEADER + textwrap.dedent(u'''\
        [START_DESC]
        [START_DESC_SIG]
        291 S unknownSig "comment for unknown signal";
        291 S sig "good signal comment";
        [END_DESC_SIG]
        [END_DESC]
        [START_PARAM_VAL]
        [START_PARAM_SIG_VAL]
        291,S,unknownSig,"sigAttr","1"
        291,S,sig,"goodSigAttr","2"
        [END_PARAM_SIG_VAL]
        [END_PARAM_VAL]
        '''), caplog)
    assert "unknown signal" in caplog.text
    signal = db.frame_by_name("knownFrame").signal_by_name("sig")
    assert signal.comment == "good signal comment"
    assert signal.attributes["goodSigAttr"] == "2"
    assert "sigAttr" not in signal.attributes


def test_dbf_import_malformed_signal_description_warns_and_continues(caplog):
    db = _load_dbf_with_warnings(_DBF_HEADER + textwrap.dedent(u'''\
        [START_DESC]
        [START_DESC_SIG]
        garbage
        291 S sig "good signal comment";
        [END_DESC_SIG]
        [END_DESC]
        '''), caplog)
    assert "malformed SignalDescription line" in caplog.text
    assert db.frame_by_name("knownFrame").signal_by_name("sig").comment == "good signal comment"
