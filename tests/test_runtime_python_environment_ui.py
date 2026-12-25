from __future__ import annotations

import threading
from dataclasses import replace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QDialog
from shiboken6 import isValid

from gui.runtime_python_environment_dialog import RuntimePythonEnvironmentDialog
from runtime.dependencies.manifest import (
    SOURCE_CUSTOM,
    SOURCE_GLOBAL,
    SOURCE_LOCAL,
    DependencyComponent,
    RuntimeDependencyManifest,
)
from runtime.dependencies.probes import ProbeResult
from runtime.dependencies.service import RuntimeDependencyService
from runtime.dependencies.state_store import (
    RuntimeDependencyComponentState,
    RuntimeDependencySnapshot,
    RuntimeDependencyStateStore,
)
from runtime.dependencies.subscriptions import RuntimeDependencySubscriptionHub
from runtime.qt_jobs import _job_registry


class _Settings:
    def __init__(self):
        self.values = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type is not None and value is not None else value

    def set_setting(self, key, value):
        self.values[key] = value
        return True


def _component(component_id="cv.runtime", *, executable=False, enabled=True):
    return DependencyComponent(
        id=component_id, title=component_id, group="test", feature_gate="test",
        estimated_local_size_mb=0, default_checked=enabled,
        probe_kind="executable" if executable else "python_imports",
        required_imports=() if executable else ("numpy", "cv2"),
        supported_platforms=("windows", "linux", "macos"),
    )


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    return RuntimeDependencyService(
        settings_manager=_Settings(),
        manifest=RuntimeDependencyManifest((_component(),)),
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
        subscription_hub=RuntimeDependencySubscriptionHub(),
    )


def _snapshot(service):
    policy = service.load_policy()
    return RuntimeDependencySnapshot(components=tuple(
        RuntimeDependencyComponentState(
            id=component.id, title=component.title, group=component.group,
            feature_gate=component.feature_gate,
            selected_source=policy[component.id]["selected_source"],
            effective_source=policy[component.id]["selected_source"],
            status="unknown", local_status="unknown", global_status="unknown",
            enabled=policy[component.id]["enabled"],
            custom_path=policy[component.id]["custom_path"],
            available_sources=component.available_sources(),
        ) for component in service.manifest.components
    ))


def _dialog(qtbot, service):
    dialog = RuntimePythonEnvironmentDialog(service, "cv.runtime")
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def _wait_discovery(qtbot, dialog):
    qtbot.waitUntil(lambda: not dialog._job.is_running)


def _tab(qtbot, service, monkeypatch, *, register=True):
    from gui import runtime_dependencies_tab as module

    monkeypatch.setattr(module, "RuntimeDependencyService", lambda **_kwargs: service)
    tab = module.RuntimeDependenciesTab(service.settings_manager)
    if register:
        qtbot.addWidget(tab)
    tab.show()
    return tab


def test_candidates_show_versions_and_reasons_and_save_exact_valid_python(qtbot, service, tmp_path, monkeypatch):
    worker_threads, saved_threads = [], []
    actual_path = str(tmp_path / ".venv" / "Scripts" / "python.exe")
    candidates = (
        ProbeResult("broken", "wrong-python", "3.12.1", "No module named cv2"),
        ProbeResult("valid", actual_path, "3.12.10"),
    )

    def discover(component_id, *, additional_paths=(), cancel_check=None):
        worker_threads.append(threading.get_ident())
        assert component_id == "cv.runtime"
        cancel_check()
        return candidates

    setter = service.set_component_custom_path

    def save(component_id, path):
        saved_threads.append(threading.get_ident())
        setter(component_id, path)

    monkeypatch.setattr(service, "python_candidates_for_component", discover)
    monkeypatch.setattr(service, "set_component_custom_path", save)
    dialog = _dialog(qtbot, service)
    dialog.refresh_candidates()
    _wait_discovery(qtbot, dialog)
    assert len(worker_threads) == 1 and worker_threads[0] != threading.get_ident()
    assert dialog.candidates_table.item(0, 1).text() == "3.12.1"
    assert dialog.candidates_table.item(0, 3).text() == "No module named cv2"
    assert dialog.cv_note_label.isVisible()
    dialog.candidates_table.selectRow(0)
    assert not dialog.select_button.isEnabled()
    dialog.candidates_table.selectRow(1)
    qtbot.mouseClick(dialog.select_button, Qt.MouseButton.LeftButton)
    policy = service.load_policy()["cv.runtime"]
    assert policy["selected_source"] == SOURCE_CUSTOM and policy["custom_path"] == actual_path
    assert saved_threads == [threading.get_ident()]
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_manual_path_is_checked_and_actual_executable_is_selected(qtbot, service, tmp_path, monkeypatch):
    calls = []
    manual = str(tmp_path / "python-alias.exe")
    actual = str(tmp_path / "actual-python.exe")

    def discover(_component_id, *, additional_paths=(), cancel_check=None):
        calls.append(additional_paths)
        cancel_check()
        if not additional_paths:
            return (ProbeResult("missing", "saved-but-missing-python"),)
        return (ProbeResult("valid", actual, "3.12.10"),)

    monkeypatch.setattr(service, "python_candidates_for_component", discover)
    dialog = _dialog(qtbot, service)
    dialog.refresh_candidates()
    _wait_discovery(qtbot, dialog)
    assert dialog.candidates_table.item(0, 2).text() == dialog.tr("Файл отсутствует")
    qtbot.keyClicks(dialog.path_edit, manual)
    qtbot.keyClick(dialog.path_edit, Qt.Key.Key_Return)
    _wait_discovery(qtbot, dialog)
    assert calls == [(), (manual,)]
    dialog.candidates_table.selectRow(0)
    qtbot.mouseClick(dialog.select_button, Qt.MouseButton.LeftButton)
    assert service.load_policy()["cv.runtime"]["custom_path"] == actual


