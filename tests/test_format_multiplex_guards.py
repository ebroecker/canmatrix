import io

import pytest

from canmatrix import CanMatrix, Frame, Signal
from canmatrix.exceptions import UnsupportedMultiplexError
from canmatrix.formats import kcd, sym


def make_root(name, start_bit):
    return Signal(
        name,
        start_bit=start_bit,
        size=8,
        is_signed=False,
        multiplex="Multiplexor",
    )


def make_matrix(structure):
    db = CanMatrix()
    frame = Frame("muxed", size=4)
    frame.add_signal(make_root("root_a", 0))

    if structure in ("multi_root", "multi_parent"):
        frame.add_signal(make_root("root_b", 8))

    leaf = Signal(
        "leaf",
        start_bit=16,
        size=8,
        is_signed=False,
        multiplex=1,
    )
    if structure == "multi_parent":
        leaf.add_multiplexer_condition("root_a", [[1, 1]])
        leaf.add_multiplexer_condition("root_b", [[1, 1]])
    frame.add_signal(leaf)
    db.add_frame(frame)
    return db


def direct_dump(export_type, db, output):
    if export_type == "kcd":
        kcd.dump({"": db}, output)
    else:
        sym.dump(db, output)


@pytest.mark.parametrize("export_type", ["sym", "kcd"])
@pytest.mark.parametrize("structure", ["multi_root", "multi_parent"])
def test_direct_dump_rejects_advanced_multiplexing(export_type, structure):
    output = io.BytesIO()

    with pytest.raises(UnsupportedMultiplexError, match=export_type):
        direct_dump(export_type, make_matrix(structure), output)

    assert output.getvalue() == b""


@pytest.mark.parametrize(
    "export_type, multiplex_marker",
    [("sym", b"Mux="), ("kcd", b"MuxGroup")],
)
def test_direct_dump_preserves_simple_multiplexing(export_type, multiplex_marker):
    output = io.BytesIO()

    direct_dump(export_type, make_matrix("simple"), output)

    assert b"muxed" in output.getvalue()
    assert multiplex_marker in output.getvalue()
