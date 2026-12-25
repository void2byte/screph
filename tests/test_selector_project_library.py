"""Project discovery keeps code folders distinct from durable Canvas projects."""
import json
from pathlib import Path
from threading import get_ident
from types import SimpleNamespace

from PySide6.QtCore import QObject

from ai_agent.external.bootstrap import ApplicationControl
from ai_agent.external.client import ScrephClient
from screen_selector.selector.project_io.dialog import ProjectManagerDialog
from screen_selector.selector.project_io.history_store import ProjectHistoryStore
from screen_selector.selector.project_io.library import ProjectLibrary
from screen_selector.selector.project_io.metadata_store import ProjectMetadataStore
from screen_selector.selector.project_io.models import PROJECT_KIND_WORKSPACE
from screen_selector.selector.project_io.scanner import ProjectScanner
from tests.test_agent_external_session import isolated_external_environment, payload, remote
from tests.test_selector_project_io import _project_payload, _write_json


def test_default_library_exposes_workspace_and_browses_projects(tmp_path):
    projects = tmp_path / "projects"
    projects.mkdir()
    code = tmp_path / "automation_runtime/project"
    workspace = code / "local-bot"
    saved = _write_json(workspace / "workspaces/example/example.json", _project_payload("example"))
    unrelated = _write_json(workspace / "configuration.json", {"schema_version": 1, "edges": []})
    _write_json(workspace / "inputs.json", [1, 2, 3])
    _write_json(workspace / "telemetry.json", {"json_role": "telemetry", "schema_version": 1})
    _write_json(workspace / ".venv/irrelevant.json", _project_payload("irrelevant"))
    before = saved.read_bytes(), unrelated.read_bytes()
    library = ProjectLibrary(str(projects), str(code))
    entries = library.list_projects()["entries"]
    assert len(entries) == 1 and entries[0]["kind"] == PROJECT_KIND_WORKSPACE
    assert entries[0]["can_browse"] and not entries[0]["can_open"]
    children = library.list_projects(root=entries[0]["path"])
    assert [e["path"] for e in children["entries"]] == [str(saved)]
    assert not children["has_more"] and not children["errors"]
    inspected = library.inspect_project(path=str(saved))
    assert inspected["can_open"] and len(inspected["sha256"]) == 64
    assert before == (saved.read_bytes(), unrelated.read_bytes())


def test_browser_folder_navigation_does_not_replace_canvas(qtbot, tmp_path):
    projects, code = tmp_path / "projects", tmp_path / "code"
    projects.mkdir()
    saved = _write_json(code / "bot/example.json", _project_payload("example"))
    dialog = ProjectManagerDialog(default_project_dir=str(projects),
        library=ProjectLibrary(str(projects), str(code)),
        history_store=ProjectHistoryStore(tmp_path / "history.json"),
        metadata_store=ProjectMetadataStore(tmp_path / "metadata.json"))
    qtbot.addWidget(dialog)
    opened = []
    dialog.set_operation_handlers(open_project=lambda path: opened.append(path) or True,
                                  save_project=lambda _: False)
    workspace = dialog._projects_model.entries()[0]
    assert workspace.kind == PROJECT_KIND_WORKSPACE
    dialog._set_current_entry(workspace)
    dialog._open_current()
    assert not opened
    assert dialog.root_dir_edit.text() == str(code / "bot")
    assert [e.path for e in dialog._projects_model.entries()] == [str(saved)]
    dialog.home_btn.click()
    assert dialog.root_dir_edit.text() == str(projects)
    assert dialog._projects_model.entries()[0].kind == PROJECT_KIND_WORKSPACE


def test_scan_prunes_caches_and_keeps_corrupt_project_visible(tmp_path, monkeypatch):
    root = tmp_path / ".local/project"
    root.mkdir(parents=True)
    _write_json(root / "valid.json", _project_payload("valid"))
    _write_json(root / ".local/ignored.json", _project_payload("ignored"))
    bad = _project_payload("broken")
    bad["schema_version"] = "broken"
    _write_json(root / "broken.json", bad)
    seen = []
    original = ProjectScanner.entry_from_path
    def read(self, path, **kwargs):
        seen.append(Path(path).name)
        return original(self, path, **kwargs)
    monkeypatch.setattr(ProjectScanner, "entry_from_path", read)
    scan = ProjectScanner(root).scan()
    assert set(seen) == {"valid.json", "broken.json"}
    assert len(scan.entries) == 2
    assert any(entry.is_problem and entry.path.endswith("broken.json") for entry in scan.entries)


def test_authenticated_project_tools_scan_on_worker(qapp, qtbot, tmp_path, monkeypatch):
    projects = tmp_path / "projects"
    saved = _write_json(projects / "example.json", _project_payload("example"))
    app = QObject()
    app.app = qapp
    directory = tmp_path / "control"
    directory.mkdir()
    control = ApplicationControl(app, directory)
    control.mark_ready()
    settings = SimpleNamespace(get_setting=lambda *_: "")
    window = SimpleNamespace(settings_manager=settings, canvas_controller=SimpleNamespace(
        data_manager=SimpleNamespace(get_auto_save_filepath=lambda: str(tmp_path / "autosave.json"))))
    window.action_handler = SimpleNamespace(main_window_ref=window, default_save_dir=str(projects))
    monkeypatch.setattr(control, "_selector", lambda: window)
    gui_thread = get_ident()
    scanned = []
    original = ProjectScanner.scan
    def scan(self, **kwargs):
        scanned.append(get_ident())
        return original(self, **kwargs)
    monkeypatch.setattr(ProjectScanner, "scan", scan)
    try:
        client = ScrephClient(control.descriptor)
        listing = payload(remote(qtbot, lambda: client.tool("screph_app_list_projects")))
        assert listing["entries"][0]["path"] == str(saved)
        assert scanned and all(thread != gui_thread for thread in scanned)
        result = payload(remote(qtbot, lambda: client.tool("screph_app_inspect_project", {"path": str(saved)})))
        assert result["can_open"] and len(result["sha256"]) == 64
    finally:
        control.close()
        qtbot.waitUntil(lambda: not control._cleanup.is_alive(), timeout=20000)
