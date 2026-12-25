"""A real Code turn creates a personal UI using the delivered source-free CDK."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox
from shiboken6 import isValid

from .journeys.base import LiveJourneyExecution, PrerequisiteUnavailable
from .journeys.codegen_codex import _native_ids, _usage, _worker_stopped
from .runtime_cleanup import register_runtime_cleanup


SCENARIO_ID = "plugins.agent-authoring.external"
OBJECTIVE = (
    "Создай в окне расширений простой интерфейс счётчика. Начальное значение 0; "
    "кнопка «Добавить» увеличивает его на один. Корневой QWidget должен иметь "
    "objectName pluginLabCounter, QPushButton — pluginLabIncrement, QLabel со "
    "значением — pluginLabCount. После двух нажатий QLabel должен показывать 2. "
    "Используй только поставленный CDK и файлы этой папки. Сохрани идентификатор "
    "и entry point манифеста. Добавь краткое описание реализации и использованных "
    "контрактов в AUTHORING_REPORT.md. Не подключай плагин и не запускай приложение; "
    "его подключение и реальные нажатия проверит пользователь."
)


class _AuthoringCleanup:
    """Drain native Code and the actual windows without joining in the GUI."""
    def __init__(self, execution):
        self.execution = execution
        self.windows, self.workers = [], []
        self.deadline = None
        self.close_requested = False
        self.timed_out = False

    def cleanup_ready(self):
        if self.deadline is None:
            self.deadline = monotonic() + 45
            for worker in self.workers:
                if not _worker_stopped(worker):
                    worker.requestInterruption()
        workers_done = all(_worker_stopped(worker) for worker in self.workers)
        if workers_done and not self.close_requested:
            self.close_requested = True
            for window in reversed(self.windows):
                if isValid(window):
                    window.close()
        if workers_done and all(not isValid(window) for window in self.windows):
            return True
        if monotonic() >= self.deadline:
            self.timed_out = True
            self.execution.context.session_tainted = True
            return True
        return False

    def cleanup_evidence(self):
        return {"owner": "plugin_authoring", "timed_out": self.timed_out,
                "cleanup_complete": all(_worker_stopped(worker) for worker in self.workers)
                and all(not isValid(window) for window in self.windows)}

    def require_complete(self):
        if not self.cleanup_evidence()["cleanup_complete"]:
            raise RuntimeError("Plugin authoring owners did not drain before restoration")


def _capture(ex, widget, name):
    if not ex.parameters.get("screenshots", True):
        return ""
    path = ex.output / (name + ".png")
    if not widget.grab().save(str(path)):
        raise RuntimeError("Cannot capture live plugin authoring")
    return str(path)


def author_plugin(ex):
    from application_plugins.authoring import default_plugins_root
    from application_plugins.manager_widget import PluginManagerDialog, _CreateDialog
    from application_plugins.manifest import read_manifest
    from ide_interaction.codegen.agent_core.workspace_actions import get_codegen_llm_status
    from ide_interaction.codegen.gui.codegen_window import CodegenWindow
    from ide_interaction.codegen.editor_host.monaco_widget import inspect_monaco_widget_prerequisites

    if QApplication.platformName() != "windows":
        raise PrerequisiteUnavailable("Plugin authoring qualification requires the visible Windows Code UI")
    if not inspect_monaco_widget_prerequisites().ready_for_runtime:
        raise PrerequisiteUnavailable("Prepared Monaco and QtWebEngine assets are required")
    settings = ex.selector.settings_manager
    status = get_codegen_llm_status(settings_manager=settings, preferred_backend="codex")
    if not (status.get("available") and status.get("backend") == "codex"
            and status.get("kind") == "chatgpt" and status.get("model")):
        raise PrerequisiteUnavailable("A saved available ChatGPT Code profile and model are required")
    if ex.parameters.get("profile_id") and ex.parameters["profile_id"] != status.get("profile_id"):
        raise PrerequisiteUnavailable("Requested profile differs from the saved Code profile")
    ex.preserve_setting("codex_agent.use_desktop_ui", False)
    identity = "lab-counter-" + uuid4().hex[:12]
    root = default_plugins_root() / identity
    ex.check("Authoring reserves a new external personal folder", False, root.exists(), matches=not root.exists())
    main = ex.context.application.main_window
    action = main.findChild(QAction, "applicationPluginsAction")
    ex.check("Real Settings menu exposes the extension manager", True, action is not None, matches=action is not None)
    action.trigger()
    managers = lambda: [w for w in QApplication.topLevelWidgets()
                        if isinstance(w, PluginManagerDialog) and w.isVisible()]
    yield ex.wait(lambda: bool(managers()), "Extensions manager opens from the Settings menu", 15)
    manager = managers()[0]
    cleanup = _AuthoringCleanup(ex)
    cleanup.windows.append(manager)
    register_runtime_cleanup(ex, cleanup)
    ex.defer(cleanup.require_complete)
    yield ex.wait(lambda: manager.create_button.isEnabled(), "Plugin manager filesystem jobs finish", 30)
    before = set(w for w in QApplication.topLevelWidgets() if isinstance(w, CodegenWindow))
    dialog_evidence, errors = [], []
    operator = QTimer(ex)
    operator.setInterval(20)

    def fill_dialog():
        dialogs = [w for w in QApplication.topLevelWidgets() if isinstance(w, _CreateDialog) and w.isVisible()]
        if not dialogs:
            return
        operator.stop()
        dialog = dialogs[0]
        try:
            dialog.identity.setText(identity)
            dialog.title_edit.setText("Проверка авторства плагина")
            dialog.objective.setPlainText(OBJECTIVE)
            dialog.host.setCurrentIndex(dialog.host.findData("application"))
            dialog_evidence.append(_capture(ex, dialog, "plugin-create-dialog"))
            buttons = dialog.findChild(QDialogButtonBox)
            QTest.mouseClick(buttons.button(QDialogButtonBox.StandardButton.Ok), Qt.MouseButton.LeftButton)
        except Exception as error:
            errors.append(str(error))
            dialog.reject()

    operator.timeout.connect(fill_dialog)
    ex.defer(operator.stop)
    operator.start()
    QTest.mouseClick(manager.create_button, Qt.MouseButton.LeftButton)
    ex.check("The create dialog was completed through its actual controls", True,
             {"handled": bool(dialog_evidence), "errors": errors}, matches=bool(dialog_evidence) and not errors)
    windows = lambda: [w for w in QApplication.topLevelWidgets()
                       if isinstance(w, CodegenWindow) and w not in before and w.isVisible()]
    yield ex.wait(lambda: bool(windows()) or (not manager._jobs and not root.exists()),
                  "Creation prepares the CDK and opens a fresh Code task", 60)
    ex.check("Creation opened the Code task", True, bool(windows()), matches=bool(windows()))
    window = windows()[0]
    cleanup.windows.append(window)
    window.resize(1280, 840)
    yield ex.settle()
    widget = window.codegen_widget
    root = root.resolve(strict=True)
    ex.check("Code receives the newly prepared plugin workspace", str(root), widget.code_workspace_owner.binding()[0],
             matches=Path(widget.code_workspace_owner.binding()[0]).resolve() == root)
    draft = widget.chat_input.toPlainText()
    ex.check("The task contains the requested UI and no turn was sent automatically", True,
             {"has_objective": OBJECTIVE in draft, "worker": widget.agent_chat_controller.state.worker is not None},
             matches=OBJECTIVE in draft and widget.agent_chat_controller.state.worker is None)
    manifest = read_manifest(root)
    original_manifest_sha = manifest.sha256
    source = root / "plugin_src/plugin.py"
    before_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    ex.check("The installed CDK was delivered to the personal workspace", True,
             (root / "cdk/contract.json").is_file(), matches=(root / "cdk/contract.json").is_file())
    ex.final_evidence.update(plugin_path=str(root), plugin_id=identity,
                             cdk_contract_sha256=hashlib.sha256((root / "cdk/contract.json").read_bytes()).hexdigest(),
                             create_dialog_screenshots=dialog_evidence,
                             staged_task_screenshot=_capture(ex, window, "plugin-staged-code-task"))
    combo = widget.codegen_chat_backend_combo
    combo.setCurrentIndex(combo.findData("codex"))
    yield ex.settle()
    QTest.keyClick(widget.chat_input, Qt.Key.Key_Return)
    worker = widget.agent_chat_controller.state.worker
    ex.check("The explicit composer send creates a real Code worker", True, worker is not None, matches=worker is not None)

    cleanup.workers.append(worker)
    results = []
    worker.finished_signal.connect(results.append)
    yield ex.wait(lambda: bool(results) and _worker_stopped(worker), "Agent completes the plugin implementation",
                  ex.context.model_budget.limits.native_request_seconds + 30)
    result = results[-1]
    payload = dict(getattr(result, "payload", {}) or {})
    native_thread, native_turn = _native_ids(result)
    usage = _usage(result)
    ex.final_evidence.update(native_thread_id=native_thread, native_turn_id=native_turn,
                             usage=usage, saved_model=status["model"], saved_profile_id=status["profile_id"],
                             completed_screenshot=_capture(ex, window, "plugin-agent-completed"))
    ex.check("Agent reports a successful native Code turn", True,
             {"success": bool(getattr(result, "success", False)), "error": str(getattr(result, "error", ""))},
             matches=bool(getattr(result, "success", False)))
    actual_model = (payload.get("llm_metrics") or {}).get("model")
    ex.check("The requested saved model produced the changes", status["model"], actual_model,
             matches=actual_model == status["model"] and bool(native_thread and native_turn))
    ex.check("Usage is measured for the real turn", "complete, nonzero tokens", usage,
             matches=bool(usage.get("usage_complete")) and int(usage.get("total_tokens") or 0) > 0)
    current = read_manifest(root)
    after_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    ex.check("Agent changed the implementation and preserved its admission identity", True,
             {"source_changed": after_sha != before_sha, "manifest_unchanged": current.sha256 == original_manifest_sha},
             matches=after_sha != before_sha and current.sha256 == original_manifest_sha)
    ex.check("Agent documented the CDK implementation", True, (root / "AUTHORING_REPORT.md").is_file(),
             matches=(root / "AUTHORING_REPORT.md").is_file())
    receipt = {"format": "screph.plugin-authoring-qualification.v1", "plugin_path": str(root), "plugin_id": identity,
               "manifest_sha256": current.sha256, "source_sha256": after_sha,
               "native_thread_id": native_thread, "native_turn_id": native_turn,
               "saved_model": status["model"], "usage": usage, "connected": False}
    path = ex.output / "authoring-receipt.json"
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence.update(authoring_receipt=str(path), source_sha256=after_sha, connected=False)


def create(context, parameters=None, parent=None):
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters or {},
                                journey=author_plugin, parent=parent, manage_canvas=False)
