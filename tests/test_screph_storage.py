import json
import os
import stat
import subprocess
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

import screph_storage as storage
from screph_storage import engine, locks, planner, space, trash, walk
from screph_storage.policy import StoragePolicy, StorageSettings, load_settings, save_settings

NOW = 1_800_000_000.0
DAY = 86400.0
POLICY = StoragePolicy(tail_frames=2, runs_budget_gb=100.0, min_free_gb=0.0)
DECLARATION = dict(
    schema="screph.project-storage.v1", state_dir=".local/screph-storage",
    areas=[dict(id="runs", kind="runs", path=".local/runs"),
           dict(id="scratch", kind="scratch", path=".local", skip=["runs", "markup-snapshots"],
                skip_name_contains=["backup"], skip_folders_named_in=["*.py"])],
    reference_texts=["docs/**/*.md"], reference_json=["cv", ".local"], pin_index="diagnostic-frames.jsonl")


def frame(path, age_days, value=60):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = np.full((40, 60, 3), value, np.uint8)
    cv2.putText(image, "HUD", (3, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (230, 240, 250), 2)
    assert cv2.imwrite(str(path), image)
    path.with_suffix(".json").write_text("{}", encoding="utf-8")
    stamp = NOW - age_days * DAY
    os.utime(path, (stamp, stamp))
    os.utime(path.with_suffix(".json"), (stamp, stamp))
    return path


@pytest.fixture(autouse=True)
def machine(tmp_path, monkeypatch):
    """A pass reports to the estimate shared by the machine: never to the real one."""
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "machine"))


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "projects" / "bot"
    root.mkdir(parents=True)
    (root / "screph-storage.json").write_text(json.dumps(DECLARATION), encoding="utf-8")
    return root


def declared(root):
    return storage.load_declaration(root)


def run(root, name, ages):
    folder = root / ".local/runs" / name
    return [frame(folder / f"{index:03d}-{phase}.png", age) for index, (phase, age) in enumerate(ages)]


def actions(root, data_dir=None, **changes):
    policy = StoragePolicy(**(POLICY.to_dict() | changes))
    result = engine.preview(declared(root), policy, now=NOW, data_dirs=(data_dir or root.parent / "none",),
                            use_cache=False)
    return {action.path.relative_to(root / ".local").as_posix(): (action.kind, action.reason)
            for action in result.actions}


def prune(root, now=NOW):
    return engine.prune(declared(root), POLICY, now=now, data_dirs=(root.parent / "none",), free_bytes=10**15)


def test_tiers_by_run_age(project):
    run(project, "fresh", [("a", 0.5), ("b", 0.4)])
    run(project, "week", [("a", 3), ("b", 2.9)])
    run(project, "month", [("a", 12), ("state-unknown", 11.9), ("c", 11.8), ("d", 11.7), ("e", 11.6)])
    run(project, "old", [("a", 40)])
    planned = actions(project)
    assert not any(path.startswith("runs/fresh/") for path in planned)
    assert planned["runs/week/000-a.png"] == ("compress", "aged")
    assert planned["runs/month/000-a.png"] == ("trash", "tail")
    assert planned["runs/month/001-state-unknown.png"] == ("compress", "aged")
    assert planned["runs/month/002-c.png"] == ("trash", "tail")
    assert planned["runs/month/004-e.png"] == ("compress", "aged")
    assert planned["runs/old/000-a.png"] == ("trash", "expired")


def test_compression_keeps_time_sidecar_pixels_and_original_in_trash(project):
    source = run(project, "week", [("a", 3)])[0]
    original = cv2.imread(str(source))
    stamp = source.stat().st_mtime
    receipt = prune(project)
    target = source.with_suffix(".jpg")
    assert receipt["status"] == "done" and receipt["compressed_files"] == 1
    assert not source.exists() and target.exists() and source.with_suffix(".json").exists()
    assert abs(target.stat().st_mtime - stamp) < 1
    assert cv2.matchTemplate(cv2.imread(str(target)), original, cv2.TM_CCOEFF_NORMED).max() > 0.99
    assert (project / ".local/screph-storage/trash" / receipt["trash_batch"] / ".local/runs/week/000-a.png").exists()
    assert not actions(project)
    assert storage.restore_trash(declared(project))["restored"] == 1
    assert source.exists() and not target.exists()


