# -*- coding: utf-8 -*-



import pytest
import logging

from canmatrix._canmatrix import CanMatrix
from canmatrix.Signal import Signal
from canmatrix.Frame import Frame
import canmatrix.copy


def test_merge():
    matrix1 = CanMatrix()
    frame1 = Frame("Frame1", arbitration_id=1)
    frame1.add_signal(Signal("SomeSignal"))
    matrix1.add_frame(frame1)

    matrix2 = CanMatrix()
    frame2 = Frame("Frame2", arbitration_id=2)
    matrix2.add_frame(frame2)

    matrix1.merge([matrix2])
    assert len(matrix1.frames) == 2


def test_merge_id_conflict_logs_conflicting_frame_name(caplog):
    matrix1 = CanMatrix()
    matrix1.add_frame(Frame("Frame1", arbitration_id=1))
    matrix2 = CanMatrix()
    matrix2.add_frame(Frame("Frame2", arbitration_id=1))
    with caplog.at_level(logging.WARNING):
        matrix1.merge([matrix2])
    assert "ID Conflict" in caplog.text
    assert "Frame1" in caplog.text  # name of the conflicting frame in the target
    assert len(matrix1.frames) == 1


def test_merge_id_conflict_with_unresolvable_target_frame(monkeypatch, caplog):
    matrix1 = CanMatrix()
    frame1 = Frame("Frame1", arbitration_id=1)
    matrix1.add_frame(frame1)
    matrix2 = CanMatrix()
    matrix2.add_frame(Frame("Frame2", arbitration_id=1))

    # copy_frame() detects the conflict with the same frame_by_id() lookup that
    # merge() uses for the log message, so the None case cannot occur naturally;
    # simulate a lookup that succeeds during the conflict check but returns None
    # for the log line
    lookups = iter([frame1, None])
    monkeypatch.setattr(matrix1, "frame_by_id", lambda arbitration_id: next(lookups))

    with caplog.at_level(logging.WARNING):
        matrix1.merge([matrix2])
    assert "ID Conflict" in caplog.text
    assert "0x1" in caplog.text  # raw arbitration id logged instead of a name


def test_copy_ecu_with_frames():
    matrix1 = CanMatrix()
    frame1 = Frame("Frame1", arbitration_id=1)
    frame1.add_signal(Signal("SomeSignal"))
    matrix1.add_frame(frame1)

    matrix2 = CanMatrix()
    frame2 = Frame("Frame2", arbitration_id=2, transmitters= ["ECU"])
    matrix2.add_frame(frame2)
    matrix2.update_ecu_list()

    canmatrix.copy.copy_ecu_with_frames("ECU", matrix2, matrix1)

    assert len(matrix1.frames) == 2
    assert len(matrix1.ecus) == 1


def test_copy_ecu_without_frames():
    matrix1 = CanMatrix()
    frame1 = Frame("Frame1", arbitration_id=1)
    frame1.add_signal(Signal("SomeSignal"))
    matrix1.add_frame(frame1)

    matrix2 = CanMatrix()
    frame2 = Frame("Frame2", arbitration_id=2, transmitters= ["ECU"])
    matrix2.add_frame(frame2)
    matrix2.update_ecu_list()
    matrix2.add_ecu_defines("attrib", "STRING")
    matrix2.ecu_by_name("ECU").add_attribute("attrib", "attribValue")

    canmatrix.copy.copy_ecu("ECU", matrix2, matrix1)

    assert len(matrix1.frames) == 1
    assert len(matrix1.ecus) == 1
    assert matrix1.ecu_by_name("ECU") is not None


def test_copy_ecu_with_attributes():
    matrix1 = CanMatrix()
    frame1 = Frame("Frame1", arbitration_id=1)
    frame1.add_signal(Signal("SomeSignal"))
    matrix1.add_frame(frame1)
    matrix1.add_ecu_defines("some_ecu_define", "STRING")

    matrix2 = CanMatrix()
    frame2 = Frame("Frame2", arbitration_id=2, transmitters= ["ECU"])
    matrix2.add_frame(frame2)
    matrix2.update_ecu_list()
    matrix2.add_ecu_defines("Node Address", "INT 0 255")
    matrix2.add_ecu_defines("attrib", "STRING")
    matrix2.add_ecu_defines("some_ecu_define", "STRING")
    matrix2.add_define_default("some_ecu_define", "default_value")
    matrix2.ecu_by_name("ECU").add_attribute("attrib", "attribValue")
    matrix2.ecu_by_name("ECU").add_attribute("Node Address", 42)

    canmatrix.copy.copy_ecu("ECU", matrix2, matrix1)

    assert len(matrix1.frames) == 1
    assert len(matrix1.ecus) == 1
    assert matrix1.ecu_by_name("ECU") is not None
    assert matrix1.ecu_by_name("ECU").attribute("Node Address") == '42'
    assert matrix1.ecu_by_name("ECU").attribute("some_ecu_define", matrix1) == "default_value"