def test_discovery_failure_remains_visible_without_selecting(qtbot, service, monkeypatch):
    def fail(*_args, **_kwargs):
        raise RuntimeError("owned probe failed")

    monkeypatch.setattr(service, "python_candidates_for_component", fail)
    dialog = _dialog(qtbot, service)
    dialog.refresh_candidates()
    _wait_discovery(qtbot, dialog)
    assert "owned probe failed" in dialog.status_label.text()
    assert not dialog.select_button.isEnabled()
    assert service.load_policy()["cv.runtime"]["selected_source"] == SOURCE_LOCAL


def test_policy_change_during_discovery_discards_old_candidates(qtbot, service, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []

    def discover(*_args, cancel_check=None, **_kwargs):
        calls.append(service.load_policy()["cv.runtime"]["enabled"])
        if len(calls) == 1:
            entered.set()
            assert release.wait(5)
        return (ProbeResult("valid", "old-python" if calls[-1] else "current-python", "3.12"),)

    monkeypatch.setattr(service, "python_candidates_for_component", discover)
    dialog = _dialog(qtbot, service)
    dialog.refresh_candidates()
    try:
        qtbot.waitUntil(entered.is_set)
        service.set_component_enabled("cv.runtime", False)
    finally:
        release.set()
    qtbot.waitUntil(lambda: calls == [True, False] and not dialog._job.is_running)
    assert dialog.candidates_table.item(0, 0).text() == "current-python"


def test_selection_rechecks_when_policy_changed_after_discovery(qtbot, service, monkeypatch):
    calls = []

    def discover(*_args, **_kwargs):
        calls.append(True)
        return (ProbeResult("valid", f"python-{len(calls)}", "3.12"),)

    monkeypatch.setattr(service, "python_candidates_for_component", discover)
    dialog = _dialog(qtbot, service)
    dialog.refresh_candidates()
    _wait_discovery(qtbot, dialog)
    service.set_component_enabled("cv.runtime", False)
    dialog.candidates_table.selectRow(0)
    qtbot.mouseClick(dialog.select_button, Qt.MouseButton.LeftButton)
    _wait_discovery(qtbot, dialog)
    assert len(calls) == 2 and dialog.isVisible()
    assert service.load_policy()["cv.runtime"]["custom_path"] == ""
    assert dialog.candidates_table.item(0, 0).text() == "python-2"


def test_repeated_manual_check_coalesces_to_latest_path(qtbot, service, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []

    def discover(*_args, additional_paths=(), cancel_check=None):
        calls.append(additional_paths)
        if len(calls) == 1:
            entered.set()
            assert release.wait(5)
        cancel_check()
        return (ProbeResult("valid", additional_paths[0], "3.12"),)

    monkeypatch.setattr(service, "python_candidates_for_component", discover)
    dialog = _dialog(qtbot, service)
    dialog.path_edit.setText("first-python")
    dialog.refresh_candidates()
    try:
        qtbot.waitUntil(entered.is_set)
        dialog.path_edit.setText("intermediate-python")
        qtbot.mouseClick(dialog.check_path_button, Qt.MouseButton.LeftButton)
        dialog.path_edit.setText("latest-python")
        qtbot.mouseClick(dialog.check_path_button, Qt.MouseButton.LeftButton)
    finally:
        release.set()
    qtbot.waitUntil(lambda: len(calls) == 2 and not dialog._job.is_running)
    assert calls == [("first-python",), ("latest-python",)]
    assert dialog.candidates_table.item(0, 0).text() == "latest-python"


def test_closing_dialog_cancels_owned_job_and_ignores_late_result(qtbot, service, monkeypatch):
    entered, release, stopped = threading.Event(), threading.Event(), threading.Event()

    def discover(*_args, cancel_check=None, **_kwargs):
        entered.set()
        assert release.wait(5)
        try:
            cancel_check()
        except Exception:
            stopped.set()
            raise
        return (ProbeResult("valid", "late-python", "3.12"),)

    monkeypatch.setattr(service, "python_candidates_for_component", discover)
    dialog = _dialog(qtbot, service)
    dialog.refresh_candidates()
    try:
        qtbot.waitUntil(entered.is_set)
        dialog.close()
    finally:
        release.set()
    _wait_discovery(qtbot, dialog)
    assert stopped.is_set() and dialog.candidates_table.rowCount() == 0
    assert service.load_policy()["cv.runtime"]["custom_path"] == ""


def test_language_change_retranslates_candidate_status_and_controls(qtbot, service, monkeypatch):
    monkeypatch.setattr(service, "python_candidates_for_component", lambda *_args, **_kwargs: (ProbeResult("valid", "python", "3.12"),))
    dialog = _dialog(qtbot, service)
    dialog.refresh_candidates()
    _wait_discovery(qtbot, dialog)
    dialog.candidates_table.selectRow(0)
    monkeypatch.setattr(dialog, "tr", lambda text: "translated:" + text)
    QCoreApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert dialog.candidates_table.horizontalHeaderItem(0).text() == "translated:Путь к Python"
    assert dialog.candidates_table.item(0, 2).text() == "translated:Подходит"
    assert dialog.path_edit.accessibleName() == "translated:Путь к Python"
    assert dialog.select_button.text() == "translated:Использовать Python"
    assert dialog.select_button.isEnabled()
    assert dialog.candidates_table.item(0, 0).text() == "python"


def test_normal_tab_mode_opens_python_picker_and_persists_selection(qtbot, service, tmp_path, monkeypatch):
    actual = str(tmp_path / "python.exe")
    monkeypatch.setattr(service, "python_candidates_for_component", lambda *_args, **_kwargs: (ProbeResult("valid", actual, "3.12"),))
    monkeypatch.setattr(service, "refresh_status", lambda **_kwargs: _snapshot(service))
    tab = _tab(qtbot, service, monkeypatch)
    assert not tab.advanced_checkbox.isChecked() and not tab.dependencies_table.isColumnHidden(8)
    button = tab.dependencies_table.cellWidget(0, 8)
    assert button.isVisible() and button.isEnabled()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    dialog = tab.findChild(RuntimePythonEnvironmentDialog, "runtimePythonEnvironmentDialog")
    assert dialog is not None and not dialog.isModal()
    _wait_discovery(qtbot, dialog)
    dialog.candidates_table.selectRow(0)
    qtbot.mouseClick(dialog.select_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not tab._status_job.is_running)
    assert tab._snapshot.components[0].custom_path == actual
    assert tab._snapshot.components[0].selected_source == SOURCE_CUSTOM


def test_tab_refresh_probes_on_worker_and_publishes_on_gui(qtbot, service, monkeypatch):
    calls, saves, notifications = [], [], []

    def refresh(**kwargs):
        calls.append((threading.get_ident(), kwargs))
        kwargs["cancel_check"]()
        return _snapshot(service)

    save = service.state_store.save

    def save_snapshot(snapshot):
        saves.append(threading.get_ident())
        save(snapshot)

    monkeypatch.setattr(service, "refresh_status", refresh)
    monkeypatch.setattr(service.state_store, "save", save_snapshot)
    service.subscription_hub.subscribe(lambda _snapshot: notifications.append(threading.get_ident()))
    tab = _tab(qtbot, service, monkeypatch)
    qtbot.mouseClick(tab.refresh_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not tab._status_job.is_running)
    assert calls[0][0] != threading.get_ident()
    assert calls[0][1]["save"] is False and calls[0][1]["notify"] is False
    assert saves == notifications == [threading.get_ident()]
    assert tab.install_local_button.isEnabled()


@pytest.mark.parametrize("source", [SOURCE_GLOBAL, SOURCE_CUSTOM])
def test_python_source_combo_cancel_keeps_persisted_source(qtbot, service, monkeypatch, source):
    monkeypatch.setattr(service, "python_candidates_for_component", lambda *_args, **_kwargs: (ProbeResult("valid", "python", "3.12"),))
    tab = _tab(qtbot, service, monkeypatch)
    combo = tab.dependencies_table.cellWidget(0, 2)
    combo.setCurrentIndex(combo.findData(source))
    dialog = tab.findChild(RuntimePythonEnvironmentDialog, "runtimePythonEnvironmentDialog")
    assert dialog is not None and dialog.isVisible()
    _wait_discovery(qtbot, dialog)
    qtbot.mouseClick(dialog.cancel_button, Qt.MouseButton.LeftButton)
    assert service.load_policy()["cv.runtime"]["selected_source"] == SOURCE_LOCAL
    assert combo.currentData() == SOURCE_LOCAL


def test_tab_policy_edit_supersedes_active_refresh_before_publication(qtbot, service, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls, published = [], []

    def refresh(**kwargs):
        snapshot = _snapshot(service)
        calls.append(snapshot.components[0].enabled)
        if len(calls) == 1:
            entered.set()
            assert release.wait(5)
        return snapshot

    monkeypatch.setattr(service, "refresh_status", refresh)
    service.subscription_hub.subscribe(lambda snapshot: published.append(snapshot.components[0].enabled))
    tab = _tab(qtbot, service, monkeypatch)
    qtbot.mouseClick(tab.refresh_button, Qt.MouseButton.LeftButton)
    try:
        qtbot.waitUntil(entered.is_set)
        checkbox = tab.dependencies_table.cellWidget(0, 0)
        checkbox.setFocus()
        qtbot.keyClick(checkbox, Qt.Key.Key_Space)
        assert not service.load_policy()["cv.runtime"]["enabled"]
    finally:
        release.set()
    qtbot.waitUntil(lambda: calls == [True, False] and not tab._status_job.is_running)
    assert published == [False]
    assert not tab.dependencies_table.cellWidget(0, 0).isChecked()
    assert not service.state_store.load().components[0].enabled


def test_tab_cancel_does_not_restart_or_publish_finished_probe(qtbot, service, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []

    def refresh(**_kwargs):
        calls.append(True)
        entered.set()
        assert release.wait(5)
        return _snapshot(service)

    monkeypatch.setattr(service, "refresh_status", refresh)
    tab = _tab(qtbot, service, monkeypatch)
    qtbot.mouseClick(tab.refresh_button, Qt.MouseButton.LeftButton)
    try:
        qtbot.waitUntil(entered.is_set)
        qtbot.mouseClick(tab.refresh_button, Qt.MouseButton.LeftButton)
    finally:
        release.set()
    qtbot.waitUntil(lambda: not tab._status_job.is_running)
    assert calls == [True] and not service.state_store.path.exists()
    assert tab.status_label.text() == tab.tr("Проверка отменена.")


def test_deleted_tab_retains_job_until_cooperative_stop_without_publishing(qtbot, service, monkeypatch):
    entered, release, stopped = threading.Event(), threading.Event(), threading.Event()

    def refresh(**kwargs):
        entered.set()
        assert release.wait(5)
        try:
            kwargs["cancel_check"]()
        except Exception:
            stopped.set()
            raise
        return _snapshot(service)

    monkeypatch.setattr(service, "refresh_status", refresh)
    tab = _tab(qtbot, service, monkeypatch, register=False)
    qtbot.mouseClick(tab.refresh_button, Qt.MouseButton.LeftButton)
    registry = _job_registry()
    try:
        qtbot.waitUntil(entered.is_set)
        tab.deleteLater()
        qtbot.waitUntil(lambda: not isValid(tab))
    finally:
        release.set()
    qtbot.waitUntil(lambda: stopped.is_set() and not registry.jobs)
    assert not service.state_store.path.exists()


def test_bulk_selection_pins_compatible_python_per_component(qtbot, service, tmp_path, monkeypatch):
    service.manifest = RuntimeDependencyManifest((
        _component("python.automation"), _component(),
        _component("disabled.runtime", enabled=False), _component("tool.runtime", executable=True),
    ))
    calls = []
    python_path = str(tmp_path / "base-python.exe")
    cv_path = str(tmp_path / "cv-python.exe")

    def discover(component_id, **kwargs):
        calls.append((component_id, threading.get_ident()))
        kwargs["cancel_check"]()
        if component_id == "cv.runtime":
            return (ProbeResult("broken", python_path, "3.12", "missing cv2"), ProbeResult("valid", cv_path, "3.12"))
        return (ProbeResult("valid", python_path, "3.12"),)

    def refresh(**kwargs):
        kwargs["cancel_check"]()
        snapshot = _snapshot(service)
        return replace(snapshot, components=tuple(
            replace(component, global_status="valid", detected_global_path="tool-executable")
            if component.id == "tool.runtime" else component
            for component in snapshot.components
        ))

    monkeypatch.setattr(service, "python_candidates_for_component", discover)
    monkeypatch.setattr(service, "refresh_status", refresh)
    tab = _tab(qtbot, service, monkeypatch)
    qtbot.mouseClick(tab.use_detected_globals_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: service.load_policy()["cv.runtime"]["selected_source"] == SOURCE_CUSTOM and not tab._status_job.is_running)
    policy = service.load_policy()
    assert policy["python.automation"]["custom_path"] == python_path
    assert policy["cv.runtime"]["custom_path"] == cv_path
    assert policy["tool.runtime"]["selected_source"] == SOURCE_GLOBAL
    assert policy["disabled.runtime"]["selected_source"] == SOURCE_LOCAL
    assert [component_id for component_id, _thread in calls] == ["python.automation", "cv.runtime"]
    assert all(thread != threading.get_ident() for _component_id, thread in calls)


def test_executable_path_action_retranslates_and_opens_file_picker(qtbot, service, monkeypatch):
    from gui import runtime_dependencies_tab as module

    service.manifest = RuntimeDependencyManifest((_component("ffmpeg", executable=True),))
    monkeypatch.setattr(service, "load_snapshot", lambda: _snapshot(service))
    monkeypatch.setattr(service, "refresh_status", lambda **_kwargs: _snapshot(service))
    picked = []
    monkeypatch.setattr(module.QFileDialog, "getOpenFileName",
                        lambda *args: (picked.append(args) or ("", "")))
    tab = _tab(qtbot, service, monkeypatch)
    tab.advanced_checkbox.setChecked(True)
    monkeypatch.setattr(tab, "tr", lambda text: "translated:" + text)
    QCoreApplication.sendEvent(tab, QEvent(QEvent.Type.LanguageChange))
    button = tab.dependencies_table.cellWidget(0, 8)
    assert button.text() == ""
    assert button.accessibleName() == "translated:Выбрать исполняемый файл зависимости"
    assert button.property("compactIconGlyph") == "file-open"
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert len(picked) == 1
    assert picked[0][1] == "translated:Выберите исполняемый файл зависимости"


def test_yolo_disk_status_action_retranslates_without_changing_dispatch(qtbot, service, monkeypatch):
    from gui import yolo_models_tab as module

    monkeypatch.setattr(module, "RuntimeDependencyService", lambda **_kwargs: service)
    monkeypatch.setattr(service, "load_snapshot", lambda: _snapshot(service))
    monkeypatch.setattr(module.YoloModelsTab, "populate_models_table", lambda self: None)
    refreshed = []
    monkeypatch.setattr(module.YoloModelsTab, "refresh_models_status", lambda self: refreshed.append(True))
    tab = module.YoloModelsTab(service.settings_manager)
    qtbot.addWidget(tab)
    monkeypatch.setattr(tab, "tr", lambda text: "translated:" + text)
    QCoreApplication.sendEvent(tab, QEvent(QEvent.Type.LanguageChange))
    button = tab.refresh_status_button
    assert button.text() == ""
    assert button.accessibleName() == "translated:Обновить статус"
    assert "translated:Перепроверить наличие моделей на диске" in button.toolTip()
    assert button.property("compactIconGlyph") == "refresh"
    button.click()
    assert refreshed == [True]