def test_trash_waits_trash_days_and_low_disk_respects_minimum(project):
    run(project, "old", [("a", 40)])
    batch = prune(project)["trash_batch"]
    root = project / ".local/screph-storage/trash" / batch
    assert (root / ".local/runs/old/000-a.png").exists()
    assert trash.purge(declared(project), POLICY, now=NOW + 9 * DAY, free_bytes=10**15)["purged_batches"] == []
    pressed = StoragePolicy(**(POLICY.to_dict() | dict(min_free_gb=1.0)))
    assert trash.purge(declared(project), pressed, now=NOW + 1 * DAY, free_bytes=0)["purged_batches"] == []
    assert trash.purge(declared(project), pressed, now=NOW + 2 * DAY + 1, free_bytes=0)["early"] == 1
    assert not root.exists()


def test_screph_projects_timelines_and_data_protect_frames(project, tmp_path):
    run(project, "timeline-file", [("a", 3), ("b", 3)])
    run(project, "timeline-folder", [("a", 40), ("b", 40)])
    run(project, "template-source", [("a", 40), ("b", 40)])
    run(project, "session", [("a", 40)])
    run(project, "other-instance", [("a", 40)])
    data_dir = tmp_path / "ScrephData"
    canonical = data_dir / "projects/markup/SCREPH_SOURCE_PROJECT"
    canonical.mkdir(parents=True)
    runs = str(project / ".local/runs")
    (canonical / "Bot.timeline-state.json").write_text(json.dumps(dict(json_role="capture_timeline_state", sources=[
        dict(kind="image_file", path=runs + "\\timeline-file\\000-a.png"),
        dict(kind="image_folder", path=runs + "\\timeline-folder", recursive=True)])), encoding="utf-8")
    (data_dir / "autosave").mkdir()
    (data_dir / "autosave/autosave_session.json").write_text(json.dumps(dict(
        frames=[runs + "/session/000-a.png"])), encoding="utf-8")
    (tmp_path / "ScrephData-markup-old").mkdir()
    (tmp_path / "ScrephData-markup-old/artifacts.json").write_text(json.dumps(dict(
        ref=runs + "/other-instance/000-a.png")), encoding="utf-8")
    (project / "cv").mkdir()
    (project / "cv/templates.json").write_text(json.dumps(dict(source=".local/runs/template-source/001-b.png")),
                                               encoding="utf-8")
    planned = actions(project, data_dir=data_dir)
    assert "runs/timeline-file/000-a.png" not in planned
    assert planned["runs/timeline-file/001-b.png"] == ("compress", "aged")
    assert not any(path.startswith("runs/timeline-folder/") for path in planned)
    assert "runs/template-source/001-b.png" not in planned
    assert planned["runs/template-source/000-a.png"] == ("trash", "expired")
    assert "runs/session/000-a.png" not in planned
    assert "runs/other-instance/000-a.png" not in planned


def test_nested_project_paths_cite_this_project(project):
    run(project, "nested", [("a", 40)])
    (project / ".local/notes").mkdir(parents=True)
    (project / ".local/notes/n.json").write_text(json.dumps(dict(
        path="C:/x/.local/tests/y/.local/runs/nested/000-a.png")), encoding="utf-8")
    assert "runs/nested/000-a.png" not in actions(project)


