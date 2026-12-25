"""Project branch operations for application control (MCP): owner functions and broker route."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Event

import pytest

from screen_selector.selector.persistence.project_vcs import operations as vcs
from screen_selector.selector.persistence.project_vcs import repository as repo_mod

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

FIXTURE = Path(__file__).resolve().parents[1] / "application_test_lab" / "fixtures" / "canvas_project" / "project"


def run_git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout


def element(id_, uuid, name, parent=None, children=()):
    return {"id": id_, "uuid_val": uuid, "display_id": id_, "name": name, "parent_id": parent,
            "children_ids": list(children), "geometry": {"bbox": {"x": 0, "y": 0, "w": 10, "h": 10}},
            "properties": {}}


def minimal_document():
    return {"json_role": "canonical_project", "schema_version": "0.3.0", "artifact_root": "a",
            "project_info": {"project_id": "p1", "annotation_timestamp": "t0"},
            "gui_elements": [element("1", "u1", "root", children=["2"]), element("2", "u2", "panel", parent="1")],
            "edges": [], "source_images": [], "image_features": [], "markup_groups": [],
            "feature_matches": [], "canvas_object_state": {"hidden_ids": {"element": []}, "locked_objects": []}}


class Project:
    """A project repository with ``main`` and a second author's ``laptop`` branch."""

    def __init__(self, root: Path, canonical: Path):
        self.root, self.canonical = root, canonical

    def document(self):
        return json.loads(self.canonical.read_text(encoding="utf-8"))

    def write(self, document):
        self.canonical.write_bytes(repo_mod.serialize_canonical(document))

    def commit_all(self, message):
        run_git(self.root, "add", "-A")
        run_git(self.root, "commit", "-qm", message)

    def head(self):
        return run_git(self.root, "rev-parse", "HEAD").strip()


def _init(root, canonical):
    vcs.initialize(root, textconv_command=None)
    run_git(root, "config", "user.name", "t")
    run_git(root, "config", "user.email", "t@t")
    project = Project(root, canonical)
    project.commit_all("base")
    return project


def _minimal(root, name):
    source = root / "SCREPH_SOURCE_PROJECT"
    source.mkdir(parents=True)
    canonical = source / f"{name}.json"
    (source / "SOURCE_PROJECT.json").write_text(
        json.dumps({"project_file": canonical.name}), encoding="utf-8")
    canonical.write_bytes(repo_mod.serialize_canonical(minimal_document()))
    return _init(root, canonical)


@pytest.fixture
def minimal(tmp_path):
    return _minimal(tmp_path / "proj", "p")


def diverge(project, ours_change, theirs_change):
    run_git(project.root, "checkout", "-qb", "laptop")
    doc = project.document()
    theirs_change(doc)
    project.write(doc)
    project.commit_all("laptop")
    run_git(project.root, "checkout", "-q", "main")
    doc = project.document()
    ours_change(doc)
    project.write(doc)
    project.commit_all("main")


def add(id_, uuid, name):
    def change(doc):
        doc["gui_elements"].append(element(id_, uuid, name, parent="1"))
        doc["gui_elements"][0]["children_ids"].append(id_)
    return change


def rename(index, name):
    def change(doc):
        doc["gui_elements"][index]["name"] = name
    return change


def test_status_reports_branch_refs_identity_and_document(minimal):
    status = vcs.project_status(minimal.root, document_path=str(minimal.canonical), document_dirty=True)
    assert status["is_repository"] and status["configured_for_screph"]
    assert status["readable_diff"] is False  # no renderer command was configured
    assert status["branch"] == "main" and status["identity_configured"] and status["merge"] is None
    assert status["worktree"]["clean"] and "main" in status["refs"]
    assert status["document"] == {"open_here": True, "dirty": True}
    elsewhere = vcs.project_status(minimal.canonical, document_path="C:/other/x.json")
    assert elsewhere["document"]["open_here"] is False


