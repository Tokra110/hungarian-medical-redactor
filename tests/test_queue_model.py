from PySide6.QtCore import Qt

from redactor import PLACEHOLDER_MAP, FileEvent, Stage


def _model(qapp, paths):
    from gui.queue_model import QueueModel

    m = QueueModel()
    m.add_paths(paths)
    return m


def _partial(path, counts):
    return FileEvent(str(path), Stage.PARTIAL, counts=counts, error="Page 2: invented failure")


def test_add_paths_dedupes_and_filters_non_pdf(qapp, tmp_path):
    a = tmp_path / "a.pdf"
    b = tmp_path / "b.PDF"
    t = tmp_path / "c.txt"
    for f in (a, b, t):
        f.touch()

    m = _model(qapp, [str(a), str(b), str(t), str(a)])
    assert m.rowCount() == 2


def test_event_flow_updates_status_and_counts(qapp, tmp_path):
    from gui import i18n

    i18n.set_language("en")
    a = tmp_path / "a.pdf"
    a.touch()
    m = _model(qapp, [str(a)])

    m.apply_event(FileEvent(str(a), Stage.CONVERTING))
    assert m.data(m.index(0, 1), Qt.DisplayRole) == "Converting…"

    counts = {"NAME": 3, "TAJ": 1, "DATE_OF_BIRTH": 2, "ADDRESS": 1, "LOCATION": 1, "PHONE": 1}
    m.apply_event(FileEvent(str(a), Stage.DONE, counts=counts))
    assert m.data(m.index(0, 1), Qt.DisplayRole) == "Done"
    assert m.data(m.index(0, 2), Qt.DisplayRole) == "3"   # names
    assert m.data(m.index(0, 3), Qt.DisplayRole) == "1"   # taj
    assert m.data(m.index(0, 4), Qt.DisplayRole) == "2"   # dates
    assert m.data(m.index(0, 5), Qt.DisplayRole) == "2"   # addr = ADDRESS + LOCATION
    assert m.data(m.index(0, 6), Qt.DisplayRole) == "9"   # total


def test_zero_names_row_flagged_amber(qapp, tmp_path):
    from gui import i18n

    i18n.set_language("en")
    a = tmp_path / "a.pdf"
    a.touch()
    m = _model(qapp, [str(a)])
    m.apply_event(FileEvent(str(a), Stage.DONE, counts={"TAJ": 1}))

    assert m.data(m.index(0, 1), Qt.DisplayRole) == "0 names"
    assert m.data(m.index(0, 0), Qt.BackgroundRole) is not None


def test_pending_paths_includes_queued_and_failed_only(qapp, tmp_path):
    a, b, c = (tmp_path / f"{n}.pdf" for n in "abc")
    for f in (a, b, c):
        f.touch()
    m = _model(qapp, [str(a), str(b), str(c)])
    m.apply_event(FileEvent(str(a), Stage.DONE, counts={"NAME": 1}))
    m.apply_event(FileEvent(str(b), Stage.FAILED, error="boom"))

    assert m.pending_paths() == [str(b), str(c)]


def test_partial_row_shows_its_counts_and_is_flagged_amber(qapp, tmp_path):
    from gui import i18n

    i18n.set_language("en")
    a = tmp_path / "a.pdf"
    a.touch()
    m = _model(qapp, [str(a)])
    m.apply_event(_partial(a, {"NAME": 2, "TAJ": 1}))

    assert m.data(m.index(0, 1), Qt.DisplayRole) == "Incomplete"
    assert m.data(m.index(0, 2), Qt.DisplayRole) == "2"
    assert m.data(m.index(0, 6), Qt.DisplayRole) == "3"
    assert "Page 2: invented failure" in m.data(m.index(0, 1), Qt.ToolTipRole)
    assert m.data(m.index(0, 0), Qt.BackgroundRole) is not None
    assert m.data(m.index(0, 0), Qt.ForegroundRole) is not None


def test_partial_row_without_names_still_says_incomplete(qapp, tmp_path):
    from gui import i18n

    i18n.set_language("en")
    a = tmp_path / "a.pdf"
    a.touch()
    m = _model(qapp, [str(a)])
    m.apply_event(_partial(a, {"TAJ": 1}))

    assert m.data(m.index(0, 1), Qt.DisplayRole) == "Incomplete"


def test_partial_status_is_translated(qapp, tmp_path):
    from gui import i18n

    a = tmp_path / "a.pdf"
    a.touch()
    m = _model(qapp, [str(a)])
    m.apply_event(_partial(a, {"NAME": 1}))

    i18n.set_language("hu")
    try:
        assert m.data(m.index(0, 1), Qt.DisplayRole) == "Hiányos"
        assert "Page 2: invented failure" in m.data(m.index(0, 1), Qt.ToolTipRole)
    finally:
        i18n.set_language("en")


def test_start_runs_a_partial_row_again(qapp, tmp_path):
    a = tmp_path / "a.pdf"
    a.touch()
    m = _model(qapp, [str(a)])
    m.apply_event(_partial(a, {"NAME": 1}))

    assert m.pending_paths() == [str(a)]


def test_clear_and_remove_rows(qapp, tmp_path):
    a, b = (tmp_path / f"{n}.pdf" for n in "ab")
    a.touch()
    b.touch()
    m = _model(qapp, [str(a), str(b)])
    m.remove_rows([0])
    assert m.rowCount() == 1
    m.clear()
    assert m.rowCount() == 0


def test_every_stage_has_a_rule_and_a_text(qapp):
    from gui import i18n, queue_model

    assert set(queue_model._STAGE_RULES) == set(Stage)
    for lang in i18n.LANGUAGES:
        for stage in Stage:
            assert i18n.text_in(lang, f"status_{stage}") != f"status_{stage}"


def test_counted_columns_use_known_types():
    from gui import queue_model

    for labels in queue_model._COUNTED_COLUMNS.values():
        assert labels <= set(PLACEHOLDER_MAP)


def test_second_run_without_a_hit_resets_the_counts(qapp, tmp_path):
    a = tmp_path / "a.pdf"
    a.touch()
    m = _model(qapp, [str(a)])
    m.apply_event(FileEvent(str(a), Stage.PARTIAL, counts={"NAME": 2, "TAJ": 1}, error="x"))
    m.apply_event(FileEvent(str(a), Stage.DONE, counts={}))

    assert [m.data(m.index(0, col), Qt.DisplayRole) for col in range(2, 7)] == ["0"] * 5


def test_failed_row_explains_the_error(qapp, tmp_path):
    from gui import i18n

    a = tmp_path / "a.pdf"
    a.touch()
    m = _model(qapp, [str(a)])
    m.apply_event(FileEvent(str(a), Stage.FAILED, error="boom"))

    tip = m.data(m.index(0, 1), Qt.ToolTipRole)
    assert tip == i18n.t("failed_tooltip", detail="boom")


def test_good_file_is_green_only_in_the_status_column(qapp, tmp_path):
    a = tmp_path / "a.pdf"
    a.touch()
    m = _model(qapp, [str(a)])
    m.apply_event(FileEvent(str(a), Stage.DONE, counts={"NAME": 1}))

    assert m.data(m.index(0, 1), Qt.ForegroundRole) is not None
    assert m.data(m.index(0, 0), Qt.ForegroundRole) is None


def test_table_tooltip_names_every_state(qapp):
    from gui import i18n
    from gui.queue_model import table_tooltip

    for stage in Stage:
        assert i18n.t(f"status_{stage}").rstrip("…") in table_tooltip()