def test_keep_pins_docs_and_globs(project):
    kept = run(project, "kept", [("a", 40)])
    run(project, "pinned", [("a", 40), ("b", 40)])
    pin_index = project / ".local/runs/pinned/diagnostic-frames.jsonl"
    pin_index.write_text(
        json.dumps(dict(path="000-a.png")) + "\n" + json.dumps(dict(path="000-a.png", pinned=True)) + "\n",
        encoding="utf-8")
    os.utime(pin_index, (NOW - 40 * DAY, NOW - 40 * DAY))
    run(project, "cited", [("a", 40), ("b", 40)])
    run(project, "probe-20261202-154012", [("a", 40)])
    run(project, "everything", [("a", 40)])
    storage.keep(kept[0].parent, "evidence")
    (project / "docs").mkdir()
    (project / "docs/NOTE.md").write_text(
        "Original `.local/runs/cited/001-b.png`; frames `.local/runs/probe-20261202-154*`; "
        "all runs `.local/runs/*` and `.local/runs/<scenario>-<time>/`.", encoding="utf-8")
    planned = actions(project)
    assert "runs/kept/000-a.png" not in planned
    assert "runs/pinned/000-a.png" not in planned and planned["runs/pinned/001-b.png"][0] == "trash"
    assert "runs/cited/001-b.png" not in planned and planned["runs/cited/000-a.png"][0] == "trash"
    assert "runs/probe-20261202-154012/000-a.png" not in planned
    assert planned["runs/everything/000-a.png"][0] == "trash"


def test_scratch_rules(project):
    frame(project / ".local/codex-old/a.png", 20)
    frame(project / ".local/codex-old/b.png", 3)
    frame(project / ".local/press-parameters/a.png", 20)
    frame(project / ".local/markup-snapshots/a.png", 20)
    frame(project / ".local/markup-backup-1/a.png", 20)
    frame(project / ".local/scratch-project/frames/a.png", 20)
    (project / ".local/scratch-project/p.timeline-state.json").write_text("{}", encoding="utf-8")
    frame(project / ".local/wt/workspaces/a.png", 20)
    (project / ".local/wt/.git").write_text("gitdir: elsewhere", encoding="utf-8")
    (project / "bot").mkdir()
    (project / "bot/state.py").write_text("ROOT / '.local' / 'press-parameters'\n", encoding="utf-8")
    assert actions(project) == {"codex-old/a.png": ("trash", "old")}


def test_unreadable_source_stops_everything(project):
    run(project, "old", [("a", 40)])
    references = storage.References()
    references.unreadable.append("x.json")
    result = planner.plan(declared(project), POLICY, references, now=NOW)
    assert result.actions == [] and not result.complete


def test_source_with_unreadable_metadata_stops_everything(project, monkeypatch):
    run(project, "old", [("a", 40)])
    (project / "cv").mkdir()
    (project / "cv/templates.json").write_text("{}", encoding="utf-8")
    assert actions(project)

    class Denied:
        def __init__(self, entry):
            self.name, self.path = entry.name, entry.path

        def stat(self, *, follow_symlinks=True):
            raise PermissionError(self.path)

    def scandir(folder):
        return [Denied(entry) if entry.name == "templates.json" else entry for entry in os.scandir(folder)]

    monkeypatch.setattr(walk, "os", SimpleNamespace(scandir=scandir, lstat=os.lstat, path=os.path))
    result = engine.preview(declared(project), POLICY, now=NOW, data_dirs=(), use_cache=False)
    assert result.actions == [] and not result.complete


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
def test_junctions_are_never_followed(project):
    real = frame(project / "workspaces/markup/a.png", 30)
    (project / ".local/codex-copy").mkdir(parents=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(project / ".local/codex-copy/workspaces"),
                    str(project / "workspaces")], check=True, capture_output=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(project / ".local/linked"), str(project / "workspaces")],
                   check=True, capture_output=True)
    prune(project)
    assert real.exists()


def test_budget_drops_oldest_runs_but_not_active(project):
    run(project, "older", [("a", 0.9), ("b", 0.9)])
    run(project, "newer", [("a", 0.5)])
    run(project, "active", [("a", 0.01)])
    size = (project / ".local/runs/older/000-a.png").stat().st_size
    assert actions(project, runs_budget_gb=2.5 * size / 2**30) == {
        "runs/older/000-a.png": ("trash", "budget"), "runs/older/001-b.png": ("trash", "budget")}
    planned = actions(project, runs_budget_gb=0)
    assert "runs/active/000-a.png" not in planned and planned["runs/newer/000-a.png"][0] == "trash"


