import io
import sys
import textwrap

import pytest

import canmatrix
import canmatrix.formats
from canmatrix import Frame, Signal
from canmatrix.exceptions import (
    MissingMuxSignal,
    MultiplexConflictError,
    MultiplexValidationError,
    ParseError,
    UnsupportedMultiplexError,
)


def load_dbc(source):
    return canmatrix.formats.loads_flat(
        textwrap.dedent(source).encode("utf-8"), "dbc")


def raw_values(decoded):
    return {name: signal.raw_value for name, signal in decoded.items()}


def assert_decode_encode_roundtrip(frame, payload, expected_names):
    decoded = frame.decode(payload)
    assert set(decoded) == set(expected_names)
    values = raw_values(decoded)
    assert frame.encode(values) == payload
    return values


def test_independent_multiplexers_decode_and_encode():
    db = load_dbc("""\
        BO_ 300 Independent: 6 Vector__XXX
         SG_ right_two m2 : 24|8@1+ (1,0) [0|255] \"\" Vector__XXX
         SG_ right_one m1 : 24|8@1+ (1,0) [0|255] \"\" Vector__XXX
         SG_ right_selector M : 16|8@1+ (1,0) [0|255] \"\" Vector__XXX
         SG_ left_one m1 : 8|8@1+ (1,0) [0|255] \"\" Vector__XXX
         SG_ left_zero m0 : 8|8@1+ (1,0) [0|255] \"\" Vector__XXX
         SG_ left_selector M : 0|8@1+ (1,0) [0|255] \"\" Vector__XXX
        SG_MUL_VAL_ 300 right_two right_selector 2-2;
        SG_MUL_VAL_ 300 right_one right_selector 1-1;
        SG_MUL_VAL_ 300 left_one left_selector 1-1;
        SG_MUL_VAL_ 300 left_zero left_selector 0-0;
        """)
    frame = db.frames[0]
    payload = bytes([1, 0x11, 2, 0x22, 0, 0])

    values = assert_decode_encode_roundtrip(
        frame,
        payload,
        {"left_selector", "left_one", "right_selector", "right_two"},
    )

    assert values["left_one"] == 0x11
    assert values["right_two"] == 0x22
    assert frame.encode(values, fill_value=True)[4:] == b"\xFF" * 2


def test_nested_multiplexers_decode_and_encode():
    frame = load_dbc("""\
        BO_ 301 Nested: 5 Vector__XXX
         SG_ branch_one m1 : 24|8@1+ (1,0) [0|255] \"\" Vector__XXX
         SG_ branch_zero m0 : 24|8@1+ (1,0) [0|255] \"\" Vector__XXX
         SG_ branch_selector m2M : 8|8@1+ (1,0) [0|255] \"\" Vector__XXX
         SG_ root_one m1 : 8|8@1+ (1,0) [0|255] \"\" Vector__XXX
         SG_ root_selector M : 0|8@1+ (1,0) [0|255] \"\" Vector__XXX
        SG_MUL_VAL_ 301 branch_one branch_selector 1-1;
        SG_MUL_VAL_ 301 branch_zero branch_selector 0-0;
        SG_MUL_VAL_ 301 branch_selector root_selector 2-2;
        SG_MUL_VAL_ 301 root_one root_selector 1-1;
        """).frames[0]
    payload = bytes([2, 1, 0, 0x44, 0])

    assert_decode_encode_roundtrip(
        frame, payload, {"root_selector", "branch_selector", "branch_one"})

    inactive = frame.decode(bytes([1, 0x33, 0x44, 0x55, 0]))
    assert set(inactive) == {"root_selector", "root_one"}


def test_multiple_multiplexer_ranges_decode_and_encode():
    db = load_dbc("""\
        BO_ 302 Ranges: 3 Vector__XXX
         SG_ occasional m0 : 8|8@1+ (1,0) [0|255] \"\" Vector__XXX
         SG_ single m1 : 8|8@1+ (1,0) [0|255] \"\" Vector__XXX
         SG_ range_selector M : 0|8@1+ (1,0) [0|255] \"\" Vector__XXX
        SG_MUL_VAL_ 302 occasional range_selector 0-0, 3-5;
        """)
    frame = db.frames[0]

    assert_decode_encode_roundtrip(
        frame, bytes([3, 0x55, 0]), {"range_selector", "occasional"})
    assert_decode_encode_roundtrip(
        frame, bytes([1, 0x66, 0]), {"range_selector", "single"})

    output = io.BytesIO()
    canmatrix.formats.dump(db, output, "dbc")
    loaded = canmatrix.formats.loads_flat(output.getvalue(), "dbc")
    assert loaded.frames[0].signal_by_name("occasional").mux_val_grp == [[0, 0], [3, 5]]


