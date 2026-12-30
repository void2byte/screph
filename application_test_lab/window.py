"""Visible control panel backed by the shared Test Lab controller."""

from ui_common.compact_icons import set_compact_icon

from PySide6.QtCore import QT_TRANSLATE_NOOP

from pathlib import Path
import sys

from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from utils.app_paths import get_project_root
from ui_common.non_blocking_dialogs import show_non_blocking_dialog
from .control_server import TestLabControlServer
from .controller import LaunchSettings, TestLabController
from .model_preferences import ModelLimitsPreferences
from .plans import RunPlan, profile_scenarios
from .ui.catalog_panel import ScenarioPanel
from .ui.demonstrations_panel import DemonstrationsPanel
from .ui.options_panel import PlanOptionsPanel
from .ui.results_panel import ResultsPanel
from .ui.model_panel import ModelUsagePanel
from .ui.session_panel import SessionPanel
from .ui.style import STYLE, apply_palette
from .video_export import VideoExportQueue
from .verification_log import temporary_session_root


class _TestsController(TestLabController):
    """Keep the Developer Center test endpoint scoped to actual tests."""

    def catalog(self):
        from .demonstrations import DEMONSTRATIONS
        demos = {item.scenario_id for item in DEMONSTRATIONS}
        return {"scenarios": [item for item in super().catalog()["scenarios"]
                              if item["scenario_id"] not in demos]}

    def run(self, plan, *, report_path=None):
        allowed = {item["scenario_id"] for item in self.catalog()["scenarios"]}
        if set(plan.scenario_ids).difference(allowed):
            raise ValueError(self.tr("Запускайте демонстрации на отдельной странице «Демонстрации»."))
        super().run(plan, report_path=report_path)


