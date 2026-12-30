"""Polling a live run must release the WAL snapshot without losing changes."""

from contextlib import closing
from pathlib import Path
import re
from shutil import copyfile
import sqlite3

import pytest

from runtime.program import history
from runtime.program.history import ActivityReader, HistoryError, HistoryView, RunHistory


def test_last_writer_checkpoints_while_the_map_is_idle(tmp_path):
    path = tmp_path / "run.db"
    with ActivityReader(path) as reader:
        with RunHistory(path, run_id="run", versions={"io": 1}) as writer:
            writer.append("a", "s", "begin")
            assert reader.read()["seq"] == 1
            writer.append("a", "s", "receipt")
        assert reader.read()["seq"] == 2
    # Inspect the main file in isolation after both connections have closed.
    copy = copyfile(path, tmp_path / "copy.db")
    assert HistoryView.open(copy).events()["head"] == 2


def test_checkpoint_blocked_by_older_snapshot_preserves_wal_and_warns(tmp_path, caplog):
    path = tmp_path / "run.db"
    with closing(sqlite3.connect(":memory:")) as backup:
        with RunHistory(path, run_id="run", versions={"io": 1}) as writer:
            writer.append("a", "s", "begin")
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as old:
                old.execute("BEGIN")
                assert old.execute("SELECT max(seq) FROM events").fetchone() == (1,)
                writer.append("a", "s", "receipt")
                writer.close()
                assert writer.closed and "still requires its WAL" in caplog.text
                assert old.execute("SELECT max(seq) FROM events").fetchone() == (1,)
                old.rollback()
                old.backup(backup)
        assert backup.execute("SELECT max(seq) FROM events").fetchone() == (2,)


def test_step_pages_match_global_latest_events_across_long_waits(tmp_path):
    path = tmp_path / "run.db"
    with RunHistory(path, run_id="run", versions={"io": 1}):
        pass
    steps = [str(i) for i in range(120)] + ["wait"] * 2300 + ["0", "after", "1"]
    with closing(sqlite3.connect(path)) as db, db:
        db.executemany("INSERT INTO events(step, session, phase, data) VALUES (?, 's', 'begin', '{}')",
                       ((step,) for step in steps))
    expected = {step: seq for seq, step in enumerate(steps, 1)}
    with ActivityReader(path) as reader:
        before, seen = None, []
        while True:
            page = reader.read(before=before, limit=17)
            seen.extend((s["step_id"], s["seq"]) for s in page["steps"])
            before = page["older"]
            if before is None:
                break
            assert before == seen[-1][1] and len(seen) < len(expected)
        assert seen == sorted(expected.items(), key=lambda item: -item[1])
        assert reader.read(before=1)["steps"] == []
        assert reader.read(before=0)["steps"] == []
        wait = reader.read(step_id="wait")
        assert wait["omitted"] == 2200
        assert [e["seq"] for e in wait["events"]] == [*range(121, 171), *range(2371, 2421)]


def test_idle_polls_reuse_one_read_only_connection_without_aggregates(tmp_path, monkeypatch):
    path = tmp_path / "run.db"
    with RunHistory(path, run_id="run", versions={"io": 1}) as writer:
        writer.append("step", "session", "begin")
        view = HistoryView.open(path)
        connect, connections, statements = sqlite3.connect, [], []

        def track(filename, **kwargs):
            assert kwargs["uri"] and "mode=ro" in filename
            db = connect(filename, **kwargs)
            connections.append(db)
            db.set_trace_callback(statements.append)
            return db

        monkeypatch.setattr(sqlite3, "connect", track)
        with ActivityReader(view) as reader:
            page = reader.read()
            assert page["seq"] == 1
            statements.clear()
            assert reader.read() is None
            assert reader.read() is None
            assert not any(re.search(r"\b(count|min|max)\s*\(|\bgroup\s+by\b", sql, re.I) for sql in statements)
            assert reader.read(refresh=True) == page
            db, = connections
            assert not db.in_transaction
        with pytest.raises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")
        with pytest.raises(HistoryError, match="history.reader_stopped"):
            reader.read()


