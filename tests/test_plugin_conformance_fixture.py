"""Passive emission and fixture wiring, not live Screph qualification."""
from contextlib import contextmanager
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys
from uuid import uuid4

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QTabWidget, QVBoxLayout, QWidget

from application_test_lab.plugin_conformance_fixture import audit_source_free, bind_fixture_data, emit_fixture, verify_fixture


@contextmanager
def package(root):
    """Load only the copied external example under a unique test namespace."""
    name = "conformance_test_" + uuid4().hex
    source = root / "conformance_plugin" / "__init__.py"
    spec = importlib.util.spec_from_file_location(name, source, submodule_search_locations=[str(source.parent)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    try:
        def load(kind):
            child_spec = importlib.util.spec_from_file_location(name + "." + kind, source.parent / (kind + ".py"))
            child = importlib.util.module_from_spec(child_spec)
            sys.modules[child_spec.name] = child
            child_spec.loader.exec_module(child)
            return child
        yield load
    finally:
        for key in tuple(sys.modules):
            if key == name or key.startswith(name + "."):
                sys.modules.pop(key, None)


class Host:
    def __init__(self, parent, kind, services=None):
        self.parent, self.kind = parent, kind
        self.ports = services or {}
        self.widgets, self.actions, self.handles = [], [], []
        self.active = True
        self.layout = QVBoxLayout(parent)

    def require_active(self):
        if not self.active:
            raise RuntimeError("plugin_host_inactive")

    def describe(self):
        return {"services": sorted(self.ports), "host_kind": self.kind}

    def own_lifecycle(self, handle):
        self.handles.append(handle)

    def service(self, name):
        self.require_active()
        if name not in self.ports:
            raise ValueError("service_unavailable:" + name)
        return self.ports[name]

    def add_widget(self, widget, *, slot):
        allowed = {"application": {"application.workspace"}, "code": {"code.sidebar", "code.panel"},
                   "mode": {"cv.workspace", "cv.header"}, "workspace": {"workspace.panel", "workspace.toolbar"}}[self.kind]
        if slot not in allowed:
            raise ValueError("slot_invalid")
        self.widgets.append((slot, widget))
        self.layout.addWidget(widget)

    def add_action(self, action, *, slot):
        self.actions.append((slot, action))


def click(panel, operation, page, qtbot):
    tabs = panel.tabs
    index = next(i for i in range(tabs.count()) if tabs.tabText(i) == page)
    QTest.mouseClick(tabs.tabBar(), Qt.MouseButton.LeftButton, pos=tabs.tabBar().tabRect(index).center())
    button = panel.findChild(QAbstractButton, panel.prefix + operation)
    assert button is not None and button.isVisible() and button.isEnabled()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(panel.records) and panel.records[-1]["operation"] == operation)
    return panel.records[-1]


def test_emission_is_source_free_passive_and_has_verified_pixels(tmp_path):
    before = set(sys.modules)
    receipt = emit_fixture(tmp_path / "external", project_id="owned-project")
    imported = set(sys.modules) - before
    assert not any(name.startswith(("application_plugins", "mode_plugins")) for name in imported)
    assert receipt["connected"] is False
    root = Path(receipt["path"])
    assert verify_fixture(root) == receipt
    raw = (root / "screph-plugin.json").read_bytes()
    assert receipt["manifest_sha256"] == sha256(raw).hexdigest()
    manifest = json.loads(raw)
    assert set(manifest["entry_points"]) == {"application", "mode", "code", "workspace"}
    image = QImage(str(root / "source.png")).convertToFormat(QImage.Format.Format_RGBA8888)
    marker = json.loads((root / ".conformance-owner.json").read_text())
    assert (image.width(), image.height()) == (64, 48)
    assert sha256(bytes(image.constBits())).hexdigest() == marker["source_rgba_sha256"]
    assert "not_exposed" in json.loads((root / "DATA_ACCESS.json").read_text())
    assert audit_source_free(root / "conformance_plugin")["owner_implementations_imported"] is False


def test_no_overwrite_no_git_destination_and_content_tamper_rejected(tmp_path):
    root = tmp_path / "external"
    emit_fixture(root)
    with pytest.raises(FileExistsError):
        emit_fixture(root)
    (root / "workspace" / "probe.txt").write_text("changed")
    with pytest.raises(ValueError, match="content_changed"):
        verify_fixture(root)
    repository = tmp_path / "repo"
    repository.mkdir()
    (repository / ".git").mkdir()
    with pytest.raises(ValueError, match="outside_git"):
        emit_fixture(repository / "plugin")
    assert not (repository / "plugin").exists()


@pytest.mark.parametrize("payload", ["import screen_selector\n", "eval('1')\n", "window.allWidgets()\n"])
def test_source_free_audit_rejects_private_or_dynamic_access(tmp_path, payload):
    (tmp_path / "bad.py").write_text(payload)
    with pytest.raises(ValueError, match="fixture_"):
        audit_source_free(tmp_path)


@pytest.mark.parametrize("kind", ["application", "mode", "code"])
def test_three_hosts_have_actual_ui_actions_and_distinct_unavailability(tmp_path, qtbot, kind):
    receipt = emit_fixture(tmp_path / "external")
    parent = QWidget()
    qtbot.addWidget(parent)
    host = Host(parent, kind)
    with package(Path(receipt["path"])) as load:
        spec = load(kind).plugin()
        assert spec.id == "lab.conformance" and spec.api_version == 1
        handle = spec.install(host)
        panel = next(widget for _slot, widget in host.widgets if widget.objectName().endswith("Panel"))
        parent.resize(1100, 850)
        parent.show()
        for expected in (1, 2):
            assert click(panel, "Increment", "UI", qtbot)["value"] == {"counter": expected}
        assert click(panel, "MutateChild", "UI", qtbot)["status"] == "ok"
        assert panel.child.text() == "Changed owned child"
        click(panel, "HideChild", "UI", qtbot)
        assert panel.child.isHidden()
        click(panel, "AddChild", "UI", qtbot)
        assert panel.added_child.isVisible()
        assert click(panel, "UnknownService", "Negative", qtbot)["status"] == "rejected"
        assert click(panel, "InvalidSlot", "Negative", qtbot)["status"] == "rejected"
        assert len(host.actions) == 1
        host.actions[0][1].trigger()
        assert panel.counter.text() == "3"
        if kind != "application":
            assert any(row["status"] == "unavailable" for row in panel.records)
        handle.refresh()
        assert panel.refreshes == 1
        handle.shutdown()
        handle.shutdown()
        assert panel.stops == 1 and handle.transition_blocker() is None


class CodePort:
    def __init__(self, root):
        self.root, self.draft = root, "existing draft"

    def snapshot(self):
        return {"root": str(self.root), "generation": 7, "busy": False,
                "documents": [{"document_id": "owned-probe", "path": str(self.root / "probe.txt")}]}

    def open_file(self, relative, *, expected_generation=None):
        if relative != "probe.txt":
            raise ValueError("relative_path_required")
        return {"opened": True, "document": {"path": relative, "dirty": True}}

    def stage_task(self, message, *, expected_generation=None):
        if expected_generation not in (None, 7):
            raise RuntimeError("generation_mismatch")
        if not message:
            raise ValueError("task_invalid")
        self.draft += "\n\n" + message
        return {"task_submitted": False, "draft_sha256": sha256(self.draft.encode()).hexdigest()}


def test_code_buttons_confine_workspace_and_negative_cases_preserve_draft(tmp_path, qtbot):
    receipt = emit_fixture(tmp_path / "external")
    root = Path(receipt["path"])
    parent = QWidget()
    qtbot.addWidget(parent)
    port = CodePort(root / "workspace")
    host = Host(parent, "code", {"code.workspace": port})
    with package(root) as load:
        handle = load("code").install(host)
        panel = host.widgets[0][1]
        parent.resize(1100, 850)
        parent.show()
        assert click(panel, "Snapshot", "Data", qtbot)["status"] == "ok"
        assert click(panel, "OpenFile", "Data", qtbot)["value"]["document"]["dirty"]
        for operation in ("OutsidePath", "BadGeneration", "InvalidTask"):
            assert click(panel, operation, "Negative", qtbot)["status"] == "rejected"
            assert port.draft == "existing draft"
        assert click(panel, "StageTask", "Data", qtbot)["value"]["task_submitted"] is False
        assert port.draft.startswith("existing draft\n\nConformance:")
        port.root = root.parent
        assert click(panel, "StageTask", "Data", qtbot)["status"] == "unavailable"
        handle.shutdown()


def test_bounded_job_cancel_shutdown_drains_without_late_ui_update(tmp_path, qtbot):
    receipt = emit_fixture(tmp_path / "external")
    parent = QWidget()
    qtbot.addWidget(parent)
    host = Host(parent, "application")
    with package(Path(receipt["path"])) as load:
        handle = load("application").install(host)
        panel = host.widgets[0][1]
        parent.resize(1100, 850)
        parent.show()
        assert click(panel, "StartJob", "Lifecycle", qtbot)["status"] == "ok"
        assert handle.transition_blocker() == "conformance_job_draining"
        handle.shutdown()
        handle.shutdown()
        before = list(panel.records)
        qtbot.waitUntil(lambda: handle.transition_blocker() is None, timeout=3000)
        assert panel.stops == 1 and panel.records == before


def test_mode_tokens_require_owned_project_image_and_actual_consumption(tmp_path, qtbot):
    from dataclasses import asdict
    from screen_selector.cv.markup_types import GUI_AUTOMATION_MARKUP_CATALOG
    from screen_selector.cv.methods.edges.method import EdgesCVMethod
    receipt = emit_fixture(tmp_path / "external", project_id="owned-project")
    root = Path(receipt["path"])
    marker = json.loads((root / ".conformance-owner.json").read_text())

    class Target:
        identity = "other-project"
        def project_identity(self):
            return self.identity

    class Selector:
        digest = marker["source_rgba_sha256"]
        pending = False
        writes = 0
        def capture(self):
            return {"snapshot_id": "frame", "project_id": "owned-project", "width": 64,
                    "height": 48, "sha256": self.digest, "coordinates": "source_image_px",
                    "markup_catalog": GUI_AUTOMATION_MARKUP_CATALOG.to_dict(),
                    "purposes": ["element", "selection_area", "dataset_area"], "shapes": ["rect", "ellipse", "polygon"]}
        def is_current(self, _identity):
            return True
        def preview_regions(self, _identity, regions):
            assert regions[0]["markup_type"] in GUI_AUTOMATION_MARKUP_CATALOG.type_ids
            assert regions[0]["markup_type"] == "REGION"
            self.pending = True
            return {"token": "preview", "count": len(regions)}
        def discard(self, _token):
            self.pending = False
        def apply_regions(self, _token):
            if not self.pending:
                raise ValueError("preview_expired")
            self.writes += 1
            self.pending = False
            return {"count": 1}

    class CV:
        def __init__(self):
            self.params = [asdict(row) for row in EdgesCVMethod().get_params_schema(None)]
            self.current, self.proposed, self.names = {"steps": []}, None, set()
        def catalog(self):
            return ({"step_type": "canny", "parameters": self.params},)
        def pipeline(self):
            return self.current
        def preview_pipeline(self, payload):
            assert payload["steps"][0]["type"] == "canny"
            assert payload["steps"][0]["params"] == {row["name"]: row["default"] for row in self.params}
            self.proposed = payload
            return {"token": "cv-preview-token", "executed": False}
        def apply_pipeline(self, _token):
            self.current = self.proposed
            return {"pipeline": self.current, "executed": False}
        def publish_pipeline(self, name, *, overwrite):
            assert overwrite is False
            if name in self.names:
                raise ValueError("already_exists")
            self.names.add(name)
            return {"artifact_name": name}

    parent = QWidget()
    qtbot.addWidget(parent)
    target, selector = Target(), Selector()
    cv = CV()
    host = Host(parent, "mode", {"project.target": target, "selector.authoring": selector, "cv.authoring": cv})
    with package(root) as load:
        handle = load("mode").install(host)
        panel = host.widgets[0][1]
        parent.resize(1100, 850)
        parent.show()
        assert click(panel, "Capture", "Data", qtbot)["status"] == "unavailable"
        target.identity = "owned-project"
        selector.digest = "changed"
        assert click(panel, "Capture", "Data", qtbot)["status"] == "unavailable"
        selector.digest = marker["source_rgba_sha256"]
        assert click(panel, "Capture", "Data", qtbot)["status"] == "ok"
        # A missing/fresh token must never count as an expected owner rejection.
        assert click(panel, "ReuseRegionToken", "Negative", qtbot)["status"] == "unavailable"
        assert click(panel, "PreviewRegions", "Data", qtbot)["status"] == "ok"
        assert click(panel, "ReuseRegionToken", "Negative", qtbot)["status"] == "unavailable"
        assert selector.writes == 0
        assert click(panel, "DiscardRegions", "Data", qtbot)["status"] == "ok"
        assert click(panel, "ReuseRegionToken", "Negative", qtbot)["status"] == "rejected"
        assert selector.writes == 0
        assert click(panel, "PreviewRegions", "Data", qtbot)["status"] == "ok"
        assert click(panel, "ApplyRegions", "Data", qtbot)["status"] == "ok"
        assert selector.writes == 1
        assert click(panel, "ReuseRegionToken", "Negative", qtbot)["status"] == "rejected"
        assert click(panel, "CVPreview", "Data", qtbot)["status"] == "ok"
        assert click(panel, "CVPublish", "Data", qtbot)["status"] == "unavailable"
        assert click(panel, "CVApply", "Data", qtbot)["value"]["executed"] is False
        assert click(panel, "CVPublish", "Data", qtbot)["status"] == "ok"
        assert click(panel, "CVPublishAgain", "Negative", qtbot)["status"] == "rejected"
        handle.shutdown()


def test_optional_ui_preferences_and_agent_ports_are_explicit_and_reversible(tmp_path, qtbot):
    from application_plugins.workspace_ui import WorkspaceSurface, WorkspaceUi
    receipt = emit_fixture(tmp_path / "external")
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.resize(1200, 900)
    target = QWidget(parent)
    target.setWindowTitle("Original title")
    ui = WorkspaceUi("selector", surfaces=[WorkspaceSurface("selector.tools", "Tools", target.isVisible,
         target.setVisible, target.windowTitle, target.setWindowTitle)])

    class Preferences:
        revision, values = 0, {"keep": "existing"}
        def describe(self):
            return {"scope": "plugin", "contains_application_settings": False}
        def snapshot(self):
            return {"revision": self.revision, "values": dict(self.values)}
        def replace(self, values, *, expected_revision):
            if expected_revision != self.revision:
                raise ValueError("stale_revision")
            self.values = dict(values)
            self.revision += 1
            return self.snapshot()

    class Agent:
        draft, revision = "Existing draft", 4
        def describe(self):
            return {"submits_model": False}
        def snapshot(self):
            return {"draft_revision": self.revision, "task_kind": "program", "busy": False}
        def stage_task(self, message, *, expected_draft_revision):
            if expected_draft_revision != self.revision:
                raise ValueError("stale_draft")
            self.draft += "\n\n" + message
            self.revision += 1
            return {"task_submitted": False, "draft_revision": self.revision}

    prefs, agent = Preferences(), Agent()
    host = Host(parent, "application")
    cleanup = []
    host.ports.update({"ui.workspace": ui.port(host.require_active, cleanup),
                       "plugin.preferences": prefs, "agent.workspace": agent})
    with package(Path(receipt["path"])) as load:
        handle = load("application").install(host)
        panel = host.widgets[0][1]
        parent.show()
        for operation in ("PreferencesRead", "PreferencesWrite", "PreferencesStale", "PreferencesRestore"):
            row = click(panel, operation, "Negative" if operation == "PreferencesStale" else "Ports", qtbot)
            assert row["status"] == ("rejected" if operation == "PreferencesStale" else "ok")
        assert prefs.values == {"keep": "existing"}
        for operation in ("UiCatalog", "UiHide", "UiRename", "UiStale", "UiReset"):
            row = click(panel, operation, "Negative" if operation == "UiStale" else "Ports", qtbot)
            assert row["status"] == ("rejected" if operation == "UiStale" else "ok")
        assert target.isVisible() and target.windowTitle() == "Original title"
        assert click(panel, "AgentStale", "Negative", qtbot)["status"] == "rejected"
        assert agent.draft == "Existing draft"
        assert click(panel, "AgentStage", "Ports", qtbot)["value"]["task_submitted"] is False
        assert agent.draft.startswith("Existing draft\n\nConformance:")
        handle.shutdown()
    for release in reversed(cleanup):
        release()


def test_documents_select_exact_owned_id_and_poll_only_own_operation(tmp_path, qtbot):
    receipt = emit_fixture(tmp_path / "external")
    root = Path(receipt["path"])
    parent = QWidget()
    qtbot.addWidget(parent)

    class Documents:
        seen = []
        def describe(self):
            return {"read_write": True}
        def documents(self):
            return [{"document_id": identity, "title": "probe.txt", "revision": 3, "read_only": False,
                     "can_save": True, "dirty": False} for identity in ("outside-probe", "owned-probe")]
        def read(self, identity, *, expected_revision):
            self.seen.append((identity, expected_revision))
            return {"state": "pending", "operation_ref": "owned-operation", "mutation_applied": False}
        def operation_status(self, reference):
            assert reference == "owned-operation"
            return {"state": "completed", "text": "Owned probe", "revision": 3, "dirty": False}

    documents = Documents()
    host = Host(parent, "code", {"code.workspace": CodePort(root / "workspace"), "code.documents": documents})
    with package(root) as load:
        handle = load("code").install(host)
        panel = host.widgets[0][1]
        parent.resize(1200, 900)
        parent.show()
        assert click(panel, "DocumentRead", "Ports", qtbot)["value"]["state"] == "pending"
        assert documents.seen == [("owned-probe", 3)]
        assert click(panel, "DocumentStatus", "Ports", qtbot)["value"]["state"] == "completed"
        handle.shutdown()


def test_passive_scenario_definitions_validate_defaults_without_owner_imports():
    from application_test_lab.plugin_conformance_catalog import definitions
    for definition in definitions():
        for parameter in definition.parameters:
            assert parameter.validate(parameter.default) == parameter.default
    from application_test_lab.plugin_conformance_scenario import _kinds
    assert _kinds("selector,code") == ("selector", "code")
    with pytest.raises(ValueError):
        _kinds("settings.main")


def test_owned_data_rebind_changes_only_metadata_and_preserves_original_receipt(tmp_path):
    receipt = emit_fixture(tmp_path / "external")
    root = Path(receipt["path"])
    original = (root / "fixture-receipt.json").read_bytes()
    digest = sha256(original).hexdigest()
    bound = bind_fixture_data(root, expected_receipt_sha256=digest, project_id="owned-project",
                              capture_timeline_id="owned-timeline", learning_draft_id="owned-draft")
    assert bound["previous_receipt_bytes"] == original
    assert bound["receipt_sha256"] == sha256((root / "fixture-receipt.json").read_bytes()).hexdigest()
    assert bound["receipt"]["manifest_sha256"] == receipt["manifest_sha256"]
    for relative, value in receipt["files"].items():
        if relative != ".conformance-owner.json":
            assert bound["receipt"]["files"][relative] == value
    marker = json.loads((root / ".conformance-owner.json").read_text())
    assert marker["project_id"] == "owned-project"
    assert marker["bindings"] == {"capture_timeline_id": "owned-timeline", "learning_draft_id": "owned-draft"}
    with pytest.raises(ValueError, match="rebind_receipt_changed"):
        bind_fixture_data(root, expected_receipt_sha256=digest, project_id="wrong",
                          capture_timeline_id="wrong", learning_draft_id="wrong")
    (root / "workspace" / "probe.txt").write_text("reviewed owned edit")
    assert verify_fixture(root, allow_owned_changes=True)["project_id"] == "owned-project"
    with pytest.raises(ValueError, match="content_changed"):
        verify_fixture(root)


def test_workspace_factory_respects_actual_slots_and_refuses_protected_root(tmp_path, qtbot):
    receipt = emit_fixture(tmp_path / "external")
    parent = QWidget()
    qtbot.addWidget(parent)

    class WorkspaceHost(Host):
        workspace_kind = "selector"
        def describe(self):
            return {**super().describe(), "workspace_kind": self.workspace_kind,
                    "widget_slots": ["workspace.panel"], "action_slots": ["workspace.menu"]}

    host = WorkspaceHost(parent, "workspace")
    with package(Path(receipt["path"])) as load:
        module = load("workspace")
        handle = module.plugin().install(host)
        assert [slot for slot, _widget in host.widgets] == ["workspace.panel"]
        assert host.widgets[0][1].objectName() == "conformanceSelectorPanel"
        assert [slot for slot, _action in host.actions] == ["workspace.menu"]
        handle.shutdown()
        host.workspace_kind = "settings.main"
        before = len(host.widgets)
        with pytest.raises(ValueError, match="protected_workspace"):
            module.plugin().install(host)
        assert len(host.widgets) == before