@pytest.mark.parametrize("name", ["Заказы", "订单", "Смена 2 (копия) [1]"])
def test_a_project_named_in_any_language_keeps_its_versions(tmp_path, name):
    project = _minimal(tmp_path / name, name)
    document = project.canonical.relative_to(project.root).as_posix()
    attributes = run_git(project.root, "check-attr", "merge", "diff", "--", document)
    assert [line.rpartition(": ")[2] for line in attributes.splitlines()] == ["unset", "screph-project"]
    assert vcs.project_status(project.root)["configured_for_screph"]

    diverge(project, add("3", "uo", "ours.button"), add("3", "ut", "theirs.button"))
    result = vcs.merge(project.root, "laptop", validate=False)
    assert result["report"]["projects"][0]["renumbered"] == {"3": "4"}
    assert vcs.commit(project.root, "merge laptop")["merge_commit"]


def test_the_git_script_prints_a_project_folder_named_in_any_language(tmp_path):
    project = _minimal(tmp_path / "订单", "订单")
    script = Path(__file__).resolve().parents[1] / "scripts" / "screph_project_git.py"

    printed = subprocess.run(
        [sys.executable, str(script), "init", str(project.root)],
        capture_output=True, env={**os.environ, "PYTHONIOENCODING": "cp1251"},
    )

    assert printed.returncode == 0, printed.stderr.decode("utf-8", "replace")
    assert "订单" in printed.stdout.decode("utf-8")


def test_preview_reports_renumbering_without_touching_the_repository(minimal):
    diverge(minimal, add("3", "uo", "ours.button"), add("3", "ut", "theirs.button"))
    head = minimal.head()
    preview = vcs.preview_merge(minimal.root, "laptop")
    assert preview["state"] == "merge" and preview["ahead"] == 1 and preview["behind"] == 1
    project = preview["projects"][0]
    assert project["renumbered"] == {"3": "4"} and not project["conflicts"]
    assert preview["would_conflict"] is False
    assert minimal.head() == head and vcs.project_status(minimal.root)["worktree"]["clean"]
    assert vcs.preview_merge(minimal.root, "main")["state"] == "up_to_date"


def test_merge_resolves_by_identity_and_commit_concludes_it(minimal):
    diverge(minimal, add("3", "uo", "ours.button"), add("3", "ut", "theirs.button"))
    result = vcs.merge(minimal.root, "laptop", validate=False)
    assert result["state"] == "resolved" and result["committed"]
    assert result["report"]["projects"][0]["renumbered"] == {"3": "4"}
    status = vcs.project_status(minimal.root)
    assert status["merge"]["ready_to_commit"] and status["merge"]["unresolved"] == []
    committed = vcs.commit(minimal.root, "merge laptop")
    assert committed["state"] == "committed" and committed["merge_commit"]
    parents = run_git(minimal.root, "rev-list", "--parents", "-n", "1", "HEAD").split()
    assert len(parents) == 3  # a merge commit with both branches as parents
    names = sorted(e["name"] for e in minimal.document()["gui_elements"])
    assert names == ["ours.button", "panel", "root", "theirs.button"]
    assert vcs.project_status(minimal.root)["merge"] is None


def test_conflict_writes_nothing_until_a_side_is_chosen(minimal):
    diverge(minimal, rename(1, "ours.panel"), rename(1, "theirs.panel"))
    ours = minimal.canonical.read_bytes()
    result = vcs.merge(minimal.root, "laptop", validate=False)
    assert result["state"] == "conflicts" and not result["committed"]
    assert result["report"]["projects"][0]["conflicts"][0]["subject"] == "element 2"
    assert minimal.canonical.read_bytes() == ours
    with pytest.raises(vcs.ProjectVcsError) as refused:
        vcs.commit(minimal.root, "would record ours as the merge")
    assert refused.value.code == "agent.control.vcs_merge_unresolved"
    with pytest.raises(repo_mod.ProjectRepositoryError, match="not resolved"):
        repo_mod.commit_project(minimal.root, "same guard in the CLI owner")
    chosen = vcs.resolve(minimal.root, resolutions={"element 2": "theirs"}, validate=False)
    assert chosen["state"] == "resolved"
    assert minimal.document()["gui_elements"][1]["name"] == "theirs.panel"
    assert vcs.commit(minimal.root, "merge laptop")["merge_commit"]