def test_unchanged_run_still_serves_a_new_selection(tmp_path):
    path = tmp_path / "run.db"
    with RunHistory(path, run_id="run", versions={"io": 1}) as writer:
        writer.append("a", "session", "begin")
        writer.append("b", "session", "begin")
    with ActivityReader(path) as reader:
        assert reader.read()["events"][0]["step_id"] == "b"
        assert reader.read(step_id="a")["events"][0]["step_id"] == "a"
        page = reader.read(step_id="a", limit=1)
        assert page["older"] == 2
        older = reader.read(step_id="a", limit=1, before=page["older"])
        assert [step["step_id"] for step in older["steps"]] == ["a"]
        assert reader.read(step_id="a", limit=1, before=page["older"]) is None


@pytest.mark.parametrize(("change", "error"), [
    ("DELETE FROM events WHERE seq=2", "history.sequence_gap"),
    ("UPDATE run SET run_id='other'", "history.run_changed"),
])
def test_same_head_does_not_hide_a_broken_run(tmp_path, change, error):
    path = tmp_path / "run.db"
    with RunHistory(path, run_id="run", versions={"io": 1}) as writer:
        for phase in ("begin", "intent", "receipt"):
            writer.append("step", "session", phase)
        with ActivityReader(path) as reader:
            assert reader.read()["seq"] == 3
            assert reader.read() is None
            with closing(sqlite3.connect(path)) as db, db:
                db.execute(change)
                assert db.execute("SELECT max(seq) FROM events").fetchone() == (3,)
            with pytest.raises(HistoryError, match=error):
                reader.read()


def test_bound_view_rejects_replacement_before_first_poll(tmp_path):
    path, other = tmp_path / "run.db", tmp_path / "other.db"
    for file in (path, other):
        with RunHistory(file, run_id="run", versions={"io": 1}):
            pass
    view = HistoryView.open(path)
    other.replace(path)
    with pytest.raises(HistoryError, match="history.run_changed"):
        with ActivityReader(view) as reader:
            reader.read()


def test_idle_reader_rejects_replacement_even_with_same_run_and_head(tmp_path, monkeypatch):
    path, other = tmp_path / "run.db", tmp_path / "other.db"
    for file in (path, other):
        with RunHistory(file, run_id="run", versions={"io": 1}) as writer:
            writer.append("step", "session", "begin")
    with ActivityReader(path) as reader:
        assert reader.read()["seq"] == 1
        try:
            other.replace(path)
        except PermissionError:
            # Windows locks the open database. Report the other file's real identity.
            stat = Path.stat
            monkeypatch.setattr(Path, "stat", lambda p, **kw: stat(other if p == path else p, **kw))
        with pytest.raises(HistoryError, match="history.run_changed"):
            reader.read()


def test_writer_can_truncate_wal_between_polls(tmp_path):
    path = tmp_path / "run.db"
    with RunHistory(path, run_id="run", versions={"io": 1}) as writer:
        writer.append("step", "session", "begin")
        with ActivityReader(path) as reader, closing(sqlite3.connect(path, timeout=0)) as db:
            assert reader.read()["seq"] == 1
            assert reader.read() is None
            writer.append("step", "session", "intent")
            assert db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() == (0, 0, 0)
            assert reader.read()["seq"] == 2


def test_commit_during_page_appears_only_on_next_poll(tmp_path, monkeypatch):
    path = tmp_path / "run.db"
    with RunHistory(path, run_id="run", versions={"io": 1}) as writer:
        writer.append("step", "session", "begin")
        summarize = history._summary

        def commit_during_summary(event):
            monkeypatch.setattr(history, "_summary", summarize)
            writer.append("step", "session", "intent")
            return summarize(event)

        with ActivityReader(path) as reader:
            monkeypatch.setattr(history, "_summary", commit_during_summary)
            first = reader.read()
            assert first["seq"] == first["steps"][0]["seq"] == 1
            assert [row["seq"] for row in first["events"]] == [1]
            second = reader.read()
            assert second["seq"] == second["steps"][0]["seq"] == 2
            assert [row["seq"] for row in second["events"]] == [1, 2]
            assert reader.read() is None
