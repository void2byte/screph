"""The archive of ``screph_storage``: one owner of the content after a stop at any point."""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tarfile
import threading
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

import screph_storage as storage
from screph_storage import __main__ as cli
from screph_storage import archive, engine, space, trash
from screph_storage.policy import StoragePolicy

NOW = 1_800_000_000.0
DAY = 86400.0
POLICY = StoragePolicy(tail_frames=2, runs_budget_gb=100.0, min_free_gb=0.0)
RUN = ".local/runs/old"


@pytest.fixture(autouse=True)
def machine(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "machine"))


def make_project(root, **area):
    root.mkdir(parents=True)
    (root / "screph-storage.json").write_text(json.dumps(dict(
        schema="screph.project-storage.v1", state_dir=".local/screph-storage",
        areas=[dict(dict(id="runs", kind="runs", path=".local/runs"), **area)],
        reference_texts=["docs/**/*.md"], pin_index="pins.jsonl")), encoding="utf-8")
    return storage.load_declaration(root)


@pytest.fixture
def project(tmp_path):
    return make_project(tmp_path / "bot", archive_after_days=60)


def run(project, name="old", age_days=100.0):
    folder = project.root / ".local/runs" / name
    (folder / "отчёты/пусто").mkdir(parents=True)
    (folder / "events.jsonl").write_bytes(b'{"event": "step"}\r\n' * 500)
    (folder / "отчёты/итог.json").write_text('{"ок": true}', encoding="utf-8")
    (folder / "empty.log").touch()
    (folder / "noise.bin").write_bytes(np.random.default_rng(1).bytes(3_000_000))
    for index, path in enumerate(sorted(path for path in folder.rglob("*") if path.is_file())):
        stamp = int((NOW - age_days * DAY) * 1e9) + index * 1_000_100
        os.utime(path, ns=(stamp, stamp))
    return folder


def small(project, name="old", age_days=100.0):
    folder = project.root / ".local/runs" / name
    (folder / "sub").mkdir(parents=True)
    for path in (folder / "events.jsonl", folder / "sub/result.json"):
        path.write_text(f"{name} {path.name}", encoding="utf-8")
        os.utime(path, (NOW - age_days * DAY,) * 2)
    return folder


def image(path, age_days=100.0):
    assert cv2.imwrite(str(path), np.full((40, 60, 3), 60, np.uint8))
    os.utime(path, (NOW - age_days * DAY, NOW - age_days * DAY))
    return path


def content(folder):
    return {path.relative_to(folder).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns) if path.is_file() else None
            for path in folder.rglob("*")}


def pack(project, folder, now=NOW, **values):
    batch = trash.TrashBatch(project, now)
    try:
        return archive.pack(project, folder, batch, now=now, **values)
    finally:
        batch.close()


def prune(project, now=NOW):
    return engine.prune(project, POLICY, now=now, data_dirs=(project.root / "none",), free_bytes=10**15)


def test_pack_and_restore_return_every_byte_and_time(project):
    folder = run(project)
    before = content(folder)
    saved = pack(project, folder, area_id="runs", describe=lambda: {"title": "Первый"})
    assert not folder.exists()
    assert saved == archive.records(project)[0] == archive.record(project, RUN)
    assert saved["state"] == "archived" and saved["data"] == {"title": "Первый"} and saved["files"] == 4
    assert saved["kinds"][".jsonl"] == [1, 9500] and saved["changed_at"] == pytest.approx(NOW - 100 * DAY, abs=1)
    assert saved["archive_bytes"] == archive.archive_path(project, RUN).stat().st_size
    assert dict(archive.read_files(project, RUN, ("events.jsonl",))) == {"events.jsonl": before["events.jsonl"][0]}
    assert archive.restore(project, RUN) == folder
    assert content(folder) == before
    assert not archive.records(project) and not archive.archive_path(project, RUN).exists()
    assert archive.restore(project, RUN) == folder  # somebody else has already returned it


class Dead(BaseException):
    """The process ended: from here on it changes nothing."""


