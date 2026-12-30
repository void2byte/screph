"""Project delivery switch and read-only CV source inspection."""
from __future__ import annotations

from ui_common import notifications

import json
from pathlib import Path
import threading

from PySide6.QtCore import QEvent, QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from runtime.qt_jobs import QtJobController
from .contracts import CVCodeError, digest
from .emitter import generate_bundle
from .materialization import materialize_bundle
from .panel_capture import CVCodePreview, capture_panel_preview
from .verification import create_verification


class CVDeliveryBar(QWidget):
    def __init__(self, panel, main_window):
        super().__init__(panel)
        self.setObjectName("CVDeliveryBar")
        self.panel = panel
        self.main_window = main_window
        manager = getattr(main_window, "data_manager", None)
        if manager is None:
            manager = getattr(getattr(main_window, "canvas_controller", None), "data_manager", None)
        self.state = getattr(manager, "cv_delivery_state", None)
        self._mark_dirty = getattr(main_window, "mark_dirty", None)
        self._schedule_save = getattr(manager, "trigger_auto_save", None)
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 2, 4, 2)
        row = QHBoxLayout()
        self.label = QLabel(self)
        self.parameters = QRadioButton(self)
        self.parameters.setObjectName("CVDeliveryParameters")
        self.code = QRadioButton(self)
        self.code.setObjectName("CVDeliveryCode")
        self.group = QButtonGroup(self)
        self.group.addButton(self.parameters)
        self.group.addButton(self.code)
        self.open_button = QPushButton(self)
        self.open_button.setObjectName("CVOpenCode")
        for widget in (self.label, self.parameters, self.code):
            row.addWidget(widget)
        row.addStretch()
        root.addLayout(row)
        root.addWidget(self.open_button)
        self.parameters.clicked.connect(lambda: self._set_mode("parameters"))
        self.code.clicked.connect(lambda: self._set_mode("code"))
        self.open_button.clicked.connect(self.open_code)
        if self.state is not None:
            panel.bind_external_signal(self.state.changed, self._profile_changed)
            self._profile_changed(self.state.profile)
        editable = self.state is not None and callable(self._mark_dirty) and callable(self._schedule_save)
        self.parameters.setEnabled(editable)
        self.code.setEnabled(editable)
        self.retranslate_ui()

    def _set_mode(self, mode):
        if self.state is not None and self.state.profile.mode != mode:
            self.state.set_mode(mode)
            self._mark_dirty()
            self._schedule_save()

    def _profile_changed(self, profile):
        with QSignalBlocker(self.parameters), QSignalBlocker(self.code):
            self.parameters.setChecked(profile.mode == "parameters")
            self.code.setChecked(profile.mode == "code")

    def open_code(self):
        try:
            preview = capture_panel_preview(self.panel)
            from ..settings_access import cv_settings_manager_for_panel
            settings = cv_settings_manager_for_panel(self.panel)
            dialog = CVCodeInspector(preview, settings_manager=settings, parent=self.panel)
            self.panel.register_owned_dialog(dialog)
            dialog.show()
        except (CVCodeError, ValueError, RuntimeError) as exc:
            notifications.warning(self, self.tr("Код обработки"), str(exc))

    def retranslate_ui(self):
        self.label.setText(self.tr("В документацию проекта:"))
        self.parameters.setText(self.tr("Параметры"))
        self.code.setText(self.tr("Код"))
        self.open_button.setText(self.tr("Открыть код"))
        self.code.setToolTip(self.tr("Сохранять исполнимые схемы и зависимости применённых результатов обработки. Неподдерживаемая операция блокирует отправку кода."))
        self.open_button.setToolTip(self.tr("Показать исходники текущей операции или схемы без изменения режима документации."))
        self.label.setAccessibleName(self.label.text())

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)


