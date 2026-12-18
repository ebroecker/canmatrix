import canmatrix


def _matrix():
    m = canmatrix.CanMatrix()
    zero = m.add_frame(canmatrix.Frame("Zero", arbitration_id=canmatrix.ArbitrationId(0)))
    std = m.add_frame(canmatrix.Frame("Std", arbitration_id=canmatrix.ArbitrationId(0x100, extended=False)))
    ext = m.add_frame(canmatrix.Frame("Ext", arbitration_id=canmatrix.ArbitrationId(0x100, extended=True)))
    return m, zero, std, ext


def test_get_frame_by_id_finds_id_zero_and_missing_returns_none():
    m, zero, _, _ = _matrix()
    assert m.get_frame_by_id(0) is zero
    assert m.get_frame_by_id(0x123) is None


def test_get_frame_by_name_after_remove_and_rename():
    m, _, std, ext = _matrix()
    m.remove_frame(std)
    assert m.get_frame_by_name("Std") is None
    m.rename_frame(ext, "Renamed")
    assert m.get_frame_by_name("Renamed") is ext
    assert m.get_frame_by_name("Ext") is None


def test_get_frame_by_name_after_del_frame():
    m, _, std, _ = _matrix()
    m.del_frame(std)
    assert m.get_frame_by_name("Std") is None


def test_get_frame_by_id_preserves_existing_duplicate_id_behavior():
    m, _, _, ext = _matrix()
    assert m.get_frame_by_id(0x100) is ext