CHANGES = [(os, "replace"), (os, "rename"), (os, "unlink"), (os, "fsync"), (shutil, "rmtree")]


def stopped(monkeypatch, action, step, after):
    """Run ``action`` and let its process die at change number ``step``; False when it ended before."""
    count = 0

    def guard(original):
        def changed(*args, **kwargs):
            nonlocal count
            count += 1
            if count < step or (count == step and after):
                result = original(*args, **kwargs)
                if count < step:
                    return result
            raise Dead
        return changed

    with monkeypatch.context() as patch:
        for owner, name in CHANGES:
            patch.setattr(owner, name, guard(getattr(owner, name)))
        try:
            action()
        except Dead:
            return True
    return False


def owned_files(project):
    """What the archive keeps, without the locks and the note that a person returned a folder."""
    return sorted(path.name for path in archive.archive_root(project).rglob("*")
                  if path.is_file() and path.suffix not in (".lock", ".returned"))


@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("operation", ["pack", "restore", "restore_trash"])
def test_a_stop_at_any_step_leaves_exactly_one_owner(tmp_path, monkeypatch, operation, after):
    step, owners = 0, set()
    while True:
        step += 1
        project = make_project(tmp_path / f"{step}")
        folder = small(project) if operation == "restore_trash" else run(project)
        before = content(folder)
        if operation == "pack":
            died = stopped(monkeypatch, lambda: pack(project, folder), step, after)
        else:
            pack(project, folder)
            died = stopped(monkeypatch, lambda: archive.restore(project, RUN) if operation == "restore"
                           else trash.restore(project), step, after)
        archive.settle(project)
        rows = archive.records(project)
        assert owned_files(project) == (["old.json", "old.tar.xz"] if rows else []), step
        assert folder.exists() != bool(rows), (step, rows)
        in_trash = list(trash.trash_root(project).rglob("events.jsonl"))
        assert bool(trash.recorded_bytes(project)) == bool(in_trash), step  # the trash knows all it holds
        owners.add("archive" if rows else "folder")
        if rows:
            assert rows[0]["state"] == "archived"
        assert archive.restore(project, RUN) == folder
        assert content(folder) == before, step
        assert not owned_files(project), step
        if not died:
            break
    assert step > 5 and owners == {"archive", "folder"}


@pytest.mark.parametrize("after", [False, True])
def test_a_stopped_deletion_can_be_repeated(tmp_path, monkeypatch, after):
    step, died = 0, True
    while died:
        step += 1
        project = make_project(tmp_path / f"{step}")
        folder = small(project)
        pack(project, folder)
        died = stopped(monkeypatch, lambda: archive.delete(project, RUN), step, after)
        archive.settle(project)
        assert not folder.exists()
        if archive.record(project, RUN) is not None:  # an unfinished deletion stays visible
            archive.delete(project, RUN)
        assert not owned_files(project) and not list(project.state_path.rglob("events.jsonl")), step
    assert step > 3


def record_file(project, relative=RUN):
    return archive.archive_root(project) / (relative + ".json")


def test_a_damaged_record_stops_neither_the_pass_nor_the_trash(project):
    folder = small(project)
    before = content(folder)
    prune(project)
    record_file(project).write_bytes(b"\0" * 200)
    small(project, "next")
    receipt = prune(project, NOW + 60)
    assert receipt["archived_folders"] == 1 and receipt["archive_settled"] == {"damaged": 1}
    for operation in (archive.restore, archive.delete):
        with pytest.raises(storage.ArchiveError) as error:
            operation(project, RUN)
        assert error.value.reason == "damaged"
    assert storage.restore_trash(project)["restored"] == 2
    assert content(folder) == before and not owned_files(project)


def test_an_unknown_record_is_not_changed(project):
    folder = small(project)
    pack(project, folder)
    text = record_file(project).read_text(encoding="utf-8").replace("archive.v1", "archive.v9")
    record_file(project).write_text(text, encoding="utf-8")
    assert prune(project, NOW + 11 * DAY)["archive_settled"] == {"version": 1}
    broken = []
    assert not archive.records(project, broken=lambda *row: broken.append(row))
    assert [path for path, _ in broken] == [RUN] and broken[0][1].startswith("version")
    assert storage.restore_trash(project)["conflicts"] == 1 and not folder.exists()
    assert record_file(project).read_text(encoding="utf-8") == text


