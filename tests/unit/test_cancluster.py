# -*- coding: utf-8 -*-
import io

import pytest

import canmatrix
import canmatrix.formats
from canmatrix.cancluster import CanCluster


@pytest.fixture
def matrices():
    matrices = {}
    for bus, transmitter, receiver in (("First", "Sensor", "Gateway"), ("Second", "Gateway", "Display")):
        db = canmatrix.CanMatrix()
        for name in (transmitter, receiver, "Logger"):
            db.add_ecu(canmatrix.Ecu(name))
        frame = canmatrix.Frame("Speed", arbitration_id=0x100, size=8, transmitters=[transmitter])
        frame.add_signal(canmatrix.Signal("Counter", size=8, receivers=[receiver]))
        db.add_frame(frame)
        other = canmatrix.Frame("Other", arbitration_id=0x200, size=8, transmitters=[transmitter])
        other.add_signal(canmatrix.Signal("Counter", size=8, receivers=["Logger"]))
        db.add_frame(other)
        for frame in db.frames:
            frame.update_receiver()
        matrices[bus] = db
    return matrices


def ecus(matrices):
    return {
        (bus, frame.name): (frame.transmitters, frame.receivers, frame.signals[0].receivers)
        for bus, db in matrices.items() for frame in db.frames
    }


EXPECTED = {
    ("First", "Speed"): (["Sensor"], ["Gateway"], ["Gateway"]),
    ("First", "Other"): (["Sensor"], ["Logger"], ["Logger"]),
    ("Second", "Speed"): (["Gateway"], ["Display"], ["Display"]),
    ("Second", "Other"): (["Gateway"], ["Logger"], ["Logger"]),
}


def test_cluster_does_not_change_the_matrices(matrices):
    cluster = CanCluster(matrices)
    cluster.update()
    assert ecus(matrices) == EXPECTED


def test_cluster_merges_ecus_of_same_names(matrices):
    cluster = CanCluster(matrices)
    assert [frame.name for frame in cluster.frames] == ["Speed", "Other"]
    assert cluster.frames[0].transmitters == ["Sensor", "Gateway"]
    assert cluster.frames[0].receivers == ["Gateway", "Display"]
    assert [signal.name for signal in cluster.signals] == ["Counter"]
    assert cluster.signals[0].receivers == ["Gateway", "Logger", "Display"]


def test_kcd_keeps_receivers_of_signals_with_same_name(matrices):
    output = io.BytesIO()
    canmatrix.formats.dump(matrices, output, "kcd")
    assert ecus(canmatrix.formats.loads(output.getvalue(), "kcd")) == EXPECTED