class ApplicationTestLabWindow(QMainWindow):
    def __init__(self, *, project_root=None, session_root=None, control_file=None,
                 model_preferences=None, tests_only=False, parent=None):
        super().__init__(parent)
        self.tests_only = tests_only
        root = Path(project_root or get_project_root()).resolve(strict=True)
        session_root = Path(session_root or temporary_session_root(root)).resolve()
        settings = LaunchSettings(root, session_root / "config", session_root / "workspace")
        controller_type = _TestsController if tests_only else TestLabController
        self.controller = controller_type(settings, session_root=session_root, parent=self)
        self.video_exports = VideoExportQueue(project_root=root, parent=self)
        self.control_server = TestLabControlServer(self.controller,
            descriptor_path=Path(control_file or session_root / "control.json"),
            is_busy=lambda: self.video_exports.is_running, parent=self)
        self._closing = False
        self._close_dialog = None
        self.model_preferences = model_preferences or ModelLimitsPreferences()
        self._build_ui()
        if self.demonstrations is not None:
            self.demonstrations.set_recording_root(self.controller.settings.workspace_root)
        self.controller.state_changed.connect(self._state_changed)
        self.controller.event_received.connect(self._event)
        self.controller.process_output.connect(self._process_output)
        self.controller.error_received.connect(self._error)
        self.controller.report_saved.connect(self._report_saved)
        self.controller.process_finished.connect(self._process_finished)
        if self.demonstrations is not None:
            self.video_exports.status_changed.connect(self.demonstrations.set_export_status)
        self.control_server.listen()
        self._show_current(self.scenario_panel.current_id())
        self._state_changed(self.controller.state, self.controller.message)
        self.retranslate_ui()

    def show_demonstration(self, scenario_id: str):
        if self.demonstrations is None:
            raise ValueError(self.tr("Откройте отдельную страницу «Демонстрации»."))
        for index in range(self.demonstrations.list.count()):
            item = self.demonstrations.list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == scenario_id:
                self.demonstrations.list.setCurrentRow(index)
                self.tabs.setCurrentWidget(self.demonstrations)
                return
        raise ValueError('Unknown demonstration: ' + scenario_id)

    def _build_ui(self):
        self.setObjectName("applicationTestLabWindow")
        self.setWindowTitle(self.tr("Screph · Лаборатория тестов"))
        root = QWidget(self)
        root.setObjectName("applicationTestLabRoot")
        apply_palette(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(16, 14, 16, 14)
        header = QHBoxLayout()
        title = self.title_label = QLabel(self.tr("Лаборатория тестов Screph"), root)
        title.setObjectName("applicationTestLabTitle")
        font = QFont(title.font())
        font.setPointSize(max(12, font.pointSize() + 4))
        font.setBold(True)
        title.setFont(font)
        header.addWidget(title)
        self.state_label = QLabel(root)
        self.state_label.setObjectName("applicationTestLabState")
        header.addWidget(self.state_label, 1, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(header)
        controls = QHBoxLayout()
        self.run_button = QPushButton(self.tr("Запустить выбранные"), root)
        self.run_button.setObjectName("applicationTestLabRunButton")
        self.single_button = QPushButton(self.tr("Только этот тест"), root)
        self.single_button.setObjectName("applicationTestLabRunSingleButton")
        self.canvas_button = QPushButton(self.tr("Все тесты Canvas"), root)
        self.canvas_button.setObjectName("applicationTestLabRunCanvasButton")
        self.cancel_button = QPushButton(self.tr("Отменить набор"), root)
        self.cancel_button.setObjectName("applicationTestLabCancelButton")
        self.stop_button = QPushButton(self.tr("Закрыть Screph"), root)
        self.stop_button.setObjectName("applicationTestLabStopButton")
        self.run_button.clicked.connect(lambda: self._run(self.scenario_panel.selected_ids()))
        self.single_button.clicked.connect(lambda: self._run((self.scenario_panel.current_id(),)))
        self.canvas_button.clicked.connect(lambda: self._run(profile_scenarios("canvas")))
        self.cancel_button.clicked.connect(self.controller.cancel)
        self.stop_button.clicked.connect(self.controller.shutdown)
        for button in (self.run_button, self.single_button, self.canvas_button, self.cancel_button, self.stop_button):
            controls.addWidget(button)
        controls.addStretch()
        layout.addLayout(controls)
        self.splitter = QSplitter(Qt.Orientation.Horizontal, root)
        self.splitter.setChildrenCollapsible(False)
        self.scenario_panel = ScenarioPanel(self.splitter, include_demonstrations=not self.tests_only)
        self.scenario_panel.current_changed.connect(self._show_current)
        self.scenario_panel.selection_changed.connect(self._sync_controls)
        right = QWidget(self.splitter)
        right_layout = QVBoxLayout(right)
        self.details_title = QLabel(right)
        self.details_title.setObjectName("applicationTestLabSectionTitle")
        self.details_text = QLabel(right)
        self.details_text.setWordWrap(True)
        right_layout.addWidget(self.details_title)
        right_layout.addWidget(self.details_text)
        self.progress = QProgressBar(right)
        self.progress.setValue(0)
        right_layout.addWidget(self.progress)
        self.tabs = QTabWidget(right)
        self.options = PlanOptionsPanel(self.tabs)
        self.options.model_limits.load(self.model_preferences.load())
        self.options.model_limits.limits_changed.connect(self._persist_model_limits)
        self.demonstrations = None if self.tests_only else DemonstrationsPanel(self.tabs)
        if self.demonstrations is not None:
            self.demonstrations.set_model_limits_provider(self.options.model_limits.limits)
        self.results = ResultsPanel(self.tabs)
        self.models = ModelUsagePanel(self.tabs)
        self.results.replay_requested.connect(self._replay)
        if self.demonstrations is not None:
            self.demonstrations.plan_requested.connect(self._run_demonstration)
        self.run_log = QPlainTextEdit(self.tabs)
        self.run_log.setReadOnly(True)
        self.run_log.setMaximumBlockCount(3000)
        self.process_log = QPlainTextEdit(self.tabs)
        self.process_log.setReadOnly(True)
        self.process_log.setMaximumBlockCount(8000)
        self.session_panel = SessionPanel(self.controller.settings, self.control_server.descriptor_path, self.tabs)
        self.session_panel.settings_changed.connect(self._configure)
        self.session_panel.launch_requested.connect(self._launch)
        for widget, label in ((self.options, QT_TRANSLATE_NOOP("ApplicationTestLabWindow", "Настройки")),
                              (self.demonstrations, QT_TRANSLATE_NOOP("ApplicationTestLabWindow", "Демонстрации")),
                              (self.results, QT_TRANSLATE_NOOP("ApplicationTestLabWindow", "Результаты")),
                              (self.models, QT_TRANSLATE_NOOP("ApplicationTestLabWindow", "Расход моделей")),
                              (self.run_log, QT_TRANSLATE_NOOP("ApplicationTestLabWindow", "Ход тестов")), (self.process_log, QT_TRANSLATE_NOOP("ApplicationTestLabWindow", "Вывод Screph")),
                              (self.session_panel, QT_TRANSLATE_NOOP("ApplicationTestLabWindow", "Сессия и агент"))):
            if widget is not None:
                self.tabs.addTab(widget, self.tr(label))
        right_layout.addWidget(self.tabs, 1)
        self.report_label = QLineEdit(right)
        self.report_label.setReadOnly(True)
        self.report_label.setObjectName("applicationTestLabReportPath")
        self.report_label.setPlaceholderText(self.tr("Здесь появится путь к отчёту"))
        right_layout.addWidget(self.report_label)
        self.splitter.addWidget(self.scenario_panel)
        self.splitter.addWidget(right)
        self.splitter.setSizes([440, 720])
        layout.addWidget(self.splitter, 1)
        files = QHBoxLayout()
        self.load_button = QPushButton(root)
        self.save_button = QPushButton(root)
        set_compact_icon(self.load_button, self.tr("Открыть план запуска тестов…"), glyph="folder-open")
        set_compact_icon(self.save_button, self.tr("Сохранить план запуска тестов…"), glyph="save")
        self.load_button.clicked.connect(self._load_plan)
        self.save_button.clicked.connect(self._save_plan)
        files.addWidget(self.load_button)
        files.addWidget(self.save_button)
        header.insertLayout(1, files)
        self.setCentralWidget(root)
        # Move the header block before Run in the ring. Merely linking Save to
        # Run leaves that pair across the old tail boundary, where newly built
        # scenario editors would otherwise be inserted between them.
        QWidget.setTabOrder(self.run_button, self.load_button)
        QWidget.setTabOrder(self.load_button, self.save_button)
        QWidget.setTabOrder(self.save_button, self.run_button)
        self.setStyleSheet(STYLE)
        for button in self.findChildren(QPushButton):
            button.ensurePolished()
            button.setMinimumWidth(button.sizeHint().width())
        self.resize(1280, 840)

    def _configure(self):
        try:
            self.controller.configure(self.session_panel.settings())
        except Exception as error:
            self._error(str(error))

    def _replay(self, scenario_id):
        from .replay import replay_plan
        try:
            if self.controller.is_running:
                raise RuntimeError(self.tr("Дождитесь завершения текущего набора."))
            plan = replay_plan(self.controller.report, scenario_id=scenario_id)
            self._validate_visible_plan(plan)
            self.options.load_plan(plan)
            self.controller.run(plan)
        except Exception as error:
            self._error(str(error))

    def _launch(self):
        try:
            self.controller.configure(self.session_panel.settings())
            self.controller.launch()
        except Exception as error:
            self._error(str(error))

    def _run(self, ids):
        try:
            if not self.controller.session.is_process_running:
                self.controller.configure(self.session_panel.settings())
            self.controller.run(self.options.plan(ids))
        except Exception as error:
            self._error(str(error))

    def _run_demonstration(self, plan: RunPlan):
        try:
            self._validate_visible_plan(plan)
            if not self.controller.session.is_process_running:
                self.controller.configure(self.session_panel.settings())
            self.controller.run(plan)
        except Exception as error:
            self._error(str(error))

    def _show_current(self, scenario_id):
        definition = self.scenario_panel.definitions.get(scenario_id)
        if definition is None:
            return
        self.details_title.setText(QCoreApplication.translate("ApplicationTestLabCatalog", definition.title))
        self.details_text.setText(QCoreApplication.translate("ApplicationTestLabCatalog", definition.description))
        self.options.show_scenario(scenario_id)
        self._sync_controls()

    def _sync_controls(self):
        controller = self.controller
        available = not controller.is_running and controller.state in {"stopped", "ready"}
        self.run_button.setEnabled(available and bool(self.scenario_panel.selected_ids()))
        self.single_button.setEnabled(available and bool(self.scenario_panel.current_id()))
        self.canvas_button.setEnabled(available)
        self.cancel_button.setEnabled(controller.is_running)
        self.stop_button.setEnabled(controller.session.is_process_running)
        self.options.setEnabled(available)
        if self.demonstrations is not None:
            self.demonstrations.set_running(not available)
        self.scenario_panel.setEnabled(available)
        self.load_button.setEnabled(available)
        self.save_button.setEnabled(available)
        self.session_panel.set_running(controller.session.is_process_running or controller.is_running)

    def _state_changed(self, _state, message):
        self.state_label.setText(message)
        self._sync_controls()

    def _event(self, event):
        name = event.get("event")
        if name == "demo_editor_document" and self.demonstrations is not None:
            self._record_live_document(event)
        elif name == "demo_editor_gesture" and self.demonstrations is not None:
            try:
                self.demonstrations.editor.record_gesture(event)
                self.run_log.appendPlainText(f"Gesture saved: {event['scene']}")
            except Exception as exc:
                self.demonstrations.editor.show_error(exc)
                self._error(
                    self.tr("Записанный жест не сохранён: {error}").format(error=exc),
                    diagnostic=f"Could not save the recorded gesture: {exc}",
                )
        if name == "model_usage":
            usage = event["usage"]
            self.models.update_usage(usage)
            self._persist_reviewed_model_limits(usage)
        if name == "plan_queued":
            plan = RunPlan.from_document(event["plan"])
            self.options.load_plan(plan)
            item = self.scenario_panel.items.get(plan.scenario_ids[0])
            if item is not None:
                self.scenario_panel.tree.setCurrentItem(item)
            self.options.show_scenario(self.scenario_panel.current_id())
            self.scenario_panel.select_ids(plan.scenario_ids)
            self.results.reset()
            self.models.update_usage({})
            self.run_log.clear()
            self.report_label.clear()
            self.progress.setValue(0)
            for key in plan.scenario_ids:
                self.scenario_panel.set_result(key, "queued")
        elif name == "scenario_started":
            self.scenario_panel.set_result(event["scenario_id"], "running")
            self.progress.setValue(int(100 * (event["index"] - 1) / event["total"]))
            self.progress.setFormat(f'{event["index"]}/{event["total"]} · {event["scenario_id"]}')
            self.run_log.appendPlainText(f'▶ {event["scenario_id"]} · {event.get("iteration", 1)}')
        elif name == "scenario_progress":
            self.run_log.appendPlainText(event.get("message", ""))
        elif name == "scenario_completed":
            result = event["result"]
            for gesture in (result.get("evidence", {}).get("demo_editor_gestures", [])
                            if self.demonstrations is not None else []):
                try:
                    self.demonstrations.editor.record_gesture({"scenario_id": result["scenario_id"], **gesture})
                except Exception as exc:
                    self._error(
                        self.tr("Записанный жест не сохранён: {error}").format(error=exc),
                        diagnostic=f"Could not save the recorded gesture: {exc}",
                    )
            self.results.add_result(result)
            self.scenario_panel.set_result(result["scenario_id"], result["status"])
            self.run_log.appendPlainText(f'{result["status"]}: {result["scenario_id"]} · {result["summary"]}')
        self._sync_controls()

    def _record_live_document(self, event):
        from .demo_document_protocol import validate_document_request_id
        try:
            request_id = validate_document_request_id(event.get("request_id"))
            identity = event["scenario_id"]
        except (ValueError, KeyError) as error:
            self._error(str(error))
            return
        try:
            document = self.demonstrations.editor.record_document(event)
        except Exception as error:
            self.demonstrations.editor.show_error(error)
            self._error(str(error))
            response = {"error": (str(error) or type(error).__name__)[:2000]}
        else:
            response = {"document": document}
        try:
            self.controller.acknowledge_demo_document(request_id, identity, **response)
        except Exception as error:
            self._error(
                self.tr("Подтверждение сохранения не доставлено: {error}").format(error=error),
                diagnostic=f"Could not deliver the save confirmation: {error}",
            )

    def _report_saved(self, report, path):
        self.models.update_usage(report.get("model_usage") or {})
        self.report_label.setText(path)
        self.progress.setValue(100)
        self.progress.setFormat(self.tr("Пройдено: {passed} · ошибок: {failed} · пропущено: {skipped}").format(
            passed=report.get("passed", 0), failed=report.get("failed", 0), skipped=report.get("skipped", 0)))
        self.tabs.setCurrentWidget(self.results)
        self.video_exports.enqueue_report(report)

    def _process_output(self, channel, text):
        for line in text.splitlines():
            self.process_log.appendPlainText(f"[{channel}] {line}")

    def _error(self, message, *, diagnostic=None):
        self.run_log.appendPlainText(f"Error: {diagnostic if diagnostic is not None else message}")
        self.state_label.setToolTip(message)
        self.tabs.setCurrentWidget(self.run_log)
        self._sync_controls()

    def _persist_model_limits(self, limits) -> None:
        try:
            self.model_preferences.save(limits)
        except Exception as error:
            self._error(str(error))

    def _persist_reviewed_model_limits(self, usage) -> None:
        if not isinstance(usage, dict) or not any(
                item.get("action") == "continue" for item in usage.get("reviews", ()) if isinstance(item, dict)):
            return
        try:
            from .model_budget import ModelLimits
            limits = ModelLimits.from_document(usage.get("limits") or {})
        except (TypeError, ValueError):
            return
        self.options.model_limits.load(limits)
        self._persist_model_limits(limits)

    def _choose_plan_file(self, *, save):
        dialog = QFileDialog(self)
        dialog.setNameFilter("Test plan (*.json)")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave if save else QFileDialog.AcceptMode.AcceptOpen)
        dialog.setFileMode(QFileDialog.FileMode.AnyFile if save else QFileDialog.FileMode.ExistingFile)
        dialog.setDefaultSuffix("json")
        dialog.fileSelected.connect(self._write_plan if save else self._read_plan)
        show_non_blocking_dialog(dialog)

    def _load_plan(self):
        self._choose_plan_file(save=False)

    def _save_plan(self):
        self._choose_plan_file(save=True)

    def _write_plan(self, path):
        try:
            self.options.plan(self.scenario_panel.selected_ids()).save(Path(path))
        except Exception as error:
            self._error(str(error))

    def _read_plan(self, path):
        try:
            plan = RunPlan.load(Path(path))
            self._validate_visible_plan(plan)
            self.options.load_plan(plan)
            self.scenario_panel.select_ids(plan.scenario_ids)
            self.options.show_scenario(self.scenario_panel.current_id())
        except Exception as error:
            self._error(str(error))

    def _validate_visible_plan(self, plan):
        if self.tests_only and set(plan.scenario_ids).difference(self.scenario_panel.definitions):
            raise ValueError(self.tr("Запускайте демонстрации на отдельной странице «Демонстрации»."))

    def _process_finished(self, _exit_code):
        if self._closing:
            QTimer.singleShot(0, self.close)

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Screph · Лаборатория тестов"))
        self.title_label.setText(self.tr("Лаборатория тестов Screph"))
        self.run_button.setText(self.tr("Запустить выбранные"))
        self.single_button.setText(self.tr("Только этот тест"))
        self.canvas_button.setText(self.tr("Все тесты Canvas"))
        self.cancel_button.setText(self.tr("Отменить набор"))
        self.stop_button.setText(self.tr("Закрыть Screph"))
        set_compact_icon(self.load_button, self.tr("Открыть план запуска тестов…"), glyph="folder-open")
        set_compact_icon(self.save_button, self.tr("Сохранить план запуска тестов…"), glyph="save")
        self.report_label.setPlaceholderText(self.tr("Здесь появится путь к отчёту"))
        for panel, text in ((self.options, self.tr("Настройки")), (self.demonstrations, self.tr("Демонстрации")),
                            (self.results, self.tr("Результаты")), (self.models, self.tr("Расход моделей")),
                            (self.run_log, self.tr("Ход тестов")), (self.process_log, self.tr("Вывод Screph")),
                            (self.session_panel, self.tr("Сессия и агент"))):
            if panel is not None:
                self.tabs.setTabText(self.tabs.indexOf(panel), text)
        for panel in (self.scenario_panel, self.options, self.demonstrations, self.results, self.models, self.session_panel):
            if panel is not None:
                panel.retranslate_ui()
        self._show_current(self.scenario_panel.current_id())
        for button in self.findChildren(QPushButton):
            button.setMinimumWidth(button.sizeHint().width())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "save_button"):
            self.retranslate_ui()

    def closeEvent(self, event):
        if self.video_exports.is_running:
            event.ignore()
            if self.demonstrations is not None:
                self.demonstrations.set_export_status("waiting_close")
                self.tabs.setCurrentWidget(self.demonstrations)
            return
        if self.controller.session.is_process_running:
            event.ignore()
            if self._closing or self._close_dialog is not None:
                return
            box = QMessageBox(self)
            box.setWindowTitle(self.tr("Закрыть лабораторию"))
            box.setText(self.tr("Запущенный тестовый процесс Screph тоже будет закрыт. Продолжить?"))
            box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            box.setDefaultButton(QMessageBox.StandardButton.No)
            self._close_dialog = box
            def chosen(result):
                self._close_dialog = None
                if result == QMessageBox.StandardButton.Yes:
                    self._closing = True
                    self.controller.shutdown()
            box.finished.connect(chosen)
            show_non_blocking_dialog(box)
            return
        self.control_server.close()
        event.accept()


def run_application_test_lab(*, project_root=None, session_root=None, control_file=None) -> int:
    from ui_common.qt_application import create_application

    app = QApplication.instance() or create_application(sys.argv)
    app.setApplicationName("Screph Application Test Lab")
    window = ApplicationTestLabWindow(project_root=project_root, session_root=session_root, control_file=control_file)
    window.show()
    try:
        return int(app.exec())
    finally:
        window.control_server.close()