@pytest.mark.parametrize("damage", ["changed", "gone"])
def test_the_trash_keeps_the_originals_of_a_bad_archive(project, damage):
    folder = small(project)
    before = content(folder)
    prune(project)
    path = archive.archive_path(project, RUN)
    if damage == "gone":
        path.unlink()
    else:
        data = bytearray(path.read_bytes())
        data[len(data) // 2] ^= 1
        path.write_bytes(data)
    batch = trash.batches(project)[0][0]
    receipt = prune(project, NOW + 11 * DAY)
    assert batch.is_dir() and not receipt["trash_purge"]["purged_batches"]
    assert [row["path"] for row in receipt["issues"]] == [RUN] and "archive" in receipt["issues"][0]["error"]
    assert not trash.purge(project, POLICY, only=batch.name)["purged_batches"]
    assert storage.restore_trash(project)["restored"] == 1
    assert content(folder) == before and not owned_files(project)


def test_a_batch_with_frames_and_their_run_comes_back_whole(tmp_path):
    project = make_project(tmp_path / "early", archive_after_days=10)
    folder = run(project, age_days=12)
    for index in range(4):
        image(folder / f"{index}.png", 12)
    before = content(folder)
    assert prune(project)["archived_folders"] == 1
    assert storage.restore_trash(project) == dict(restored=5, conflicts=0, missing=0)
    assert content(folder) == before and not owned_files(project)


def test_a_frame_does_not_return_into_an_archived_run(project):
    folder = small(project)
    frame = image(folder / "sub/a.png")
    batch = trash.TrashBatch(project, NOW)
    batch.put(frame, action="trash")
    batch.close()
    pack(project, folder, NOW + 60)
    assert storage.restore_trash(project, match="a.png") == dict(restored=0, conflicts=1, missing=0)
    assert not folder.exists() and archive.record(project, RUN)["state"] == "archived"
    assert storage.restore_trash(project) == dict(restored=2, conflicts=0, missing=0) and frame.exists()


def read_only(folder):
    path = folder / ".git/objects/aa"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"object")
    os.utime(path, (NOW - 100 * DAY,) * 2)
    path.chmod(0o444)
    return path


def test_read_only_files_leave_with_their_folder(project):
    read_only(small(project))
    prune(project)
    archive.delete(project, RUN)
    assert not owned_files(project) and not list(project.state_path.rglob("aa"))
    read_only(small(project, "other"))
    prune(project, NOW + 60)
    assert len(prune(project, NOW + 11 * DAY)["trash_purge"]["purged_batches"]) == 2
    assert not trash.batches(project)


@pytest.mark.skipif(os.name != "nt", reason="an open file can be deleted here")
def test_a_batch_in_use_keeps_its_manifest(project):
    small(project)
    prune(project)
    batch = trash.batches(project)[0][0]
    size = trash.recorded_bytes(project)
    with next(batch.rglob("events.jsonl")).open("rb"):
        receipt = prune(project, NOW + 11 * DAY)
        assert not receipt["trash_purge"]["purged_batches"] and receipt["issues"]
        assert trash.recorded_bytes(project) == size
    assert prune(project, NOW + 12 * DAY)["trash_purge"]["purged_batches"] == [batch.name]


@pytest.mark.parametrize("back", [lambda project: archive.restore(project, RUN), trash.restore])
def test_a_returned_run_gets_the_whole_period_again(project, back):
    folder = small(project)
    prune(project)
    back(project)
    note = archive.archive_root(project) / (RUN + ".returned")
    os.utime(note, (NOW, NOW))
    assert prune(project, NOW + 59 * DAY)["archived_folders"] == 0 and folder.exists()
    assert prune(project, NOW + 61 * DAY)["archived_folders"] == 1 and not note.exists()