def test_abort_returns_to_the_branch_and_clears_the_resolution(minimal):
    diverge(minimal, rename(1, "ours.panel"), rename(1, "theirs.panel"))
    head = minimal.head()
    assert vcs.merge(minimal.root, "laptop", validate=False)["state"] == "conflicts"
    with pytest.raises(vcs.ProjectVcsError) as busy:
        vcs.merge(minimal.root, "laptop", validate=False)
    assert busy.value.code == "agent.control.vcs_merge_in_progress"
    assert vcs.abort_merge(minimal.root)["state"] == "aborted"
    assert minimal.head() == head and vcs.project_status(minimal.root)["merge"] is None
    with pytest.raises(vcs.ProjectVcsError) as none:
        vcs.abort_merge(minimal.root)
    assert none.value.code == "agent.control.vcs_no_merge"


@pytest.mark.parametrize("ref,code", [("--upload-pack=x", "agent.control.vcs_ref_invalid"),
                                      ("main..laptop", "agent.control.vcs_ref_invalid"),
                                      ("nowhere", "agent.control.vcs_ref_unknown")])
def test_merge_refuses_bad_refs_and_uncommitted_work(minimal, ref, code):
    with pytest.raises(vcs.ProjectVcsError) as refused:
        vcs.merge(minimal.root, ref, validate=False)
    assert refused.value.code == code and not refused.value.started
    (minimal.canonical.parent / "late.png").write_bytes(b"png")
    run_git(minimal.root, "branch", "other")
    with pytest.raises(vcs.ProjectVcsError) as dirty:
        vcs.merge(minimal.root, "other", validate=False)
    assert dirty.value.code == "agent.control.vcs_worktree_dirty"