def test_copy_frame_default_attributes():
    source = CanMatrix()
    frame1 = Frame("Frame1", arbitration_id=1)
    signal = Signal("Signal1")
    frame1.add_signal(Signal("SomeSignal"))
    frame1.add_signal(signal)
    source.add_frame(frame1)
    source.add_frame_defines("some_attribute", "STRING")
    source.add_define_default("some_attribute", "source_frame_default")
    source.add_signal_defines("some_signal_attribute", "STRING")
    source.add_define_default("some_signal_attribute", "source_sig_default")
    source.add_frame_defines("some_attribute_without_default", "STRING")

    #test if default value only defined in source and copied to target
    target = CanMatrix()
    target.add_frame_defines("some_attribute_without_default", "STRING")
    target.add_define_default("some_attribute_without_default", "0")
    canmatrix.copy.copy_frame(frame1.arbitration_id, source, target)
    assert target.frames[0].attribute("some_attribute", target) == "source_frame_default"
    assert target.frames[0].signals[0].attribute("some_signal_attribute", target) == "source_sig_default"
    assert target.frames[0].attribute("some_attribute_without_default", target) == "0"

    # test if define already exists, but has another default value:
    target2 = CanMatrix()
    target2.add_frame_defines("some_attribute", "STRING")
    target2.add_define_default("some_attribute", "target_frame_default")
    target2.add_signal_defines("some_signal_attribute", "STRING")
    target2.add_define_default("some_signal_attribute", "target_sig_default")
    canmatrix.copy.copy_frame(frame1.arbitration_id, source, target2)
    assert target2.frames[0].attribute("some_attribute", target2) == "source_frame_default"
    assert target2.frames[0].signals[0].attribute("some_signal_attribute", target2) == "source_sig_default"


@pytest.mark.parametrize("copy_function", ["frame", "signal"])
def test_copy_keeps_signal_define_default_of_target(copy_function):
    def matrix(default, frame_id, signal_name):
        db = CanMatrix()
        db.add_signal_defines("attr", "INT 0 100")
        db.add_define_default("attr", default)
        frame = Frame(signal_name + "Frame", arbitration_id=frame_id)
        frame.add_signal(Signal(signal_name, size=8))
        db.add_frame(frame)
        return db

    source = matrix("5", 2, "New")
    target = matrix("1", 1, "Old")
    old_signal = target.frames[0].signals[0]

    if copy_function == "frame":
        canmatrix.copy.copy_frame(source.frames[0].arbitration_id, source, target)
        new_signal = target.frames[1].signals[0]
    else:
        canmatrix.copy.copy_signal("New", source, target)
        new_signal = target.signals[0]

    assert old_signal.attribute("attr", target) == "1"
    assert new_signal.attribute("attr", target) == "5"


def test_copy_signal_without_value_for_enum_define():
    source = CanMatrix()
    source.add_signal_defines("send_type", 'ENUM "cyclic","on_change"')
    frame = Frame("Frame", arbitration_id=1)
    frame.add_signal(Signal("Speed", size=8))
    source.add_frame(frame)
    target = CanMatrix()

    canmatrix.copy.copy_signal("Speed", source, target)

    assert target.signals[0].name == "Speed"
    assert target.signal_defines["send_type"].definition == 'ENUM "cyclic","on_change"'


def test_copy_frame_unknown_id_warns_and_copies_nothing(caplog):
    """copy_frame with an id that does not exist in the source matrix.

    Before the #1107 stage-2 cleanup this crashed with AttributeError on
    frame.name (frame_by_id returns None); now it warns and copies nothing.
    """
    from canmatrix.ArbitrationId import ArbitrationId

    source = CanMatrix()
    source.add_frame(Frame("Frame1", arbitration_id=1))
    target = CanMatrix()

    with caplog.at_level(logging.WARNING):
        result = canmatrix.copy.copy_frame(ArbitrationId(99), source, target)

    assert result is False
    assert len(target.frames) == 0
    assert "nothing copied" in caplog.text