def test_names_are_judged_alike_when_packed_and_returned(project, monkeypatch):
    """Linux allows a colon in a name, Windows does not: neither side may accept what the other refuses."""
    folder = small(project)
    pack(project, folder)
    path = archive.archive_path(project, RUN)
    listed = dict(folders=[], files=[["12:30.txt", 2, int(NOW * 1e9), hashlib.sha256(b"ok").hexdigest()]])
    with tarfile.open(path, "w:xz") as packed:
        for name, data in (("files/12:30.txt", b"ok"), ("contents.json", json.dumps(listed).encode())):
            member = tarfile.TarInfo(name)
            member.size = len(data)
            packed.addfile(member, io.BytesIO(data))
    if os.name == "nt":
        with pytest.raises(storage.ArchiveError) as error:
            archive.restore(project, RUN)
        assert error.value.reason == "damaged"
        monkeypatch.setattr(archive, "_FORBIDDEN", ())
        assert archive._checked("runs/12:30.txt") == "runs/12:30.txt"
    else:
        assert (archive.restore(project, RUN) / "12:30.txt").read_bytes() == b"ok"


@pytest.mark.parametrize("change", ["keep", "write"])
def test_a_run_needed_after_the_plan_stays(project, change):
    folder = small(project)
    planned = engine.preview(project, POLICY, now=NOW, data_dirs=(), free_bytes=10**15)
    assert [action.kind for action in planned.actions] == ["archive"]
    storage.keep(folder) if change == "keep" else (folder / "new.log").write_text("new")
    batch = trash.TrashBatch(project, NOW)
    counters = engine.execute(planned.actions, batch, POLICY, deadline=float("inf"))
    batch.close()
    assert counters["archived_folders"] == 0 and counters["issues"][0]["error"] == "needed"
    assert folder.exists() and not owned_files(project)


@pytest.mark.parametrize("record, archived, complete, state", [
    (True, False, True, "folder"), (False, True, False, "conflict"), (False, True, True, "folder")])
def test_the_folder_and_the_archive_are_compared_not_guessed(project, record, archived, complete, state):
    folder = small(project)
    pack(project, folder)
    if not record:
        record_file(project).unlink()
    if not archived:
        archive.archive_path(project, RUN).unlink()
    small(project)
    if not complete:
        (folder / "events.jsonl").unlink()
    assert archive.settle(project) == {state: 1}
    assert owned_files(project) == (["old.tar.xz"] if state == "conflict" else [])


@pytest.mark.skipif(os.name != "nt", reason="an open file can be deleted here")
def test_an_archive_somebody_reads_does_not_undo_a_return(project):
    folder = small(project)
    pack(project, folder)
    with archive.archive_path(project, RUN).open("rb"):
        assert archive.restore(project, RUN) == folder and folder.exists()
    archive.settle(project)
    assert not owned_files(project)
    pack(project, folder)
    with archive.archive_path(project, RUN).open("rb"), pytest.raises(storage.ArchiveError) as error:
        archive.delete(project, RUN)
    assert error.value.reason == "busy"
    archive.delete(project, RUN)
    assert not owned_files(project)


@pytest.mark.skipif(os.name != "nt", reason="Windows drops these endings from an ordinary path")
def test_names_windows_would_change_are_kept_apart(project):
    folder = small(project)
    root = "\\\\?\\" + str(folder)
    texts = {"a": b"BBBB", "a.": b"AAAA", "a ": b"CCCC", "nul": b"DDDD"}
    for name, text in texts.items():
        with open(os.path.join(root, name), "xb") as stream:
            stream.write(text)
    os.mkdir("\\\\?\\" + str(folder.with_name("dot.")))
    for name in texts:
        os.utime(os.path.join(root, name), (NOW - 100 * DAY,) * 2)
    receipt = prune(project)
    assert receipt["archived_folders"] == 1 and receipt["plan"]["skipped_folders"] == ["dot."], receipt["issues"]
    archive.restore(project, RUN)
    assert {name: open(os.path.join(root, name), "rb").read() for name in texts} == texts