def make_root(name, start_bit):
    return Signal(
        name, start_bit=start_bit, size=8, is_signed=False, multiplex="Multiplexor")


def make_nested_selector(name, start_bit, parent, parent_value=1):
    signal = make_root(name, start_bit)
    signal.mux_val = parent_value
    signal.add_multiplexer_condition(parent, [[parent_value, parent_value]])
    return signal


def make_leaf(name, start_bit, parent, parent_value=1):
    signal = Signal(
        name, start_bit=start_bit, size=8, is_signed=False, multiplex=parent_value)
    signal.add_multiplexer_condition(parent, [[parent_value, parent_value]])
    return signal


def test_dbc_export_preserves_legacy_parent_with_multiple_roots():
    db = load_dbc("""\
        BO_ 303 LegacyRoots: 3 Vector__XXX
         SG_ leaf m1 : 8|8@1+ (1,0) [0|255] \"\" Vector__XXX
         SG_ root M : 0|8@1+ (1,0) [0|255] \"\" Vector__XXX
        """)
    db.frames[0].add_signal(make_root("root_b", 16))
    output = io.BytesIO()

    canmatrix.formats.dump(db, output, "dbc")

    assert b"SG_MUL_VAL_ 303 leaf root 1-1;" in output.getvalue()


def test_sibling_selectors_under_one_parent_are_all_processed():
    frame = Frame("siblings", size=5)
    frame.add_signal(make_root("root", 0))
    frame.add_signal(make_nested_selector("selector_a", 8, "root"))
    frame.add_signal(make_nested_selector("selector_b", 16, "root"))
    frame.add_signal(make_leaf("leaf_a", 24, "selector_a"))
    frame.add_signal(make_leaf("leaf_b", 32, "selector_b"))
    payload = bytes([1, 1, 1, 0x31, 0x32])

    assert_decode_encode_roundtrip(
        frame,
        payload,
        {"root", "selector_a", "selector_b", "leaf_a", "leaf_b"},
    )

    assert set(frame.decode(bytes(5))) == {"root"}
    assert frame.encode({"root": 0}) == bytes(5)
    with pytest.raises(MissingMuxSignal):
        frame.encode({"root": 1, "selector_b": 1})
    with pytest.raises(MissingMuxSignal):
        frame.encode({"root": 1, "selector_a": None, "selector_b": 1})


def test_deep_nesting_uses_iterative_tree_traversal():
    depth = sys.getrecursionlimit() + 100
    frame = Frame("deep", size=depth + 2)
    frame.add_signal(make_root("root", 0))
    parent = "root"
    for level in range(depth):
        name = "selector_{}".format(level)
        frame.add_signal(make_nested_selector(name, (level + 1) * 8, parent))
        parent = name
    frame.add_signal(make_leaf("leaf", (depth + 1) * 8, parent))
    frame.signals.reverse()
    payload = bytes([1]) * (depth + 2)

    decoded = frame.decode(payload)
    assert len(decoded) == depth + 2
    assert frame.encode(raw_values(decoded)) == payload


def test_missing_root_selector_value_is_an_error():
    frame = Frame("missing_root", size=2)
    frame.add_signal(make_root("root", 0))
    frame.add_signal(make_leaf("leaf", 8, "root"))

    with pytest.raises(MissingMuxSignal):
        frame.encode({"leaf": 7})


def test_static_signals_remain_active_in_every_multiplex_branch():
    frame = Frame("static", size=3)
    frame.add_signal(make_root("root", 0))
    frame.add_signal(make_leaf("conditional", 8, "root"))
    frame.add_signal(Signal("static", start_bit=16, size=8, is_signed=False))

    assert_decode_encode_roundtrip(
        frame, bytes([1, 7, 9]), {"root", "conditional", "static"})
    assert_decode_encode_roundtrip(frame, bytes([0, 0, 9]), {"root", "static"})


def test_legacy_single_parent_conditions_are_not_rewritten():
    frame = Frame("legacy", size=2)
    frame.add_signal(make_root("root", 0))
    leaf = frame.add_signal(Signal(
        "leaf", start_bit=8, size=8, is_signed=False, multiplex=1))
    leaf.muxer_for_signal = "root"

    assert leaf.get_multiplexer_conditions()[0].parent == "root"
    assert leaf.multiplexer_conditions == []
    assert_decode_encode_roundtrip(frame, bytes([1, 7]), {"root", "leaf"})
    assert leaf.multiplexer_conditions == []


