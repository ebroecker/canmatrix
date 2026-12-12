import canmatrix.formats.dbc
import io
import textwrap

from canmatrix._canmatrix import CanMatrix
from canmatrix.ArbitrationId import ArbitrationId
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