def test_a_folder_in_work_elsewhere_is_busy_not_damaged(project):
    pack(project, small(project))
    saved = archive.record(project, RUN)
    record_file(project).write_text(json.dumps(dict(saved, state="restoring")), encoding="utf-8")
    with archive._exclusive(project, RUN):
        assert archive.settle(project) == {"busy": 1}
    assert archive.settle(project) == {"archived": 1}


def test_folder_that_changes_or_is_in_use_stays(project, monkeypatch):
    folder = run(project)
    write = archive._write

    def write_and_change(*args):
        result = write(*args)
        (folder / "events.jsonl").write_bytes(b"new line")
        return result

    monkeypatch.setattr(archive, "_write", write_and_change)
    with pytest.raises(storage.ArchiveError) as error:
        pack(project, folder)
    assert error.value.reason == "changed" and (folder / "events.jsonl").read_bytes() == b"new line"
    monkeypatch.setattr(archive, "_write", write)
    put = trash.TrashBatch.put

    def put_and_change(self, path, **kwargs):
        moved = put(self, path, **kwargs)
        (moved / "late.txt").write_text("late")
        return moved

    monkeypatch.setattr(trash.TrashBatch, "put", put_and_change)
    with pytest.raises(storage.ArchiveError) as error:
        pack(project, folder)
    assert error.value.reason == "changed" and (folder / "late.txt").read_text() == "late"
    monkeypatch.setattr(trash.TrashBatch, "put", put)
    if os.name == "nt":
        with (folder / "events.jsonl").open("ab"), pytest.raises(storage.ArchiveError) as error:
            pack(project, folder)
        assert error.value.reason == "busy"
    assert folder.exists() and not archive.records(project)
    assert not list(archive.archive_root(project).rglob("*.tar.xz*"))