def grouped_runs(project):
    declaration = project / "screph-storage.json"
    payload = json.loads(declaration.read_text(encoding="utf-8"))
    payload["areas"][0]["run_groups"] = ["host"]
    declaration.write_text(json.dumps(payload), encoding="utf-8")


def test_grouped_host_runs_age_independently_and_preserve_json_references(project):
    grouped_runs(project)
    run(project, "legacy-old", [("a", 40)])
    run(project, "host/node-a/old", [("a", 40)])
    run(project, "host/node-a/active", [("a", 0.01)])
    run(project, "host/node-b/old", [("a", 40), ("b", 40)])
    (project / "docs").mkdir()
    (project / "docs/NOTE.md").write_text(
        "Reports use .local/runs/host/<node>/<run_id>/ and .local/runs/host.", encoding="utf-8")
    (project / "cv").mkdir()
    (project / "cv/source.json").write_text(json.dumps(dict(
        source=".local/runs/host/node-b/old/001-b.png")), encoding="utf-8")

    assert actions(project) == {
        "runs/legacy-old/000-a.png": ("trash", "expired"),
        "runs/host/node-a/old/000-a.png": ("trash", "expired"),
        "runs/host/node-b/old/000-a.png": ("trash", "expired"),
    }

    (project / "cv/group.json").write_text(json.dumps(dict(
        source=".local/runs/host", recursive=True)), encoding="utf-8")
    assert actions(project) == {"runs/legacy-old/000-a.png": ("trash", "expired")}


def test_grouped_run_budget_respects_owner_keep_active_runs_and_group_keep(project):
    grouped_runs(project)
    run(project, "host/kept/old", [("a", 40)])
    run(project, "host/working/active", [("a", 0.01)])
    run(project, "host/working/idle", [("a", 0.5)])
    storage.keep(project / ".local/runs/host/kept", "owner evidence")

    assert actions(project, runs_budget_gb=0) == {
        "runs/host/working/idle/000-a.png": ("trash", "budget")}
    storage.keep(project / ".local/runs/host", "group evidence")
    assert not actions(project, runs_budget_gb=0)


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
def test_grouped_run_owner_junction_is_never_followed(project):
    grouped_runs(project)
    original = frame(project / "workspaces/other-node/old/a.png", 40)
    group = project / ".local/runs/host"
    group.mkdir(parents=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(group / "linked-owner"),
                    str(original.parent.parent)], check=True, capture_output=True)
    assert not actions(project)
    prune(project)
    assert original.exists()


def test_reference_cache_is_reused_and_refreshed(project, tmp_path):
    run(project, "cached", [("a", 40)])
    source = project / "cv/x.json"
    source.parent.mkdir()
    source.write_text(json.dumps(dict(p=".local/runs/cached/000-a.png")), encoding="utf-8")
    first = storage.scan_references(declared(project), data_dirs=(tmp_path / "none",))
    assert first.cites(".local/runs/cached/000-a.png")
    source.write_text(json.dumps(dict(p="nothing")), encoding="utf-8")
    os.utime(source, ns=(1, 1))
    second = storage.scan_references(declared(project), data_dirs=(tmp_path / "none",))
    assert not second.cites(".local/runs/cached/000-a.png")


def test_settings_round_trip_and_validation(tmp_path):
    path = tmp_path / "settings.json"
    assert load_settings(path) == StorageSettings()
    saved = save_settings(StorageSettings(policy=StoragePolicy(scratch_days=3)).with_project(tmp_path, False), path)
    loaded = load_settings(path)
    assert loaded.revision == saved.revision == 1 and loaded.policy.scratch_days == 3
    assert not loaded.project_enabled(tmp_path) and loaded.with_project(tmp_path, True).project_enabled(tmp_path)
    with pytest.raises(ValueError):
        StoragePolicy.from_mapping(dict(unknown=1))
    with pytest.raises(ValueError):
        StoragePolicy(jpeg_quality=20)
    with pytest.raises(ValueError):
        StoragePolicy(trash_min_days=11)