def test_named_values_are_accepted_for_root_and_nested_selectors():
    frame = Frame("named", size=3)
    root = make_root("root", 0)
    root.add_values(1, "Active")
    selector = make_nested_selector("selector", 8, "root")
    selector.add_values(1, "Enabled")
    frame.add_signal(root)
    frame.add_signal(selector)
    frame.add_signal(make_leaf("leaf", 16, "selector"))

    assert frame.encode({"root": "Active", "selector": "Enabled", "leaf": 7}) == bytes([1, 1, 7])


def test_orphan_multiplexed_signal_is_rejected():
    frame = Frame("orphan", size=1)
    frame.add_signal(Signal("leaf", size=8, multiplex=1))

    with pytest.raises(MultiplexValidationError, match="no parent"):
        frame.decode(bytes([1]))


def test_overlap_in_exclusive_branches_is_allowed_but_active_conflict_is_not():
    frame = Frame("conflict", size=3)
    frame.add_signal(make_root("root_a", 0))
    frame.add_signal(make_root("root_b", 8))
    frame.add_signal(make_leaf("leaf_a", 16, "root_a"))
    frame.add_signal(make_leaf("leaf_b", 16, "root_b"))

    assert frame.encode({"root_a": 1, "root_b": 0, "leaf_a": 7, "leaf_b": 8}) == bytes([1, 0, 7])
    with pytest.raises(MultiplexConflictError):
        frame.encode({"root_a": 1, "root_b": 1, "leaf_a": 7, "leaf_b": 8})
    with pytest.raises(MultiplexConflictError):
        frame.decode(bytes([1, 1, 7]))


def test_overlap_within_one_active_branch_is_rejected():
    frame = Frame("shared_branch", size=2)
    frame.add_signal(make_root("root", 0))
    for name in ("leaf_a", "leaf_b"):
        leaf = Signal(name, start_bit=8, size=8, is_signed=False)
        leaf.add_multiplexer_condition("root", [[1, 2]])
        frame.add_signal(leaf)

    with pytest.raises(MultiplexConflictError):
        frame.encode({"root": 1, "leaf_a": 7, "leaf_b": 8})
    with pytest.raises(MultiplexConflictError):
        frame.decode(bytes([1, 7]))


def test_overlap_with_static_signal_is_rejected():
    frame = Frame("shared_static", size=2)
    frame.add_signal(make_root("root_a", 0))
    frame.add_signal(make_root("root_b", 8))
    frame.add_signal(Signal("static", start_bit=0, size=8, is_signed=False))

    with pytest.raises(MissingMuxSignal):
        frame.encode({"root_a": 1, "static": 7})
    with pytest.raises(MultiplexConflictError):
        frame.encode({"root_a": 1, "root_b": 0, "static": 7})
    with pytest.raises(MultiplexConflictError):
        frame.decode(bytes([1, 0]))


def test_missing_parent_duplicate_selector_and_cycle_are_rejected():
    missing = Frame("missing", size=2)
    missing.add_signal(make_root("root", 0))
    missing.add_signal(make_leaf("leaf", 8, "unknown"))
    with pytest.raises(MultiplexValidationError, match="Unknown parent"):
        missing.validate_multiplexing()

    duplicate = Frame("duplicate", size=2)
    duplicate.add_signal(make_root("root", 0))
    duplicate.add_signal(make_root("root", 8))
    with pytest.raises(MultiplexValidationError, match="Duplicate multiplexer"):
        duplicate.validate_multiplexing()

    cyclic = Frame("cyclic", size=2)
    cyclic.add_signal(make_nested_selector("selector_a", 0, "selector_b"))
    cyclic.add_signal(make_nested_selector("selector_b", 8, "selector_a"))
    with pytest.raises(MultiplexValidationError, match="cycle"):
        cyclic.validate_multiplexing()


MULTI_PARENT_DBC = textwrap.dedent("""\
    BO_ 100 MultiParent: 3 Vector__XXX
     SG_ leaf m1 : 16|8@1+ (1,0) [0|255] \"\" Vector__XXX
     SG_ M2 M : 8|8@1+ (1,0) [0|255] \"\" Vector__XXX
     SG_ M1 M : 0|8@1+ (1,0) [0|255] \"\" Vector__XXX
    SG_MUL_VAL_ 100 leaf M1 1-2;
    SG_MUL_VAL_ 100 leaf M2 3-4;
    """)


def load_multi_parent():
    return canmatrix.formats.loads_flat(MULTI_PARENT_DBC.encode("utf-8"), "dbc")