def test_real_project_merge_validates_through_the_selector_loader_off_the_gui_thread(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    root = tmp_path / "canvas"
    shutil.copytree(FIXTURE, root, ignore=shutil.ignore_patterns(".screph-locks"))
    marker = json.loads((root / "SCREPH_SOURCE_PROJECT" / "SOURCE_PROJECT.json").read_text(encoding="utf-8"))
    project = _init(root, root / "SCREPH_SOURCE_PROJECT" / marker["project_file"])
    diverge(project, rename(0, "ours.first"), rename(1, "theirs.second"))
    with ThreadPoolExecutor(max_workers=1) as pool:  # as application control runs it
        result = pool.submit(vcs.merge, root, "laptop").result(timeout=120)
    assert result["state"] == "resolved", result
    names = [e["name"] for e in project.document()["gui_elements"]]
    assert names[:2] == ["ours.first", "theirs.second"]


# --- application-control route ----------------------------------------------------
@pytest.fixture
def broker(qapp, qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QObject
    from ai_agent.external.bootstrap import ApplicationControl
    monkeypatch.setattr("ai_agent.external.change_queue.START_SECONDS", 20.0)  # as on a machine without load
    application = QObject()
    application.app = qapp
    directory = tmp_path / "control"
    directory.mkdir()
    control = ApplicationControl(application, directory, start_transport=False)
    control.mark_ready()
    yield control
    control.close()
    qtbot.waitUntil(lambda: not control._cleanup.is_alive(), timeout=20000)


def operation_status(control, receipt):
    return control._execute("screph_app_document_operation_status", {"operation_id": receipt["operation_id"]})


def test_catalog_publishes_one_project_vcs_tool():
    from ai_agent.external.control_catalog import control_catalog
    spec = next(spec for spec in control_catalog() if spec.name == "screph_app_project_vcs")
    assert spec.input_schema["properties"]["operation"]["enum"] == [
        "status", "preview_merge", "init", "commit", "merge", "resolve", "abort_merge"]
    assert spec.input_schema["required"] == ["operation", "path"]


def test_broker_reads_off_the_gui_thread_and_merges_as_a_document_operation(broker, minimal, qtbot, monkeypatch):
    from ai_agent.external.bootstrap import _VcsRead
    monkeypatch.setattr(repo_mod, "validate_project", lambda *_args, **_kwargs: None)
    diverge(minimal, add("3", "uo", "ours.button"), add("3", "ut", "theirs.button"))
    read = broker._execute("screph_app_project_vcs", {"operation": "status", "path": str(minimal.root)})
    assert isinstance(read, _VcsRead)
    status = broker._read_project_vcs(read)
    assert status["status"] == "observed" and status["branch"] == "main"
    receipt = broker._execute("screph_app_project_vcs", {"operation": "merge", "path": str(minimal.root),
                                                         "ref": "laptop"})
    assert receipt["kind"] == "project_vcs.merge" and receipt["state"] == "running"
    qtbot.waitUntil(lambda: operation_status(broker, receipt)["state"] == "completed", timeout=60000)
    done = operation_status(broker, receipt)
    assert done["status"] == "completed" and done["result"]["state"] == "resolved" and done["committed"]
    assert any(row["kind"] == "project_vcs.merge" for row in broker.status()["document_operations"])
    commit = broker._execute("screph_app_project_vcs", {"operation": "commit", "path": str(minimal.root),
                                                        "message": "merge laptop"})
    qtbot.waitUntil(lambda: operation_status(broker, commit)["state"] == "completed", timeout=60000)
    assert operation_status(broker, commit)["result"]["merge_commit"]


def test_transport_call_reads_status_through_the_gui_dispatcher(broker, minimal, qtbot):
    from threading import Thread
    replies = []
    worker = Thread(target=lambda: replies.append(broker.call(
        "screph_app_project_vcs", {"operation": "preview_merge", "path": str(minimal.root), "ref": "main"})))
    worker.start()  # as the MCP transport does: off the GUI thread, which serves the dispatch
    qtbot.waitUntil(lambda: bool(replies), timeout=30000)
    worker.join(5)
    assert replies[0]["status"] == "observed" and replies[0]["state"] == "up_to_date"


def test_broker_refuses_rewriting_this_instances_document(broker, minimal, monkeypatch):
    monkeypatch.setattr(broker, "_document_state", lambda: (str(minimal.canonical), True))
    for operation in ("merge", "resolve", "abort_merge"):
        args = {"operation": operation, "path": str(minimal.root), "ref": "laptop"}
        refused = broker._execute("screph_app_project_vcs", args)
        assert refused["error_code"] == "agent.control.vcs_document_open"
        assert "screph_app_new_document" in refused["next"]
    unsaved = broker._execute("screph_app_project_vcs", {"operation": "commit", "path": str(minimal.root),
                                                         "message": "m"})
    assert unsaved["error_code"] == "agent.control.vcs_document_unsaved"
    assert broker._pending_document_operation is None and not broker._document_operations
    with pytest.raises(ValueError, match="agent.control.vcs_argument_missing"):
        broker._execute("screph_app_project_vcs", {"operation": "merge", "path": str(minimal.root)})


def test_one_document_operation_at_a_time(broker, minimal, qtbot, monkeypatch):
    release = Event()

    def slow_commit(_path, _message):
        release.wait(30)
        return {"state": "nothing_to_commit", "committed": False}
    monkeypatch.setattr(vcs, "commit", slow_commit)
    first = broker._execute("screph_app_project_vcs", {"operation": "commit", "path": str(minimal.root),
                                                       "message": "m"})
    second = broker._execute("screph_app_project_vcs", {"operation": "init", "path": str(minimal.root)})
    assert (second["status"], second["error_code"], second["operation_id"], second["committed"]) == (
        "blocked", "document.operation_pending", first["operation_id"], False)
    assert "project_vcs.commit" in second["message"] and second["next"]
    release.set()
    qtbot.waitUntil(lambda: operation_status(broker, first)["state"] == "completed", timeout=30000)
    assert broker._pending_document_operation is None