def test_declaration_validation(tmp_path):
    assert storage.load_declaration(tmp_path) is None
    (tmp_path / "screph-storage.json").write_text(json.dumps(dict(
        schema="screph.project-storage.v1", areas=[dict(id="x", kind="runs", path="../outside")])), encoding="utf-8")
    with pytest.raises(ValueError):
        storage.load_declaration(tmp_path)


def test_due_spawn_switches_and_lock(project, tmp_path):
    project_storage = declared(project)
    assert engine.due(project_storage, POLICY, now=NOW)
    assert engine.spawn_if_due(project, settings=StorageSettings(auto_cleanup=False)) is None
    assert engine.spawn_if_due(project, settings=StorageSettings().with_project(project, False)) is None
    prune(project)
    assert not engine.due(project_storage, POLICY)
    stream = locks.try_lock(project_storage.state_path / "lock")
    try:
        assert prune(project)["status"] == "busy"
    finally:
        stream.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows creation flags")
def test_spawned_pass_opens_no_console_window(project, monkeypatch):
    declared(project)
    started = []
    monkeypatch.setattr(engine.subprocess, "Popen", lambda *args, **kwargs: started.append(kwargs) or
                        type("Process", (), {"pid": 4242})())
    assert engine.spawn_if_due(project, settings=StorageSettings()) == 4242
    flags = started[0]["creationflags"]
    assert flags & subprocess.CREATE_NO_WINDOW and not flags & subprocess.DETACHED_PROCESS
    assert flags & subprocess.BELOW_NORMAL_PRIORITY_CLASS


def test_data_privacy_center_counts_project_storage(project, monkeypatch, tmp_path):
    from data_privacy_center.contracts import InventoryRequest
    from data_privacy_center.providers.project_storage import build_project_storage_data_provider

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    run(project, "old", [("a", 40)])
    provider = build_project_storage_data_provider(extra_roots=(project.parent,))
    snapshots = {snapshot.area_id: snapshot for snapshot in provider.inventory(InventoryRequest())}
    assert snapshots["project.storage.frames"].file_count >= 2
    assert {row.area_id: row.cleanup_capability.value for row in provider.descriptors()} == {
        "project.storage.frames": "inventory_only", "project.storage.archive": "inventory_only",
        "project.storage.trash": "manual_cleanup"}


@pytest.fixture
def trash_service(project, tmp_path, monkeypatch):
    """The data center over the trash of a declared project, of one only the estimate knows and of dialogues."""
    from ai_agent.chat import workspace_store
    from ai_agent.chat.session_storage import dialogue_storage
    from data_privacy_center.providers.project_storage import build_project_storage_data_provider
    from data_privacy_center.registry import DataProviderRegistry
    from data_privacy_center.service import DataPrivacyService

    elsewhere = tmp_path / "launcher" / "farm"
    elsewhere.mkdir(parents=True)
    (elsewhere / "screph-storage.json").write_text((project / "screph-storage.json").read_text(encoding="utf-8"),
                                                   encoding="utf-8")
    sessions = tmp_path / "sessions"
    monkeypatch.setattr(workspace_store, "default_sessions_root", lambda: sessions)
    projects = [declared(project), declared(elsewhere), dialogue_storage(sessions)]
    for days, item in zip((9, 5, 0.5), projects):
        source = frame(item.root / "moved.png", 40)
        batch = trash.TrashBatch(item, time.time() - days * DAY)
        batch.put(source, action="trash")
        batch.close()
        space.report(item, archive=0, trash=trash.recorded_bytes(item))
    registry = DataProviderRegistry()
    registry.register(build_project_storage_data_provider(extra_roots=(project.parent,)))
    return DataPrivacyService(registry), projects


def trash_policy(**limits):
    from data_privacy_center.contracts import CleanupAction, RetentionPolicy

    return RetentionPolicy(policy_id="p", area_id="project.storage.trash", action=CleanupAction.DELETE,
                           minimum_retained_items=1, grace_period_hours=24, **limits)