def condition_tuples(signal):
    return [
        (condition.parent, condition.value_ranges)
        for condition in signal.multiplexer_conditions
    ]


def test_condition_list_accepts_pairs_and_dicts():
    signal = Signal(multiplexer_conditions=[
        ("M1", [(1, 2)]),
        {"parent": "M2", "value_ranges": [(3, 4)]},
    ])

    assert condition_tuples(signal) == [("M1", [[1, 2]]), ("M2", [[3, 4]])]


def test_assigned_condition_list_is_normalized():
    signal = Signal()
    signal.multiplexer_conditions = [("M1", [(1, 2)])]

    assert signal.get_multiplexer_conditions()[0].parent == "M1"
    assert condition_tuples(signal) == [("M1", [[1, 2]])]


def test_multi_parent_and_conditions_and_legacy_view():
    frame = load_multi_parent().frames[0]
    leaf = frame.signal_by_name("leaf")

    assert condition_tuples(leaf) == [("M1", [[1, 2]]), ("M2", [[3, 4]])]
    assert leaf.muxer_for_signal is None
    assert leaf.mux_val_grp == []
    assert leaf.mux_val is None
    assert leaf.multiplexer_value_in_range(1, parent="M1")
    assert not leaf.multiplexer_value_in_range(1, parent="M2")
    with pytest.raises(ValueError, match="parent is required"):
        leaf.multiplexer_value_in_range(1)

    assert set(frame.decode(bytes([1, 3, 9]))) == {"M1", "M2", "leaf"}
    assert set(frame.decode(bytes([1, 4, 9]))) == {"M1", "M2", "leaf"}
    assert set(frame.decode(bytes([2, 5, 9]))) == {"M1", "M2"}
    assert set(frame.decode(bytes([3, 3, 9]))) == {"M1", "M2"}

    assert frame.encode({"M1": 1, "M2": 3, "leaf": 9}) == bytes([1, 3, 9])
    assert frame.encode({"M1": 2, "M2": 5, "leaf": 9}) == bytes([2, 5, 0])


@pytest.mark.parametrize("export_type", ["dbc", "json", "yaml"])
@pytest.mark.parametrize("export_all", [False, True])
def test_multiplexer_conditions_survive_format_roundtrips(export_type, export_all):
    db = load_multi_parent()
    output = io.BytesIO()
    options = {}
    if export_type != "dbc":
        options[export_type + "ExportAll"] = export_all
    canmatrix.formats.dump(db, output, export_type, **options)

    loaded = canmatrix.formats.loads_flat(output.getvalue(), export_type)
    leaf = loaded.frames[0].signal_by_name("leaf")
    assert condition_tuples(leaf) == [("M1", [[1, 2]]), ("M2", [[3, 4]])]
    assert set(loaded.frames[0].decode(bytes([1, 3, 9]))) == {"M1", "M2", "leaf"}


def test_unsupported_format_raises_instead_of_dropping_multiplexing():
    with pytest.raises(UnsupportedMultiplexError):
        canmatrix.formats.dump(load_multi_parent(), io.BytesIO(), "kcd")
    with pytest.raises(UnsupportedMultiplexError):
        canmatrix.formats.json.dump(
            load_multi_parent(), io.BytesIO(), jsonExportCanard=True)


@pytest.mark.parametrize("reference", ["999", "100 unknown M1", "100 leaf unknown"])
def test_dbc_invalid_multiplexer_references_raise_parse_error(reference):
    if reference == "999":
        line = "SG_MUL_VAL_ 999 leaf M1 1-1;"
    else:
        _, signal, parent = reference.split()
        line = "SG_MUL_VAL_ 100 {} {} 1-1;".format(signal, parent)
    dbc = textwrap.dedent("""\
        BO_ 100 Frame: 2 Vector__XXX
         SG_ leaf m1 : 8|8@1+ (1,0) [0|255] \"\" Vector__XXX
         SG_ M1 M : 0|8@1+ (1,0) [0|255] \"\" Vector__XXX
    """) + line + "\n"

    with pytest.raises(ParseError):
        canmatrix.formats.loads_flat(dbc.encode("utf-8"), "dbc")


def test_rename_signal_updates_every_multiplexer_condition():
    db = load_multi_parent()
    db.rename_signal("M1", "Renamed")

    leaf = db.frames[0].signal_by_name("leaf")
    assert condition_tuples(leaf)[0] == ("Renamed", [[1, 2]])
    assert db.frames[0].signal_by_name("Renamed") is not None