class CVCodeInspector(QDialog):
    """A frozen source viewer. Editable copies belong to the existing Screph Code."""
    def __init__(self, preview: CVCodePreview, *, settings_manager=None, parent=None):
        super().__init__(parent)
        self.setObjectName("CVCodeInspector")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(880, 680)
        self.preview = preview
        self.settings_manager = settings_manager
        self.bundle = None
        self.report = None
        self._working_root = None
        self._closed = False
        self._cancelled = threading.Event()
        self._service_holder = {}
        self._jobs = QtJobController(self)
        self._jobs.finished.connect(self._finished)
        self._jobs.idle.connect(self._idle)
        root = QVBoxLayout(self)
        self.scope_label = QLabel(self)
        self.scope_label.setWordWrap(True)
        self.identity = QLabel(preview.label, self)
        self.identity.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.scope_label)
        root.addWidget(self.identity)
        self.splitter = QSplitter(self)
        self.file_list = QListWidget(self.splitter)
        self.file_list.setObjectName("CVCodeFiles")
        self.source = QPlainTextEdit(self.splitter)
        self.source.setObjectName("CVCodeSource")
        self.source.setReadOnly(True)
        self.source.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 4)
        root.addWidget(self.splitter, 1)
        self.file_list.currentTextChanged.connect(self._show_file)
        launch = QHBoxLayout()
        self.open_editor = QPushButton(self)
        self.open_editor.setObjectName("CVOpenInScrephCode")
        self.open_editor.clicked.connect(self._open_working_copy)
        self.target = QComboBox(self)
        self.target.addItem("", "generated")
        self.target.addItem("", "working_copy")
        self.target.setObjectName("CVVerificationTarget")
        launch.addWidget(self.open_editor)
        launch.addWidget(self.target)
        root.addLayout(launch)
        runtime = QHBoxLayout()
        self.python_path = QLineEdit(self)
        self.python_path.setObjectName("CVVerificationPython")
        self.python_picker = QPushButton(self)
        self.python_picker.clicked.connect(self._choose_python)
        runtime.addWidget(self.python_path, 1)
        runtime.addWidget(self.python_picker)
        root.addLayout(runtime)
        controls = QHBoxLayout()
        self.verify_button = QPushButton(self)
        self.verify_button.setObjectName("CVVerifyCode")
        self.cancel_button = QPushButton(self)
        self.cancel_button.setObjectName("CVCancelVerification")
        self.verify_button.clicked.connect(self._verify)
        self.cancel_button.clicked.connect(self._cancel)
        controls.addWidget(self.verify_button)
        controls.addWidget(self.cancel_button)
        root.addLayout(controls)
        self.status = QPlainTextEdit(self)
        self.status.setObjectName("CVCodeStatus")
        self.status.setReadOnly(True)
        self.status.setMaximumHeight(125)
        root.addWidget(self.status)
        self.retranslate_ui()
        self._set_busy(True)
        subject = preview.subject
        def generate(_request, token):
            token.checkpoint()
            bundle = generate_bundle(subject)
            token.checkpoint()
            return bundle
        self._jobs.start("generate", generate)

    def _show_file(self, name):
        if self.bundle is not None:
            data = self.bundle.files.get(name, b"")
            if name == "verification-report.json" and self.report is not None:
                data = json.dumps(self.report, ensure_ascii=False, indent=2).encode("utf-8")
            if name.endswith(".so"):
                self.source.setPlainText(self.tr("Нативная зависимость: {name}\nРазмер: {size} байт\nSHA-256: {sha256}").format(
                    name=name, size=len(data), sha256=digest(data)))
                return
            self.source.setPlainText(data.decode("utf-8", errors="replace"))

    def _set_busy(self, busy):
        ready = self.bundle is not None and self.bundle.ready
        for widget in (self.open_editor, self.verify_button):
            widget.setEnabled(ready and not busy)
        self.cancel_button.setEnabled(busy)
        self.target.setEnabled(not busy)
        self.python_path.setEnabled(not busy)
        self.python_picker.setEnabled(not busy)

    def _workspace(self):
        from utils.app_paths import get_runtime_file
        return get_runtime_file("cv_code", self.preview.subject.package_name)

    def _open_working_copy(self):
        if self._jobs.is_running or self.bundle is None:
            return
        bundle, root = self.bundle, self._workspace() / "working"
        self._set_busy(True)
        def materialize(_request, token):
            token.checkpoint()
            result = materialize_bundle(bundle, root, preserve_edits=True)
            token.checkpoint()
            return result
        self._jobs.start("open_working_copy", materialize)

    def _choose_python(self):
        path, _filter = QFileDialog.getOpenFileName(self, self.tr("Python для проверки"), self.python_path.text())
        if path:
            self.python_path.setText(path)

    def _verify(self):
        if self._jobs.is_running or self.bundle is None:
            return
        if self.target.currentData() == "working_copy" and self._working_root is None:
            self.status.setPlainText(self.tr("Сначала откройте рабочую копию в Screph Code."))
            return
        from ide_interaction.codegen.runtime_launch import snapshot_runtime_dependency_settings
        settings = snapshot_runtime_dependency_settings(self.settings_manager)
        explicit_python = self.python_path.text().strip()
        bundle, preview, base = self.bundle, self.preview, self._workspace()
        candidate = self._working_root if self.target.currentData() == "working_copy" else None
        holder, cancelled = self._service_holder, self._cancelled
        cancelled.clear()
        self._set_busy(True)
        self.status.setPlainText(self.tr("Выполняется проверка замороженных файлов и входного растра…"))
        def verify(_request, token):
            from ide_interaction.codegen.runtime_launch import build_python_final_code_launch_spec
            token.checkpoint()
            generated = base / "generated" / bundle.manifest["bundle_digest"][:12]
            materialize_bundle(bundle, generated)
            executable = explicit_python or build_python_final_code_launch_spec(
                (candidate or generated) / "verify_candidate.py", settings_manager=settings).executable
            work = base / "checks"
            work.mkdir(parents=True, exist_ok=True)
            token.checkpoint()
            service = create_verification(preview.subject, bundle, {"prepared-raster": preview.image},
                python_executable=executable, work_directory=work, candidate_directory=candidate)
            holder["service"] = service
            if cancelled.is_set():
                service.cancel()
            try:
                return service.run()
            finally:
                holder.pop("service", None)
        self._jobs.start("verify_working_copy" if candidate else "verify_generated", verify)

    def _cancel(self):
        self._cancelled.set()
        service = self._service_holder.get("service")
        if service is not None:
            service.cancel()
        self._jobs.cancel("CV inspector cancelled")

    def _finished(self, result):
        if self._closed:
            return
        if not result.ok:
            self.status.setPlainText(result.error.message if result.error else str(result.status))
            return
        if result.request.operation == "generate":
            self.bundle = result.value
            if self.bundle.ready:
                names = sorted(self.bundle.files, key=lambda n: (n != "pipeline.py", n))
                self.file_list.addItems(names)
                self.file_list.setCurrentRow(0)
                status = self.tr("Сгенерированный снимок. Эквивалентность ещё не проверена.")
                omitted = self.bundle.manifest.get("omitted_node_ids")
                if omitted:
                    status += "\n" + self.tr("Исключены шаги вне выбранных выходов: {nodes}").format(nodes=", ".join(omitted))
                self.status.setPlainText(status)
            else:
                self.status.setPlainText("\n".join(issue.code + ": " + issue.message for issue in self.bundle.issues))
        elif result.request.operation == "open_working_copy":
            from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
            self._working_root = Path(result.value["workspace_root"])
            name = self.file_list.currentItem().text() if self.file_list.currentItem() else "pipeline.py"
            if name not in result.value["paths"] or name.endswith(".so"):
                name = "pipeline.py"
            try:
                open_codegen_workspace_file(self._working_root, result.value["paths"][name],
                    settings_manager=self.settings_manager, parent=self)
                self.status.setPlainText(self.tr("Рабочая копия открыта в Screph Code. Изменения сохраняются отдельно от сгенерированного снимка."))
            except (RuntimeError, ValueError, OSError) as exc:
                self.status.setPlainText(str(exc))
        else:
            self.report = result.value
            if not self.file_list.findItems("verification-report.json", Qt.MatchFlag.MatchExactly):
                self.file_list.addItem("verification-report.json")
            self.status.setPlainText(self.tr("Результат проверки: {status}. Отчёт относится только к указанным в нём файлам, входам и окружению.").format(status=self.report["status"])
                + "\n" + self.report["report_path"]
                + ("\n" + self.report["issue"]["message"] if self.report.get("issue") else ""))
            self._show_file(self.file_list.currentItem().text())

    def _idle(self, _request):
        if not self._closed:
            self._set_busy(False)

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Код обработки — просмотр и проверка"))
        self.scope_label.setText(self.tr("Черновик на подготовленном входном растре: область и представление уже учтены. Документация проекта использует сохранённые применённые результаты обработки."))
        self.open_editor.setText(self.tr("Открыть в Screph Code"))
        self.target.setItemText(0, self.tr("Сгенерированный снимок"))
        self.target.setItemText(1, self.tr("Рабочая копия Screph Code"))
        self.python_path.setPlaceholderText(self.tr("Окружение Final Code или явно выбранный Python"))
        self.python_picker.setText(self.tr("Выбрать Python…"))
        self.verify_button.setText(self.tr("Проверить эквивалентность"))
        self.cancel_button.setText(self.tr("Отмена"))
        self.source.setAccessibleName(self.tr("Исходный код, только чтение"))
        current = self.file_list.currentItem()
        if current is not None and current.text().endswith(".so"):
            self._show_file(current.text())

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def closeEvent(self, event):
        self._closed = True
        self._cancel()
        self._jobs.shutdown()
        super().closeEvent(event)

    def reject(self):
        self.close()