def test_the_person_empties_the_trash_the_estimate_counts(trash_service):
    service, projects = trash_service
    total = space.saved(projects[0]).trash_bytes
    assert service.inventory().total_bytes >= total > 0
    plan = service.preview_cleanup("project.storage.trash", trash_policy(max_age_days=1))
    assert [item.title for item in plan.items] == ["farm", projects[0].root.name]  # newest first
    assert plan.candidate_count == 2 and all(item.byte_count and item.created_at for item in plan.items)
    assert all(trash.batches(item) for item in projects)  # a plan changes nothing
    receipt = service.execute_cleanup(plan)
    assert receipt.removed_count == 2 and not receipt.reason_codes
    assert [bool(trash.batches(item)) for item in projects] == [False, False, True]
    everything = service.preview_cleanup("project.storage.trash", trash_policy(max_age_days=0))
    assert service.execute_cleanup(everything).removed_count == 1
    assert not trash.batches(projects[2]) and space.saved(projects[0]).trash_bytes == 0


def test_trash_in_work_or_changed_after_the_plan_stays(trash_service):
    service, projects = trash_service
    assert [item.title for item in service.preview_cleanup(
        "project.storage.trash", trash_policy(max_items=2)).items] == [projects[0].root.name]
    plan = service.preview_cleanup("project.storage.trash", trash_policy(max_age_days=1))
    trash.restore(projects[1])
    with locks.try_lock(projects[0].state_path / "lock"):
        receipt = service.execute_cleanup(plan)
    assert receipt.removed_count == 0 and receipt.skipped_count == 2
    assert set(receipt.reason_codes) == {"storage_pass_running", "trash_batch_changed"}
    assert trash.batches(projects[0]) and (projects[1].root / "moved.png").is_file()


def test_archive_of_another_machines_local_is_cited_by_prefix_and_by_its_own_path(tmp_path):
    archive = tmp_path / "line-archive" / "20261204"
    (archive / "runs").mkdir(parents=True)
    (archive / "screph-storage.json").write_text(json.dumps(dict(
        schema="screph.project-storage.v1", citation_prefix=".local",
        areas=[dict(id="runs", kind="runs", path="runs"),
               dict(id="scratch", kind="scratch", path=".", skip=["runs"])],
        reference_json=["."])), encoding="utf-8")
    for name in ("receipt-cited", "doc-cited", "free"):
        frame(archive / "runs" / name / "000-a.png", 40)
    frame(archive / "dataset/a.png", 40)
    frame(archive / "notes/old.png", 40)
    (archive / "agent-mcp").mkdir()
    (archive / "agent-mcp/receipt.json").write_text(json.dumps(dict(
        frame="C:\\Users\\someone\\line\\.local\\runs\\receipt-cited\\000-a.png")), encoding="utf-8")
    data_dir = tmp_path / "ScrephData"
    data_dir.mkdir()
    (data_dir / "note.json").write_text(json.dumps(dict(
        doc="%LOCALAPPDATA%\\Screph\\line-archive\\20261204\\runs\\doc-cited",
        set=str(archive / "dataset"))), encoding="utf-8")
    project = storage.load_declaration(archive)
    assert project.citation_anchors() == ((".local", True), ("line-archive/20261204", True))
    result = engine.preview(project, POLICY, now=NOW, data_dirs=(data_dir,), use_cache=False)
    planned = {action.path.relative_to(archive).as_posix(): action.kind for action in result.actions}
    assert planned == {"runs/free/000-a.png": "trash", "notes/old.png": "trash"}
    # Nothing is planned inside the state folder or through the runs area of the scratch walk.
    receipt = engine.prune(project, POLICY, now=NOW, data_dirs=(data_dir,), free_bytes=10**15)
    assert receipt["trashed_files"] == 2
    assert (archive / ".screph-storage/trash" / receipt["trash_batch"] / "runs/free/000-a.png").exists()


def test_reference_cache_is_rebuilt_when_the_anchors_change(project, tmp_path):
    run(project, "cited", [("a", 40)])
    source = project / "cv/x.json"
    source.parent.mkdir()
    source.write_text(json.dumps(dict(p="projects/bot/.local/runs/cited/000-a.png")), encoding="utf-8")
    declaration = declared(project)
    cache = project / ".local/screph-storage/reference-cache.sqlite3"
    from screph_storage.references import _Cache
    stale = _Cache(cache, "old anchors")
    stale.put(os.path.normcase(str(source)), source.stat().st_size, source.stat().st_mtime_ns, [])
    stale.get(os.path.normcase(str(source)), 0, 0)
    stale.close()
    assert storage.scan_references(declaration, data_dirs=()).cites(".local/runs/cited/000-a.png")