def test_damaged_archive_and_foreign_folder_lose_nothing(project):
    folder = run(project)
    pack(project, folder)
    path = archive.archive_path(project, RUN)
    whole = path.read_bytes()
    path.write_bytes(whole[: len(whole) // 2])
    with pytest.raises(storage.ArchiveError) as error:
        archive.restore(project, RUN)
    assert error.value.reason == "damaged" and not folder.exists() and path.exists()
    path.write_bytes(whole)
    folder.mkdir()  # a writer that did not know about the archive
    (folder / "stray.json").write_text("{}")
    with pytest.raises(storage.ArchiveError) as error:
        archive.restore(project, RUN)
    assert error.value.reason == "conflict" and path.read_bytes() == whole and (folder / "stray.json").exists()
    assert archive.settle(project) == {"conflict": 1}


def test_link_inside_is_refused(project, tmp_path):
    folder = run(project)
    outside = tmp_path / "outside"
    outside.mkdir()
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(outside), str(folder / "link"))
    else:
        (folder / "link").symlink_to(outside)
    with pytest.raises(storage.ArchiveError) as error:
        pack(project, folder)
    assert error.value.reason == "link" and folder.exists()


def test_parallel_restores_return_the_folder_once(project):
    folder = run(project)
    before = content(folder)
    pack(project, folder)
    results = []
    threads = [threading.Thread(target=lambda: results.append(archive.restore(project, RUN))) for _ in range(4)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    assert results == [folder] * 4 and content(folder) == before


def test_pass_archives_old_runs_and_the_protection_stays(project):
    run(project, "old"), run(project, "recent", age_days=59)
    for name in ("cited", "kept", "pinned", "project"):
        run(project, name)
    (project.root / "docs").mkdir()
    (project.root / "docs/a.md").write_text("see `.local/runs/cited/events.jsonl`", encoding="utf-8")
    runs = project.root / ".local/runs"
    storage.keep(runs / "kept")
    image(runs / "pinned/a.png")
    (runs / "pinned/pins.jsonl").write_text(json.dumps(dict(path="a.png", pinned=True)))
    (runs / "project/autosave_session.json").write_text("{}")
    for path in (runs / "kept/KEEP", runs / "pinned/pins.jsonl", runs / "project/autosave_session.json"):
        os.utime(path, (NOW - 100 * DAY,) * 2)
    receipt = prune(project)
    assert receipt["status"] == "done" and receipt["archived_folders"] == 1, receipt
    assert [row["path"] for row in archive.records(project)] == [RUN]
    assert sorted(path.name for path in runs.iterdir()) == ["cited", "kept", "pinned", "project", "recent"]
    assert prune(project, NOW + 60)["archived_folders"] == 0


def test_archive_step_is_off_unless_declared(tmp_path):
    project = make_project(tmp_path / "plain")
    folder = run(project)
    assert prune(project)["archived_folders"] == 0 and folder.exists()
    for area in (dict(kind="scratch", archive_after_days=3), dict(kind="runs", archive_after_days=0),
                 dict(kind="runs", archive_after_days="3")):
        with pytest.raises(ValueError, match="archive_after_days"):
            make_project(tmp_path / str(len(list(tmp_path.iterdir()))), **area)


def test_remaining_frames_leave_with_the_run_and_expired_ones_do_not(tmp_path):
    project = make_project(tmp_path / "early", archive_after_days=10)
    folder = run(project, age_days=12)
    frames = [image(folder / f"{index}.png", 12) for index in range(4)]
    assert frames[0].exists()
    receipt = prune(project)
    assert (receipt["trashed_files"], receipt["compressed_files"], receipt["archived_folders"]) == (2, 2, 1)
    names = [name for name, _ in archive.read_files(project, RUN)]
    assert sorted(name for name in names if name[0].isdigit()) == ["2.jpg", "3.jpg"]
    # The same pass moved frames of this folder and then the folder itself: both are in the trash.
    assert trash.discard(project, RUN) > 3_000_000
    assert trash.recorded_bytes(project) == 0


def test_frame_with_a_russian_path_is_compressed(project):
    folder = project.root / ".local/runs/запуск"
    folder.mkdir(parents=True)
    path = folder / "кадр.png"
    path.write_bytes(cv2.imencode(".png", np.full((40, 60, 3), 60, np.uint8))[1].tobytes())
    batch = trash.TrashBatch(project, NOW)
    assert engine.compress_frame(path, 90, batch)[0] is None
    batch.close()
    assert not path.exists() and path.with_suffix(".jpg").stat().st_size > 0


def test_trash_returns_the_original_only_for_its_own_archive(project):
    folder = run(project)
    before = content(folder)
    prune(project)
    assert storage.restore_trash(project)["restored"] == 1
    assert content(folder) == before and not archive.records(project)
    pack(project, folder, NOW + 50)
    archive.restore(project, RUN)
    (folder / "events.jsonl").write_bytes(b"continued")
    pack(project, folder, NOW + 100)
    _, first, second = (path.name for path, _ in trash.batches(project))
    assert storage.restore_trash(project, batch=first)["conflicts"] == 1
    assert dict(archive.read_files(project, RUN))["events.jsonl"] == b"continued"
    assert storage.restore_trash(project, batch=second)["restored"] == 1


def test_only_the_explicit_command_deletes_an_archive(project, capsys):
    folder = run(project)
    prune(project)
    batch = trash.batches(project)[0][0]
    prune(project, NOW + 4000 * DAY)  # the trash is emptied, the archive stays
    assert not batch.exists() and len(archive.records(project)) == 1
    assert cli.main(["archive", str(project.root)]) == 0
    assert json.loads(capsys.readouterr().out)[0]["path"] == RUN
    assert cli.main(["unarchive", str(project.root), RUN]) == 0 and folder.exists()
    pack(project, folder)
    assert cli.main(["delete-archive", str(project.root), RUN]) == 0
    assert not archive.records(project) and not folder.exists()
    assert not list(project.state_path.rglob("events.jsonl"))
    with pytest.raises(SystemExit, match="missing"):
        cli.main(["delete-archive", str(project.root), RUN])


@pytest.mark.parametrize("relative", ["../x", "/x", "C:/x", "a\\..\\b", ""])
def test_paths_stay_below_the_project(project, relative):
    with pytest.raises(ValueError):
        archive.restore(project, relative)


# The machine's space estimate.

def usage(monkeypatch, free):
    calls = []

    def disk_usage(path):
        calls.append(path)
        return SimpleNamespace(free=free, total=0, used=0)

    monkeypatch.setattr(space.shutil, "disk_usage", disk_usage)
    return calls


def test_estimate_is_asked_once_an_hour_and_shared(project, monkeypatch):
    calls = usage(monkeypatch, 5)
    monkeypatch.setattr(os, "scandir", lambda *_: pytest.fail("the estimate walks files"))
    monkeypatch.setattr(os, "walk", lambda *_: pytest.fail("the estimate walks files"))
    first = space.estimate(project, now=NOW)
    assert first.free_bytes == 5 and first.live_bytes is None and first.checked_at == NOW
    # The same process or any other: the answer comes from the file.
    assert space.estimate(project, now=NOW + 3599) == first and len(calls) == 1
    assert space.estimate(project, now=NOW + 3600).checked_at == NOW + 3600 and len(calls) == 2
    assert space.saved(project).checked_at == NOW + 3600
    assert space.estimate(project, now=NOW).checked_at == NOW and len(calls) == 3  # a time ahead of the clock


def test_pass_and_packing_refresh_the_estimate(project, tmp_path, monkeypatch):
    calls = usage(monkeypatch, 7)
    folder = run(project)
    size = sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())
    prune(project)
    after = space.estimate(project, now=NOW + 60)
    assert after.free_bytes == 7 and after.project_trash_bytes == size
    assert after.archive_bytes == archive.archived_bytes(project) > 0
    asked = len(calls)
    archive.restore(project, RUN)
    restored = space.estimate(project, now=NOW + 60)
    assert restored.archive_bytes < 1000 and len(calls) == asked  # the record itself is not counted back
    other = make_project(tmp_path / "other")
    space.report(other, archive=1, trash=1000, now=NOW)
    assert space.estimate(project, now=NOW + 60).trash_bytes == size + 1000


def test_two_processes_neither_ask_twice_nor_lose_a_row(project, tmp_path, monkeypatch):
    calls = usage(monkeypatch, 5)
    others = [make_project(tmp_path / f"p{index}") for index in range(6)]
    barrier = threading.Barrier(12)

    def work(index):
        barrier.wait()
        if index % 2:
            space.report(others[index // 2], archive=1, trash=10, now=NOW)
        else:
            space.estimate(project, now=NOW)

    threads = [threading.Thread(target=work, args=(index,)) for index in range(12)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    assert sum(Path(path) == project.root for path in calls) == 1
    assert space.estimate(project, now=NOW).trash_bytes == 60


def test_emptying_and_restoring_the_trash_changes_the_estimate(project):
    small(project)
    prune(project)
    batch = trash.batches(project)[0][0].name
    assert space.saved(project).trash_bytes > 0
    trash.purge(project, POLICY, only=batch)
    assert space.saved(project).trash_bytes == 0 and space.saved(project).archive_bytes > 0
    archive.delete(project, RUN)
    small(project)
    prune(project, NOW + 60)
    trash.restore(project)
    assert space.saved(project).trash_bytes == 0 and space.saved(project).archive_bytes == 0


def test_trash_of_a_removed_project_leaves_the_estimate(project, tmp_path, monkeypatch):
    usage(monkeypatch, 5)
    removed = make_project(tmp_path / "removed")
    space.report(removed, archive=1, trash=1000, now=NOW)
    assert space.estimate(project, now=NOW).trash_bytes == 1000
    shutil.rmtree(removed.root)
    assert space.estimate(project, now=NOW + 3600).trash_bytes == 0
    assert space.saved(project).trash_bytes == 0
    assert len(json.loads(space.space_file_path().read_text(encoding="utf-8"))["projects"]) == 1


def test_broken_estimate_file_is_written_anew(project, monkeypatch):
    usage(monkeypatch, 5)
    space.space_file_path().parent.mkdir(parents=True)
    space.space_file_path().write_text("{broken", encoding="utf-8")
    assert space.estimate(project, now=NOW).free_bytes == 5