def test_receipts_of_the_runs_area_listed_as_a_data_folder_do_not_protect_its_frames(project):
    old = run(project, "old", [("a", 40)])[0]
    (old.parent / "receipt.json").write_text(json.dumps(dict(frame=".local/runs/old/000-a.png")), encoding="utf-8")
    os.utime(old.parent / "receipt.json", (NOW - 40 * DAY,) * 2)
    assert actions(project, data_dir=project / ".local/runs") == {"runs/old/000-a.png": ("trash", "expired")}


def test_a_scan_longer_than_the_time_limit_still_lets_the_pass_remove_frames(project, monkeypatch):
    run(project, "old", [(str(index), 30) for index in range(6)])
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(engine, "time", SimpleNamespace(monotonic=lambda: clock.now, time=time.time))
    preview = engine.preview

    def slow_preview(*args, **kwargs):
        clock.now += POLICY.max_minutes * 60 + 1
        return preview(*args, **kwargs)

    monkeypatch.setattr(engine, "preview", slow_preview)
    receipt = prune(project)
    assert receipt["status"] == "done" and receipt["trashed_files"] > 0


def test_low_disk_drops_the_oldest_runs_first_until_enough_is_free(project):
    oldest = run(project, "oldest", [("a", 0.9)])[0]
    run(project, "newer", [("a", 0.5)])
    run(project, "active", [("a", 0.01)])
    size = oldest.stat().st_size
    policy = StoragePolicy(**(POLICY.to_dict() | dict(min_free_gb=1.0)))

    def planned(free):
        result = engine.preview(declared(project), policy, now=NOW, data_dirs=(), use_cache=False, free_bytes=free)
        return [(action.path.parent.name, action.reason) for action in result.actions], result.short_bytes

    assert planned(2**30) == ([], 0)
    assert planned(2**30 - size) == ([("oldest", "low_disk")], 0)
    dropped, short = planned(0)
    assert dropped == [("oldest", "low_disk"), ("newer", "low_disk")] and short > 0


@pytest.fixture
def temporary(tmp_path):
    root = tmp_path / "disk"
    root.mkdir()
    (root / "screph-storage.json").write_text(json.dumps(dict(
        schema="screph.project-storage.v1", state_dir="state",
        areas=[dict(id="temp", kind="temp", path="tmp")])), encoding="utf-8")
    return root


def result_folder(root, name, stamp, size=1000):
    path = root / "tmp" / name / "deep/film.bin"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"x" * size)
    os.utime(path, (stamp, stamp))
    return root / "tmp" / name


def test_temporary_folders_go_by_age_and_oldest_first_when_the_disk_is_low(temporary):
    now = time.time() + 20 * DAY
    policy = StoragePolicy(**(POLICY.to_dict() | dict(scratch_days=3, min_free_gb=1.0)))
    names = dict(expired=5, old=2, newer=1, active=0.01)
    folders = {name: result_folder(temporary, name, now - age * DAY) for name, age in names.items()}
    kept = result_folder(temporary, "kept", now - 9 * DAY)
    storage.keep(kept)
    os.utime(kept / "KEEP", (now - 9 * DAY,) * 2)
    checkout = result_folder(temporary, "checkout", now - 9 * DAY)
    (checkout / "deep/.git").write_text("gitdir: elsewhere", encoding="utf-8")

    def left():
        return {name for name, folder in folders.items() if folder.exists()}

    evict = lambda free: engine.evict(declared(temporary), policy, now=now, free_bytes=free)
    assert evict(2**30) == dict(folders=1, bytes=1000, failed=0, issues=[]) and left() == {"old", "newer", "active"}
    assert evict(2**30 - 500)["folders"] == 1 and left() == {"newer", "active"}
    receipt = engine.prune(declared(temporary), policy, now=now, data_dirs=(), free_bytes=0)
    assert receipt["temp_evicted"]["folders"] == 1 and left() == {"active"}
    assert kept.exists() and checkout.exists()


def test_expired_pytest_output_includes_readonly_git_objects_and_simulated_times(temporary):
    now = time.time() + 20 * DAY
    expired = result_folder(temporary, "pt-expired", now - 8 * DAY)
    blob = expired / "repo/.git/objects/pack/object.pack"
    blob.parent.mkdir(parents=True)
    blob.write_bytes(b"object")
    blob.chmod(stat.S_IREAD)
    # A fixture may set a simulated date, even for a file created weeks ago.
    fixture = expired / "deep/film.bin"
    os.utime(fixture, (now + DAY,) * 2)
    active = result_folder(temporary, "pt-running", now - 8 * DAY)
    recent = active / ".git/index"
    recent.parent.mkdir()
    recent.write_bytes(b"index")
    os.utime(recent, (now - 60,) * 2)
    ordinary = result_folder(temporary, "project", now + DAY)
    result = engine.evict(declared(temporary), POLICY, now=now, free_bytes=0)
    assert result == dict(folders=1, bytes=1006, failed=0, issues=[])
    assert not expired.exists()
    assert active.exists() and ordinary.exists()


def test_temporary_failure_is_reported_and_does_not_stop_other_folders(temporary, monkeypatch):
    from screph_storage import temporary as temp
    now = time.time() + 20 * DAY
    busy = result_folder(temporary, "pt-busy", now - 17 * DAY)
    other = result_folder(temporary, "pt-other", now - 16 * DAY)
    remove = temp.remove_path

    def locked(path):
        if path == busy:
            raise PermissionError("in use")
        remove(path)

    monkeypatch.setattr(temp, "remove_path", locked)
    receipt = engine.prune(declared(temporary), POLICY, now=now, data_dirs=(), free_bytes=0)
    assert busy.exists() and not other.exists()
    assert receipt["temp_evicted"] == dict(folders=1, bytes=1000, failed=1)
    assert dict(path=str(busy), error="in use") in receipt["issues"]
    history = json.loads((temporary / "state/history.jsonl").read_text(encoding="utf-8"))
    assert history["temp_failed"] == 1


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
def test_evicting_a_temporary_folder_leaves_the_target_of_its_junction(temporary):
    now = time.time() + 20 * DAY
    outside = temporary / "store/a.png"
    outside.parent.mkdir()
    outside.write_bytes(b"x")
    folder = result_folder(temporary, "pt-linked", now - 19 * DAY)
    for link in (folder / "link", temporary / "tmp/linked"):
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside.parent)], check=True, capture_output=True)
    engine.evict(declared(temporary), POLICY, now=now, free_bytes=0)
    assert not folder.exists() and outside.exists()


def test_temporary_output_uses_the_configured_disk_and_falls_back(tmp_path):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    settings = StorageSettings(temp_root=str(tmp_path / "disk/tmp"))
    inside, outside = str(checkout / ".tmp/a"), str(tmp_path / "elsewhere")
    assert storage.temp_folder("film", settings) is None  # the disk is not connected
    assert storage.pytest_basetemp(checkout, inside, settings) == inside
    (tmp_path / "disk").mkdir()
    assert storage.temp_folder("film", settings).is_dir()
    moved = storage.pytest_basetemp(checkout, inside, settings)
    assert moved.startswith(str(tmp_path / "disk/tmp")) and moved.endswith("-a")
    assert storage.pytest_basetemp(tmp_path, str(tmp_path / ".tmp/a"), settings) != moved
    assert storage.pytest_basetemp(checkout, outside, settings) == outside
    assert storage.pytest_basetemp(checkout, None, StorageSettings()) is None
    with pytest.raises(ValueError):
        storage.temp_folder("../x", settings)
    with pytest.raises(ValueError):
        StorageSettings(temp_root="relative")
    path = tmp_path / "settings.json"
    save_settings(settings, path)
    assert load_settings(path).temp_root == settings.temp_root
