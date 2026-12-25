"""Modeless ROS tool: explicit connections, snapshots, and opt-in live CV."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from pathlib import Path
from copy import deepcopy

from PySide6.QtCore import QEvent, QIODevice, QSaveFile, Qt, QT_TRANSLATE_NOOP, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox,
    QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from runtime.qt_jobs import QtJobController
from settings_modules.history_ui_actions import user_settings_action
from ui_common.application_shutdown import application_shutdown_barrier
from ui_common.cleanup_notice import CleanupNotice
from ui_common.combobox import combo_item_enabled, set_combo_item_enabled
from ros_integration.settings_schema import MODES, QOS_PROFILES, RosConfig
from .preview import FramePreview


class RosIntegrationDialog(QDialog):
    def __init__(self, parent=None, *, settings_manager, service,
                 deliver_frame=None, load_frame=None, save_frame=None, export_workspace=None,
                 list_subjects=None, embedded=False, project_owner=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self._project_owner = project_owner
        self._project_owner_identity = None
        self._project_selection_generation = 0
        self._input_save_generation = 0
        self._project_selection_path = ""
        self._selected_project_receipt = None
        self._pending_input_save = None
        if project_owner is not None:
            from ros_integration.project_draft import project_owner_identity
            self._project_owner_identity = project_owner_identity(project_owner)
        self._embedded = embedded
        self.service = service
        self._deliver_frame = deliver_frame
        self._load_frame = load_frame
        self._save_frame = save_frame
        self._export_workspace = export_workspace
        self._list_subjects = list_subjects
        self._subject_rows = []
        self._shown_code_subject_owner = ""
        self._pending_code_subject_id = ""
        self._code_selection_valid = True
        self._frame = None
        self._connected = False
        self._live = False
        self._closing = False
        self._pending_config = None
        self._after_config = None
        self._operation = None
        self._user_cancelled = False
        self._received = 0
        self._published = 0
        self._presented_mode = None
        self._status_source = QT_TRANSLATE_NOOP("RosIntegrationDialog", "Готово")
        self._status_detail = ""
        self.setObjectName("rosIntegrationDialog")
        self.setModal(False)
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
        self.resize(920, 760)
        self.jobs = QtJobController(self)
        self.jobs.finished.connect(self._finished)
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(80)
        self.poll_timer.timeout.connect(self._poll)
        self.close_timer = QTimer(self)
        self.close_timer.setInterval(25)
        self.close_timer.timeout.connect(self._finish_close)
        self._barrier = application_shutdown_barrier()
        self._barrier.retain(service, request_stop=service.request_stop,
                             is_stopped=lambda: service.cleanup_complete)
        self._barrier.watch_tasks(self, self._active_tasks, window=self)
        self._cleanup_notice = CleanupNotice(self, service.request_stop)
        self._build()
        self._load_config(service.config)
        if project_owner is not None:
            from ros_integration.project_draft import pending_program_config
            pending = pending_program_config(project_owner)
            if pending is not None:
                from dataclasses import replace
                from ros_integration.project_input import program_projection
                self._load_config(replace(service.config, node_input=pending.node_input, domain_id=pending.domain_id,
                                          **program_projection(pending)))
            self.project_path.setText(str(getattr(project_owner, "current_project_file_path", "") or ""))
        self.retranslate_ui()
        self._update_controls()
        if self.project_path.text().strip():
            self._refresh_subjects()

    def _button(self, name, callback):
        button = QPushButton(self)
        button.setObjectName(name)
        button.clicked.connect(callback)
        return button

    def _build(self):
        layout = QVBoxLayout(self)
        self.settings_group = QGroupBox(self)
        form = QFormLayout(self.settings_group)
        self.mode = QComboBox(self)
        self.mode.setObjectName("rosMode")
        for mode in MODES:
            self.mode.addItem("", mode)
        self.python = QLineEdit(self)
        self.python.setObjectName("rosPythonExecutable")
        self.python_browse = self._button("rosBrowsePython", self._browse_python)
        python_row = QWidget(self)
        python_layout = QHBoxLayout(python_row)
        python_layout.setContentsMargins(0, 0, 0, 0)
        python_layout.addWidget(self.python, 1)
        python_layout.addWidget(self.python_browse)
        self.domain = QSpinBox(self)
        self.domain.setObjectName("rosDomainId")
        self.domain.setRange(0, 232)
        self.qos = QComboBox(self)
        self.qos.setObjectName("rosQos")
        for qos in QOS_PROFILES:
            self.qos.addItem("", qos)
        self.output_qos = QComboBox(self)
        self.output_qos.setObjectName("rosOutputQos")
        for qos in QOS_PROFILES:
            self.output_qos.addItem("", qos)
        self.input_topic = QLineEdit(self)
        self.input_topic.setObjectName("rosInputTopic")
        self.image_topic = QLineEdit(self)
        self.image_topic.setObjectName("rosImageTopic")
        self.result_topic = QLineEdit(self)
        self.result_topic.setObjectName("rosResultTopic")
        self.project_path = QLineEdit(self)
        self.project_path.setObjectName("rosProjectPath")
        self.project_browse = self._button("rosBrowseProject", self._browse_project)
        project_row = QWidget(self)
        project_layout = QHBoxLayout(project_row)
        project_layout.setContentsMargins(0, 0, 0, 0)
        project_layout.addWidget(self.project_path, 1)
        project_layout.addWidget(self.project_browse)
        self.subject_id = QComboBox(self)
        self.subject_id.setEditable(True)
        self.subject_id.setObjectName("rosSubjectId")
        self.code_subject_id = QComboBox(self)
        self.code_subject_id.setObjectName("rosCodeSubjectId")
        self.subject_refresh = self._button("rosRefreshSubjects", self._refresh_subjects)
        subject_row = QWidget(self)
        subject_layout = QHBoxLayout(subject_row)
        subject_layout.setContentsMargins(0, 0, 0, 0)
        subject_layout.addWidget(self.subject_id, 1)
        subject_layout.addWidget(self.subject_refresh)
        self._form_rows = []
        for source, control in (
            (QT_TRANSLATE_NOOP("RosIntegrationDialog", "Уровень интеграции"), self.mode), (QT_TRANSLATE_NOOP(
                "RosIntegrationDialog",
                "Python среды ROS",
            ), python_row),
            ("ROS_DOMAIN_ID", self.domain), ("QoS", self.qos),
            (QT_TRANSLATE_NOOP("RosIntegrationDialog", "Входной топик изображения"), self.input_topic),
            (QT_TRANSLATE_NOOP("RosIntegrationDialog", "Выходной топик изображения"), self.image_topic),
            (QT_TRANSLATE_NOOP("RosIntegrationDialog", "Топик результатов JSON"), self.result_topic),
            (QT_TRANSLATE_NOOP("RosIntegrationDialog", "Сохранённый проект Screph"), project_row), (QT_TRANSLATE_NOOP(
                "RosIntegrationDialog",
                "Объект со схемой обработки",
            ), subject_row),
            (QT_TRANSLATE_NOOP("RosIntegrationDialog", "Сохранённый расчёт для Code"), self.code_subject_id),
            (QT_TRANSLATE_NOOP("RosIntegrationDialog", "QoS выходов программы"), self.output_qos),
        ):
            label = QLabel(self)
            label.setBuddy(control)
            form.addRow(label, control)
            self._form_rows.append((label, source, control))
        self.advanced_button = self._button("rosAdvancedSettings", self._update_controls)
        self.advanced_button.setCheckable(True)
        self.advanced_button.setChecked(self._embedded)
        self.advanced_button.setVisible(not self._embedded)
        form.addRow(self.advanced_button)
        settings_buttons = QHBoxLayout()
        self.apply_button = self._button("rosApplySettings", self._apply)
        self.connect_button = self._button("rosConnect", self._connect)
        self.disconnect_button = self._button("rosDisconnect", self._disconnect)
        settings_buttons.addWidget(self.apply_button)
        settings_buttons.addWidget(self.connect_button)
        settings_buttons.addWidget(self.disconnect_button)
        settings_buttons.addStretch()
        form.addRow(settings_buttons)
        self.apply_note = QLabel(self)
        self.apply_note.setWordWrap(True)
        form.addRow(self.apply_note)
        self.connection_label = QLabel(self)
        self.connection_label.setObjectName("rosConnectionState")
        self.connection_label.setWordWrap(True)
        form.addRow(self.connection_label)
        layout.addWidget(self.settings_group)
        from .node_input import RosNodeInputWidget
        self.node_input = RosNodeInputWidget(self)
        self.node_input.changed.connect(self._draft_changed)
        layout.addWidget(self.node_input)
        self.node_input_apply = self._button("rosApplyNodeInputToProject", self._apply_node_input)
        layout.addWidget(self.node_input_apply)
        self.program_target_note = QLabel(self)
        self.program_target_note.setObjectName("rosProgramTargetNote")
        self.program_target_note.setWordWrap(True)
        layout.addWidget(self.program_target_note)
        self.codegen_info = QLabel(self)
        self.codegen_info.setWordWrap(True)
        layout.addWidget(self.codegen_info)
        self.author_group = QGroupBox(self)
        author_form = QFormLayout(self.author_group)
        self.screph_executable = QLineEdit(self)
        self.screph_executable.setObjectName("rosScrephExecutable")
        self.screph_arguments = QPlainTextEdit(self)
        self.screph_arguments.setObjectName("rosScrephArguments")
        self.screph_arguments.setMaximumHeight(self.screph_arguments.fontMetrics().lineSpacing() * 4 + 16)
        self.author_executable_label = QLabel(self)
        self.author_executable_label.setBuddy(self.screph_executable)
        self.author_arguments_label = QLabel(self)
        self.author_arguments_label.setBuddy(self.screph_arguments)
        author_form.addRow(self.author_executable_label, self.screph_executable)
        author_form.addRow(self.author_arguments_label, self.screph_arguments)
        self.author_export_button = self._button("rosExportAuthorLaunch", self._export_author_launch)
        author_form.addRow(self.author_export_button)
        self.author_note = QLabel(self)
        self.author_note.setWordWrap(True)
        author_form.addRow(self.author_note)
        layout.addWidget(self.author_group)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.frames_splitter = splitter
        splitter.setChildrenCollapsible(False)
        left = QWidget(splitter)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.graph_group = QGroupBox(left)
        graph_layout = QVBoxLayout(self.graph_group)
        self.graph = QTreeWidget(self)
        self.graph.setObjectName("rosTopics")
        self.graph.setColumnCount(2)
        self.graph.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.graph.header().setStretchLastSection(True)
        self.graph.itemDoubleClicked.connect(self._select_topic)
        self.graph.itemSelectionChanged.connect(self._update_controls)
        self.graph_button = self._button("rosRefreshGraph", lambda: self._run("graph", self.service.topics))
        self.topic_button = self._button("rosUseImageTopic", self._use_selected_topic)
        self.node_topic_button = self._button("rosUseProgramInputTopic", self._use_program_input_topic)
        graph_layout.addWidget(self.graph, 1)
        graph_actions = QHBoxLayout()
        graph_actions.addWidget(self.graph_button)
        graph_actions.addWidget(self.topic_button)
        graph_actions.addWidget(self.node_topic_button)
        graph_actions.addStretch(1)
        graph_layout.addLayout(graph_actions)
        left_layout.addWidget(self.graph_group, 1)
        right = QWidget(splitter)
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self.preview = FramePreview(right)
        right_layout.addWidget(self.preview, 1)
        self.frame_info = QLabel(self)
        self.frame_info.setWordWrap(True)
        right_layout.addWidget(self.frame_info)
        frame_buttons = QHBoxLayout()
        self.snapshot_button = self._button("rosSnapshot", lambda: self._run("snapshot", self.service.capture_once))
        self.import_button = self._button("rosImportFrame", self._import)
        self.export_button = self._button("rosExportFrame", self._export)
        self.capture_button = self._button("rosDeliverCapture", self._capture)
        for button in (self.snapshot_button, self.import_button, self.export_button, self.capture_button):
            frame_buttons.addWidget(button)
        right_layout.addLayout(frame_buttons)
        self.publish_button = self._button("rosPublishImage", self._publish)
        right_layout.addWidget(self.publish_button)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        # Explicit initial proportions, independent of the preview size hint.
        # Equal stretch factors preserve this ratio without multiplying it again.
        splitter.setSizes([400, 800])
        layout.addWidget(splitter, 1)
        self.live_group = QGroupBox(self)
        live_layout = QVBoxLayout(self.live_group)
        live_buttons = QHBoxLayout()
        self.start_button = self._button("rosStartLive", self._start_live)
        self.stop_button = self._button("rosStopLive", self._stop_live)
        self.evaluate_checkbox = QCheckBox(self)
        self.evaluate_checkbox.setObjectName("rosEvaluateAndPublish")
        self.evaluate_checkbox.setChecked(False)
        live_buttons.addWidget(self.start_button)
        live_buttons.addWidget(self.stop_button)
        live_buttons.addStretch()
        live_layout.addLayout(live_buttons)
        live_layout.addWidget(self.evaluate_checkbox)
        layout.addWidget(self.live_group)
        bottom = QHBoxLayout()
        self.codegen_button = self._button("rosExportCodeWorkspace", self._codegen)
        self.close_button = self._button("rosClose", self.close)
        self.status_label = QLabel(self)
        self.status_label.setObjectName("rosStatus")
        self.status_label.setWordWrap(True)
        bottom.addWidget(self.codegen_button)
        bottom.addWidget(self.status_label, 1)
        bottom.addWidget(self.close_button)
        layout.addLayout(bottom)
        for edit in (self.python, self.input_topic, self.image_topic, self.result_topic, self.project_path,
                     self.screph_executable):
            edit.textChanged.connect(self._draft_changed)
        self.screph_arguments.textChanged.connect(self._draft_changed)
        self.project_path.textChanged.connect(self._project_changed)
        self.subject_id.currentTextChanged.connect(self._draft_changed)
        self.subject_id.currentTextChanged.connect(self._subject_changed)
        self.subject_id.currentIndexChanged.connect(self._subject_changed)
        self.code_subject_id.currentIndexChanged.connect(self._draft_changed)
        self.mode.currentIndexChanged.connect(self._draft_changed)
        self.qos.currentIndexChanged.connect(self._draft_changed)
        self.output_qos.currentIndexChanged.connect(self._draft_changed)
        self.domain.valueChanged.connect(self._draft_changed)
        self.node_input.changed.connect(self._program_input_changed)
        self.domain.valueChanged.connect(self._program_input_changed)
        self.image_topic.textChanged.connect(self._program_input_changed)
        self.result_topic.textChanged.connect(self._program_input_changed)
        self.output_qos.currentIndexChanged.connect(self._program_input_changed)

    def _load_config(self, config):
        from ros_integration.node_input import configured_input
        self.node_input.set_input(configured_input(config))
        self.mode.setCurrentIndex(self.mode.findData(config.mode))
        self.python.setText(config.python_executable)
        self.screph_executable.setText(config.screph_executable)
        self.screph_arguments.setPlainText("\n".join(config.screph_arguments))
        self.domain.setValue(config.domain_id)
        self.qos.setCurrentIndex(self.qos.findData(config.qos))
        self.output_qos.setCurrentIndex(self.output_qos.findData(config.output_qos))
        for name in ("input_topic", "image_topic", "result_topic", "project_path"):
            getattr(self, name).setText(getattr(config, name))
        self.subject_id.setEditText(config.subject_id)
        self._pending_code_subject_id = config.code_subject_id

    def draft_config(self):
        return RosConfig(mode=self.mode.currentData(), python_executable=self.python.text().strip(),
                         node_input=self.node_input.get_input(),
                         screph_executable=self.screph_executable.text().strip(),
                         screph_arguments=[line for line in self.screph_arguments.toPlainText().splitlines() if line],
                         domain_id=self.domain.value(), qos=self.qos.currentData(),
                         output_qos=self.output_qos.currentData(),
                         subject_id=self._selected_subject(),
                         code_subject_id=self.code_subject_id.currentData() or "",
                         **{name: getattr(self, name).text().strip() for name in
                            ("input_topic", "image_topic", "result_topic", "project_path")})

    def _selected_subject(self):
        index = self.subject_id.currentIndex()
        if index >= 0 and self.subject_id.currentText() == self.subject_id.itemText(index):
            return self.subject_id.itemData(index) or ""
        return self.subject_id.currentText().strip()

    def _project_changed(self, *_args):
        self._project_selection_generation += 1
        self._project_selection_path = self.project_path.text().strip()
        self._selected_project_receipt = None
        self._pending_input_save = None
        self._subject_rows = []
        self._pending_code_subject_id = ""
        self.code_subject_id.clear()
        self.subject_id.clear()

    def _refresh_subjects(self):
        if self.jobs.is_running or self._closing or self._live:
            return
        path = self.project_path.text().strip()
        if not path:
            return
        if self._list_subjects is None:
            from .subjects import list_saved_subjects_with_code
            self._list_subjects = list_saved_subjects_with_code
        from .subjects import capture_saved_project_selection
        origin = self._project_origin()
        self._run("subjects", lambda: capture_saved_project_selection(path, self._list_subjects),
                  context_revision=repr(origin))

    def _project_origin(self):
        return (self._project_selection_generation, self._project_selection_path,
                self._project_owner_identity, self._input_save_generation)

    def _program_input_changed(self, *_args):
        self._input_save_generation += 1
        self._pending_input_save = None

    def _project_origin_is_current(self, origin):
        # Worker admission reads only Python owner state, never widget methods.
        if self._closing or self._user_cancelled or origin != self._project_origin():
            return False
        if self._project_owner is not None:
            from ros_integration.project_draft import project_owner_identity
            try:
                return project_owner_identity(self._project_owner) == origin[2]
            except (ValueError, RuntimeError):
                return False
        return True

    def _show_subjects(self, subjects):
        selected = self._selected_subject()
        code_id = self.code_subject_id.currentData() or self._pending_code_subject_id
        self._subject_rows = subjects
        self.subject_id.blockSignals(True)
        try:
            self.subject_id.clear()
            for subject in subjects:
                self.subject_id.addItem(subject["label"], subject["id"])
            index = self.subject_id.findData(selected)
            if index >= 0:
                self.subject_id.setCurrentIndex(index)
            elif not selected and len(subjects) == 1:
                self.subject_id.setCurrentIndex(0)
            else:
                self.subject_id.setCurrentIndex(-1)
                self.subject_id.setEditText(selected)
        finally:
            self.subject_id.blockSignals(False)
        self._show_code_subjects(code_id)
        self._pending_code_subject_id = ""

    def _subject_changed(self, *_args):
        if self._selected_subject() == self._shown_code_subject_owner:
            return
        self._pending_code_subject_id = ""
        self._show_code_subjects()

    def _show_code_subjects(self, selected="", *, notify=True):
        from datetime import datetime
        from screen_selector.cv.pipeline.registry import get_step_title

        identity = self._selected_subject()
        self._shown_code_subject_owner = identity
        rows = [row for row in self._subject_rows if row["id"] == identity]
        runs = rows[0].get("code_subjects", ()) if len(rows) == 1 else ()
        self.code_subject_id.blockSignals(True)
        try:
            self.code_subject_id.clear()
            for run in runs:
                methods = " → ".join(get_step_title(method) for method in run["methods"])
                timestamp = run["run_id"].removeprefix("run_cv_result__")
                try:
                    timestamp = datetime.strptime(timestamp, "%Y%m%d_%H%M%S_%f").strftime("%Y-%m-%d %H:%M:%S.%f")
                except ValueError:
                    pass
                self.code_subject_id.addItem(self.tr("{0} · Расчёт {1}").format(
                    methods or self.tr("Схема CV"), timestamp), run["id"])
            index = self.code_subject_id.findData(selected) if selected else -1
            # A disappeared explicit choice must not silently become another run.
            self._code_selection_valid = not selected or index >= 0
            if selected and index < 0:
                self.code_subject_id.addItem(self.tr("Расчёт недоступен: {0}").format(selected), selected)
                index = self.code_subject_id.count() - 1
                set_combo_item_enabled(self.code_subject_id, index, False)
            if index < 0 and not selected and len(runs) == 1:
                index = 0
            self.code_subject_id.setCurrentIndex(index)
        finally:
            self.code_subject_id.blockSignals(False)
        if notify:
            self._draft_changed()
        else:
            self._update_controls()

    def _draft_changed(self, *_args):
        index = self.code_subject_id.currentIndex()
        if index >= 0:
            self._code_selection_valid = combo_item_enabled(self.code_subject_id, index)
        self.evaluate_checkbox.setChecked(False)
        self._update_controls()

    def _dirty(self):
        try:
            return self.draft_config() != self.service.config
        except ValueError:
            return True

    def _update_controls(self):
        busy = self.jobs.is_running or self._closing
        self.node_input.setEnabled(not busy)
        self.node_input_apply.setEnabled(not busy)
        self.node_topic_button.setEnabled(not busy and self.graph.currentItem() is not None)
        mode = self.mode.currentData()
        if mode != self._presented_mode:
            self._presented_mode = mode
            if not self._embedded:
                self.resize(850, 370) if mode == "codegen" else self.resize(920, 680)
        self._mode_note()
        ready = not busy and not self._dirty()
        bridge_ready = ready and mode != "codegen" and self._connected
        for control in (self.mode, self.python, self.python_browse, self.domain, self.qos, self.output_qos,
                        self.input_topic, self.image_topic, self.result_topic, self.project_path,
                        self.project_browse, self.subject_id, self.code_subject_id,
                        self.screph_executable, self.screph_arguments):
            control.setEnabled(not busy and not self._live)
        self.apply_button.setEnabled(not busy and not self._live and self._dirty())
        self.subject_refresh.setEnabled(not busy and not self._live and bool(self.project_path.text().strip()))
        self.connect_button.setEnabled(not busy and not self._live and mode != "codegen"
                                       and (self._dirty() or not self._connected)
                                       and (self._connected or self.service.cleanup_complete))
        connecting = self._operation == "connect" or (self._operation == "configure" and self._after_config)
        cancellable = self._operation in {"connect", "configure", "graph", "snapshot", "receive",
                                          "evaluate", "publish", "start", "stop", "disconnect"}
        self.disconnect_button.setEnabled(not self._closing and (self._connected or bool(connecting))
                                          and (not busy or cancellable))
        self.connect_button.setText(self.tr("Применить и переподключить") if self._connected and self._dirty()
                                    else self.tr("Применить и подключить") if self._dirty()
                                    else self.tr("Подключить и проверить"))
        self.disconnect_button.setText(self.tr("Отменить") if busy else self.tr("Отключить"))
        self.graph_button.setEnabled(bridge_ready)
        selected = self.graph.currentItem()
        self.topic_button.setEnabled(not busy and not self._live and selected is not None
                                     and "sensor_msgs/msg/Image" in (selected.data(0, Qt.ItemDataRole.UserRole) or ()))
        self.snapshot_button.setEnabled(bridge_ready and not self._live)
        self.import_button.setEnabled(not busy and not self._live)
        self.export_button.setEnabled(not busy and self._frame is not None)
        self.capture_button.setEnabled(not busy and self._frame is not None and self._deliver_frame is not None)
        self.publish_button.setEnabled(bridge_ready and self._frame is not None)
        self.start_button.setEnabled(bridge_ready and mode == "live" and not self._live)
        # Stop remains available during CV evaluation so publication can be
        # invalidated immediately instead of waiting for the running job.
        self.stop_button.setEnabled(not self._closing and self._live)
        can_evaluate = mode == "live" and bool(self.project_path.text().strip() and self._selected_subject())
        self.evaluate_checkbox.setEnabled(can_evaluate and not self._closing and not self._dirty())
        if not can_evaluate:
            self.evaluate_checkbox.setChecked(False)
        self.codegen_button.setEnabled(not busy and not self._live)
        if self._selected_subject() and self.code_subject_id.count() and self.code_subject_id.currentIndex() < 0:
            self.codegen_button.setEnabled(False)
        if not self._code_selection_valid:
            self.codegen_button.setEnabled(False)
        self.live_group.setVisible(mode == "live")
        self.graph_group.setVisible(mode != "codegen")
        self.frames_splitter.setVisible(mode != "codegen")
        self.codegen_info.setVisible(mode == "codegen")
        self.author_group.setVisible(self.advanced_button.isChecked())
        self.author_export_button.setEnabled(not busy)
        self.codegen_button.setVisible(not self._embedded)
        self.close_button.setVisible(not self._embedded)
        self.connect_button.setVisible(mode != "codegen")
        self.disconnect_button.setVisible(mode != "codegen")
        self.connection_label.setVisible(mode != "codegen")
        state = self.tr("Кадров: {0} · Передано результатов: {1}").format(self._received, self._published) if self._live else (
            self.tr("Подключено") if self._connected else self.tr("Не подключено"))
        self.connection_label.setText(self.tr("{0} · Домен ROS: {1}").format(state, self.service.config.domain_id))
        advanced = self.advanced_button.isChecked()
        self.advanced_button.setText(self.tr("Скрыть параметры ROS") if advanced else self.tr("Параметры ROS…"))
        for index in range(1, len(self._form_rows)):
            label, _source, control = self._form_rows[index]
            visible = (mode != "codegen" or self._embedded if index == 1 else
                       True if index == 7 else
                       (mode != "codegen" or advanced) if index == 4 else
                       mode != "exchange" if index in (7, 8) else
                       mode != "exchange" if index == 9 else advanced)
            label.setVisible(visible)
            control.setVisible(visible)
        if self._embedded:
            # Project/run choices belong to the result workspace. Here they
            # remain available only for the explicit live debugging bridge.
            for index in (7, 8, 9):
                label, _source, control = self._form_rows[index]
                visible = index == 7 or (mode == "live" and index != 9)
                label.setVisible(visible)
                control.setVisible(visible)

    def _set_status(self, source, detail=""):
        self._status_source, self._status_detail = source, str(detail)
        rendered = self._operation_text(str(detail)) if source == "Выполняется" else self._error_text(str(detail))
        self.status_label.setText(self.tr(source) + (": " + rendered if detail else ""))

    def _mode_note(self):
        if self.mode.currentData() == "codegen":
            text = self.tr("В настройках сохранения рабочего проекта выберите среду ROS 2. Готовый пакет можно экспортировать без установленной ROS или открыть в Code.") if self._embedded else self.tr("Проект необязателен. Экспорт сохранит выбранный профиль и подготовит материалы для кодового агента.")
        elif not self.python.text().strip():
            text = self.tr("Выберите Python отдельной среды ROS 2, затем подключитесь.")
        elif self._dirty():
            text = self.tr("Параметры изменены. Подключение применит их и создаст новый сеанс.")
        elif not self._connected:
            text = self.tr("Подключите ROS 2. Домен и QoS должны соответствовать источнику кадров.")
        elif self._live:
            text = self.tr("Приём работает. Обработка и публикация результатов включаются отдельным флажком. Остановка отключит ROS.")
        else:
            text = self.tr("Выберите топик sensor_msgs/Image и получите снимок. Для обработки потока выберите сохранённый проект и объект.") if self.mode.currentData() == "live" else self.tr("Выберите топик sensor_msgs/Image, получите снимок и передайте его в Capture.")
        self.apply_note.setText(text)

    def _run(self, operation, callback, *, show_status=True, context_revision=""):
        if self.jobs.is_running or self._closing:
            return
        def execute(_request, token):
            from ros_integration.bridge.transport import BridgeError
            try:
                return callback()
            except (ValueError, BridgeError) as exc:
                # ROS owns its cooperative stop codes; Qt Jobs owns cancellation
                # status. Translate only an expected stop for this cancelled job.
                code = exc.code if isinstance(exc, BridgeError) else str(exc)
                if token.is_cancelled and code in {"cancelled", "ros_session_cancelled", "ros.cv_cancelled"}:
                    token.checkpoint()
                raise
        try:
            self._operation = operation
            self.jobs.start("ros." + operation, execute, context_revision=context_revision)
        except Exception as exc:
            self._operation = None
            self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Ошибка"), str(exc))
        else:
            if show_status:
                self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Выполняется"), operation)
        self._update_controls()

    def _apply(self):
        self._apply_config()

    def _apply_node_input(self):
        try:
            if self._project_owner is not None:
                from ros_integration.project_draft import project_owner_identity
                if project_owner_identity(self._project_owner) != self._project_owner_identity:
                    raise ValueError(self.tr("Проект изменился. Откройте настройки ROS из текущего Canvas заново."))
            path = self.project_path.text().strip()
            if not path:
                if self._project_owner is not None:
                    from ros_integration.project_draft import stage_program_draft
                    stage_program_draft(self._project_owner, self.draft_config())
                    self._set_status(QT_TRANSLATE_NOOP(
                        "RosIntegrationDialog",
                        "Настройки программы будут сохранены при первом сохранении этого "
                        "проекта независимо от выбранного типа результата.",
                    ))
                else:
                    self._apply_config()
                    self._set_status(QT_TRANSLATE_NOOP(
                        "RosIntegrationDialog",
                        "Сохраняются общие настройки по умолчанию. Для привязки к проекту "
                        "выберите его файл или откройте настройки из Canvas.",
                    ))
                return
            value = deepcopy(self.node_input.get_input())
            config = self.draft_config()
            origin = self._project_origin()
            if self._selected_project_receipt is None:
                self._pending_input_save = (origin, value, config)
                self._refresh_subjects()
            else:
                self._queue_input_save(origin, value, config)
        except Exception as exc:
            self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Некорректные настройки"), str(exc))

    def _queue_input_save(self, origin, value, config):
        from ros_integration.project_input import program_projection, write_project_input

        receipt = self._selected_project_receipt
        if receipt is None or not self._project_origin_is_current(origin):
            raise ValueError(self.tr("Проект изменился. Откройте настройки ROS заново."))
        if self._project_owner is not None and receipt.project_id != origin[2][1]:
            raise ValueError(self.tr("Выбранный файл принадлежит другому проекту Canvas."))

        def validate_origin():
            if not self._project_origin_is_current(origin):
                raise ValueError("ROS selected project changed")

        def write():
            return write_project_input(
                receipt.path, value, expected_project_id=receipt.project_id,
                domain_id=config.domain_id, **program_projection(config),
                validate_origin=validate_origin,
            )

        self._run("node_input", write, context_revision=repr(origin))

    def _apply_config(self, followup=None):
        try:
            config = self.draft_config()
        except ValueError as exc:
            self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Некорректные настройки"), str(exc))
            return
        self._pending_config = config
        self._after_config = followup
        self.evaluate_checkbox.setChecked(False)
        self._run("configure", self.service.disconnect)

    @user_settings_action
    def _commit_config(self, config):
        self.service.configure(config)

    def _connect(self):
        if self.jobs.is_running or self._closing:
            return
        if self._dirty():
            self._apply_config(self._connect)
            return
        try:
            admission = self.service.prepare_connection()
        except Exception as exc:
            self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Ошибка"), str(exc))
            return
        self._run("connect", lambda: self.service.connect(admission=admission))

    def _disconnect(self):
        self.poll_timer.stop()
        self.evaluate_checkbox.setChecked(False)
        if self.jobs.is_running:
            self._cancel_bridge()
            return
        self._run("disconnect", self.service.disconnect)

    def _start_live(self):
        self._run("start", self.service.start_live)

    def _stop_live(self):
        self.poll_timer.stop()
        self.evaluate_checkbox.setChecked(False)
        if self.jobs.is_running:
            self._cancel_bridge()
            return
        self._run("stop", self.service.stop_live)

    def _cancel_bridge(self):
        self._after_config = self._pending_config = None
        self._user_cancelled = True
        self.jobs.cancel(self.tr("Операция ROS отменена пользователем"))
        self.service.request_stop()
        self._connected = self._live = False
        self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "ROS отключается"))
        self.close_timer.start()
        self._update_controls()

    def _finished(self, result):
        if self._closing:
            self._finish_close()
            return
        operation = result.request.operation.removeprefix("ros.")
        self._operation = None
        if operation in {"subjects", "node_input"} and (
                result.request.context_revision != repr(self._project_origin())
                or not self._project_origin_is_current(self._project_origin())):
            self._pending_input_save = None
            self._user_cancelled = False
            self._update_controls()
            return
        if self._user_cancelled:
            self._user_cancelled = False
            self._set_status(QT_TRANSLATE_NOOP(
                "RosIntegrationDialog",
                "ROS отключён. Для продолжения подключитесь снова.",
            ))
            self._update_controls()
            return
        if not result.ok:
            if operation in {"subjects", "node_input"}:
                self._pending_input_save = None
            self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Ошибка"), result.error.message if result.error else operation)
            if operation == "configure":
                self._pending_config = None
                self._after_config = None
            if operation == "receive" or not self.service.connected:
                self.poll_timer.stop()
                self.service.request_stop()
                self._connected = self._live = False
                self.evaluate_checkbox.setChecked(False)
                self.close_timer.start()
            elif self._live:
                self.evaluate_checkbox.setChecked(False)
                self.poll_timer.start()
            self._update_controls()
            return
        try:
            if operation == "configure":
                self._connected = self._live = False
                self._commit_config(self._pending_config)
                self._pending_config = None
                self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Настройки применены"))
                followup, self._after_config = self._after_config, None
                if followup is not None:
                    followup()
            elif operation == "connect":
                self._connected = True
                self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Подключено"))
                self._run("graph", self.service.topics)
            elif operation == "disconnect":
                self._connected = self._live = False
                self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Отключено"))
            elif operation == "graph":
                self.graph.clear()
                for topic in result.value:
                    item = QTreeWidgetItem([topic["name"], ", ".join(topic["types"])])
                    item.setData(0, Qt.ItemDataRole.UserRole, tuple(topic["types"]))
                    if "sensor_msgs/msg/Image" not in topic["types"]:
                        item.setToolTip(0, self.tr("Для приёма поддерживается только sensor_msgs/msg/Image."))
                    self.graph.addTopLevelItem(item)
                    if topic["name"] == self.input_topic.text().strip():
                        self.graph.setCurrentItem(item)
                self._set_status(QT_TRANSLATE_NOOP(
                    "RosIntegrationDialog",
                    "Список топиков обновлён",
                ))
            elif operation == "subjects":
                receipt = result.value
                previous = self._selected_project_receipt
                if previous is not None and previous.project_id != receipt.project_id:
                    raise ValueError(self.tr("Сохранённый проект изменился. Выберите проект заново."))
                self._selected_project_receipt = receipt
                self._show_subjects(list(receipt.subjects))
                saved_input = receipt.binding
                pending, self._pending_input_save = self._pending_input_save, None
                if pending is not None:
                    self._queue_input_save(*pending)
                    return
                if saved_input is not None:
                    self.node_input.set_input(saved_input["input"])
                    self.domain.setValue(saved_input["domain_id"])
                    self.image_topic.setText(saved_input["program"]["image_topic"])
                    self.result_topic.setText(saved_input["program"]["result_topic"])
                    self.output_qos.setCurrentIndex(self.output_qos.findData(saved_input["program"]["output_qos"]))
                self._set_status(QT_TRANSLATE_NOOP(
                    "RosIntegrationDialog",
                    "Список объектов обновлён",
                ) if receipt.subjects else QT_TRANSLATE_NOOP(
                    "RosIntegrationDialog",
                    "В проекте нет сохранённых схем обработки",
                ))
            elif operation in {"snapshot", "import"}:
                self._show_frame(result.value)
                self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Кадр готов"))
            elif operation == "receive":
                if result.value is not None:
                    frame = result.value
                    self._received += 1
                    self._show_frame(frame)
                    if self.evaluate_checkbox.isChecked():
                        self._run("evaluate", lambda: self.service.evaluate_and_publish(frame), show_status=False)
            elif operation == "start":
                self._live = True
                self._received = 0
                self._published = 0
                self.poll_timer.start()
                self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Приём кадров запущен"))
            elif operation == "stop":
                self._connected = self._live = False
                self._set_status(QT_TRANSLATE_NOOP(
                    "RosIntegrationDialog",
                    "ROS отключён. Для продолжения подключитесь снова.",
                ))
            elif operation == "evaluate":
                self._published += 1
                self._set_status(QT_TRANSLATE_NOOP(
                    "RosIntegrationDialog",
                    "Результат обработки передан в ROS",
                ))
            elif operation == "publish":
                self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Кадр передан в ROS"))
            elif operation == "node_input":
                self._set_status(QT_TRANSLATE_NOOP(
                    "RosIntegrationDialog",
                    "Настройки программы сохранены в проект. Сохраните проект заново, "
                    "чтобы обновить экспортированный узел и контекст Code.",
                ))
            elif operation == "codegen":
                self._set_status(QT_TRANSLATE_NOOP(
                    "RosIntegrationDialog",
                    "Рабочая папка подготовлена",
                ), result.value["path"])
            elif operation == "export":
                self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Кадр сохранён"), str(result.value))
            else:
                self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Готово"))
        except Exception as exc:
            if operation == "configure":
                self._after_config = self._pending_config = None
            self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Ошибка"), str(exc))
        self._update_controls()

    def _poll(self):
        if self._closing or self.jobs.is_running or not self._live:
            return
        # Transport polling includes bounded base64/image decoding. Keep it on
        # the same serial worker lane as snapshots and CV, away from the GUI.
        self._run("receive", self.service.next_frame, show_status=False)

    def _show_frame(self, frame):
        self.preview.set_frame(frame)
        self._frame = frame
        self._frame_text()
        self._update_controls()

    def _frame_text(self):
        if self._frame is None:
            self.frame_info.setText(self.tr("Кадр ещё не получен"))
            return
        image, header = self._frame.image, self._frame.header
        self.frame_info.setText(self.tr("Кадр {0} × {1}; frame_id: {2}; время: {3}.{4}").format(
            image.shape[1], image.shape[0], header.get("frame_id", ""),
            header.get("sec", 0), str(header.get("nanosec", 0)).zfill(9)))

    def _select_topic(self, item, _column):
        if not self._live and not self.jobs.is_running:
            if "sensor_msgs/msg/Image" not in (item.data(0, Qt.ItemDataRole.UserRole) or ()):
                self._set_status(QT_TRANSLATE_NOOP(
                    "RosIntegrationDialog",
                    "Выберите топик sensor_msgs/msg/Image",
                ))
                return
            self.input_topic.setText(item.text(0))

    def _use_selected_topic(self):
        item = self.graph.currentItem()
        if item is not None:
            self._select_topic(item, 0)

    def _use_program_input_topic(self):
        item = self.graph.currentItem()
        if item is None:
            return
        kinds = item.data(0, Qt.ItemDataRole.UserRole) or ()
        kind = next((candidate for candidate in ("sensor_msgs/msg/Image", "sensor_msgs/msg/CompressedImage") if candidate in kinds), None)
        if kind is None:
            self._set_status(QT_TRANSLATE_NOOP(
                "RosIntegrationDialog",
                "Выберите топик Image или CompressedImage",
            ))
            return
        from ros_integration.node_input import topic_input
        self.node_input.set_input({**topic_input(item.text(0), self.qos.currentData()), "message_type": kind})

    def _browse_python(self):
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Python среды ROS"), self.python.text())
        if path:
            self.python.setText(path)

    def _browse_project(self):
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Сохранённый проект Screph"), self.project_path.text())
        if path:
            self.project_path.setText(path)
            self._refresh_subjects()

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Импорт кадра ROS"), "", "JSON (*.json)")
        if path:
            if self._load_frame is None:
                from ros_integration.frames import load_frame
                self._load_frame = load_frame
            self._run("import", lambda: self._load_frame(Path(path)))

    def _export(self):
        path = QFileDialog.getExistingDirectory(self, self.tr("Папка для экспорта кадра"))
        if path:
            if self._save_frame is None:
                from ros_integration.frames import save_frame
                self._save_frame = save_frame
            frame = self._frame
            self._run("export", lambda: self._save_frame(frame, Path(path)))

    def _capture(self):
        if self._frame is None or self._deliver_frame is None:
            return
        try:
            accepted = self._deliver_frame(self._frame)
            if accepted is False:
                self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Capture не принял кадр"))
                return
            self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Кадр передан в Capture"))
        except Exception as exc:
            self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Ошибка"), str(exc))

    def _publish(self):
        frame = self._frame
        self._run("publish", lambda: self.service.publish_frame(frame))

    def _codegen(self):
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Новая папка рабочего пространства ROS"))
        if not path:
            return
        destination = Path(path)
        if destination.exists():
            self._set_status(QT_TRANSLATE_NOOP(
                "RosIntegrationDialog",
                "Выберите новую папку для экспорта",
            ))
            return
        if self._export_workspace is None:
            from ros_integration.export import export_code_workspace
            self._export_workspace = export_code_workspace
        def export():
            config = self.service.config
            self._run("codegen", lambda: self._export_workspace(config, destination))
        if self._dirty():
            self._apply_config(export)
        else:
            export()

    def _export_author_launch(self):
        from ros_integration.author_launch import author_launch_profile

        try:
            payload = author_launch_profile(self.draft_config())
        except ValueError as exc:
            self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Некорректные настройки"), str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, self.tr("Профиль запуска Screph из ROS"), "screph-author.json", "JSON (*.json)",
        )
        if not path:
            return
        output = QSaveFile(path)
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Ошибка"), output.errorString())
            return
        if output.write(payload) != len(payload) or not output.commit():
            output.cancelWriting()
            self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Ошибка"), output.errorString())
            return
        self._set_status(QT_TRANSLATE_NOOP("RosIntegrationDialog", "Профиль запуска сохранён"), path)

    def _active_tasks(self):
        if self._live:
            return [self.tr("Приём кадров ROS и публикация результатов будут остановлены.")]
        if self.jobs.is_running:
            return [self.tr("Текущая операция ROS будет прервана.")]
        return []

    def cleanup(self):
        if self._closing:
            return
        self._closing = True
        self._after_config = self._pending_config = None
        self.poll_timer.stop()
        self.evaluate_checkbox.setChecked(False)
        self.jobs.cancel(self.tr("Закрытие панели ROS"))
        self._barrier.release(self.service)
        self._update_controls()
        self.close_timer.start()
        self._finish_close()

    def _finish_close(self):
        error = self.service.cleanup_error_code
        if error and not self.service.cleanup_complete:
            self._set_status(QT_TRANSLATE_NOOP(
                "RosIntegrationDialog",
                "Ошибка освобождения ресурсов",
            ), error)
            if self._cleanup_notice.dialog is None or self._cleanup_notice.code != error:
                self._cleanup_notice.present(error, closing=self._closing)
        if not self._closing:
            self._update_controls()
            if self.service.cleanup_complete and not self.jobs.is_running:
                self.close_timer.stop()
                self._cleanup_notice.clear()
            return
        if self.jobs.is_running or not self.service.cleanup_complete:
            return
        self.close_timer.stop()
        self._cleanup_notice.clear()
        self.jobs.shutdown()
        self._barrier.forget(self.service)
        self._barrier.forget_tasks(self)
        self.hide()

    @property
    def cleanup_complete(self):
        return (self._closing and not self.jobs.is_running and self.service.cleanup_complete
                and not self.close_timer.isActive())

    def closeEvent(self, event):
        self.cleanup()
        event.accept()

    def reject(self):
        self.close()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "mode"):
            self.retranslate_ui()
        super().changeEvent(event)

    def _operation_text(self, operation):
        return {
            "configure": self.tr("применение настроек"),
            "connect": self.tr("подключение к ROS 2"),
            "disconnect": self.tr("отключение ROS 2"),
            "graph": self.tr("поиск топиков"),
            "subjects": self.tr("чтение схем сохранённого проекта"),
            "snapshot": self.tr("ожидание кадра"),
            "import": self.tr("импорт кадра"), "export": self.tr("сохранение кадра"),
            "start": self.tr("запуск приёма"), "stop": self.tr("остановка ROS 2"),
            "evaluate": self.tr("обработка кадра"), "publish": self.tr("публикация кадра"),
            "codegen": self.tr("подготовка рабочей папки"),
        }.get(operation, operation)

    def _error_text(self, code):
        messages = {
            "ros_python_unavailable": self.tr("Выберите существующий Python среды ROS."),
            "ros_runtime_missing": self.tr("Среда ROS 2 не готова. Проверьте rclpy, typesupport и настройки RMW/DDS выбранной среды."),
            "ros_not_connected": self.tr("Сначала подключите среду ROS."),
            "ros_level_disabled": self.tr("Операция недоступна на выбранном уровне интеграции."),
            "ros_session_still_active": self.tr("Дождитесь освобождения предыдущей среды ROS."),
            "ros_session_cancelled": self.tr("Сеанс ROS остановлен."),
            "ros_snapshot_timeout": self.tr("Кадр не получен за отведённое время. Проверьте топик и QoS."),
            "ros_saved_cv_not_selected": self.tr("Выберите сохранённый проект и объект со схемой обработки."),
            "ros_stale_live_frame": self.tr("Кадр относится к завершённому сеансу ROS."),
            "ros_settings_save_failed": self.tr("Не удалось сохранить настройки ROS."),
            "ros_bridge_cleanup_pending": self.tr("Освобождение процесса ROS ещё не завершено."),
            "ros_bridge_cleanup_failed": self.tr("Не удалось подтвердить освобождение процесса ROS."),
            "ros.cv_saved_project_invalid": self.tr("Выберите корректный сохранённый проект Screph."),
            "ros.cv_saved_project_changed": self.tr("Сохранённый проект изменился. Остановите приём и подключитесь заново."),
            "ros.cv_execution_failed": self.tr("Схема не выполнилась. Проверьте её на этом кадре в Screph и сохраните проект."),
            "ros.cv_observation_failed": self.tr("Схема не дала успешного результата. Проверьте обработку этого кадра в Screph."),
            "ros.cv_observation_invalid": self.tr("Результат схемы не подходит для передачи в ROS. Проверьте сохранённую схему."),
            "ros.cv_cancelled": self.tr("Обработка отменена."),
            "ros_requires_saved_cv_source_delivery": self.tr("Сохраните проект с исходниками CV для Code, затем повторите экспорт."),
            "ros_unknown_cv_subject": self.tr("Выбранного объекта нет в сохранённой CV-поставке. Обновите список объектов."),
            "ros_cv_code_subject_required": self.tr("У объекта несколько сохранённых расчётов. Выберите расчёт для Code."),
            "ros_unknown_cv_code_subject": self.tr("Выбранный расчёт больше не принадлежит этому объекту. Обновите список и выберите расчёт заново."),
            "ros_workspace_parent_unavailable": self.tr("Выберите существующую папку, внутри которой будет создана новая рабочая папка."),
            "ros_workspace_must_be_new": self.tr("Для экспорта нужна новая, ещё не существующая папка."),
            "ros_project_changed_during_export": self.tr("Проект изменился во время экспорта. Повторите экспорт сохранённой версии."),
            "ros.capture_selector_unavailable": self.tr("Не удалось открыть рабочую область Selector."),
            "ros.capture_unavailable": self.tr("В рабочей области недоступен Capture."),
            "ros.capture_owner_closed": self.tr("Рабочая область уже закрывается."),
            "ros.capture_delivery_failed": self.tr("Не удалось передать кадр в Capture."),
        }
        return messages.get(code, code)

    def retranslate_ui(self):
        self.node_input.retranslate_ui()
        self.node_input_apply.setText(self.tr("Сохранить настройки программы в проект"))
        self.program_target_note.setText(self.tr(
            "Настройки относятся к этому проекту Canvas. Для нового проекта они сохранятся при первом Save; тип результата можно выбрать позже."
            ) if self._project_owner is not None else self.tr(
            "Без файла проекта изменяются общие настройки по умолчанию. Чтобы сохранить настройки конкретной программы, выберите её файл проекта или откройте это окно из Canvas."))
        self.node_topic_button.setText(self.tr("Вход программы"))
        self.setWindowTitle(self.tr("ROS 2"))
        self.settings_group.setTitle(self.tr("Настройки ROS"))
        self.author_group.setTitle(self.tr("Открытие Screph из ROS"))
        self.author_executable_label.setText(self.tr("Исполняемый файл Screph"))
        self.author_arguments_label.setText(self.tr("Аргументы: по одному на строке"))
        self.screph_executable.setPlaceholderText(self.tr("Screph — установленная команда по умолчанию"))
        self.screph_executable.setAccessibleName(self.tr("Исполняемый файл Screph"))
        self.screph_arguments.setAccessibleName(self.tr("Аргументы запуска Screph"))
        self.author_export_button.setText(self.tr("Сохранить профиль запуска…"))
        self.author_note.setText(self.tr("Сохраните локальный профиль, затем выполните в среде экспортированного пакета: ros2 run <пакет> open_screph --profile <файл>. Откроется Screph; выбор проекта остаётся в программе. Профиль содержит пути этого компьютера."))
        self.graph_group.setTitle(self.tr("Топики ROS"))
        self.live_group.setTitle(self.tr("Приём и обработка кадров"))
        for index, source in enumerate((QT_TRANSLATE_NOOP("RosIntegrationDialog", "Генерация кода"), QT_TRANSLATE_NOOP(
            "RosIntegrationDialog",
            "Обмен данными",
        ), QT_TRANSLATE_NOOP(
            "RosIntegrationDialog",
            "Непрерывная обработка",
        ))):
            self.mode.setItemText(index, self.tr(source))
        for index, source in enumerate((QT_TRANSLATE_NOOP("RosIntegrationDialog", "Данные датчиков"), QT_TRANSLATE_NOOP(
            "RosIntegrationDialog",
            "Надёжная доставка",
        ))):
            self.qos.setItemText(index, self.tr(source))
            self.output_qos.setItemText(index, self.tr(source))
        for label, source, _control in self._form_rows:
            label.setText(self.tr(source))
        for button, source in (
            (self.apply_button, QT_TRANSLATE_NOOP("RosIntegrationDialog", "Применить")), (self.connect_button, QT_TRANSLATE_NOOP(
                "RosIntegrationDialog",
                "Подключить и проверить",
            )),
            (self.disconnect_button, QT_TRANSLATE_NOOP("RosIntegrationDialog", "Отключить")),
            (self.topic_button, QT_TRANSLATE_NOOP("RosIntegrationDialog", "Использовать для приёма")),
            (self.snapshot_button, QT_TRANSLATE_NOOP("RosIntegrationDialog", "Снимок")), (self.import_button, QT_TRANSLATE_NOOP(
                "RosIntegrationDialog",
                "Импорт кадра…",
            )),
            (self.export_button, QT_TRANSLATE_NOOP("RosIntegrationDialog", "Экспорт кадра…")), (self.capture_button, QT_TRANSLATE_NOOP(
                "RosIntegrationDialog",
                "В Capture",
            )),
            (self.publish_button, QT_TRANSLATE_NOOP("RosIntegrationDialog", "Опубликовать кадр")), (self.start_button, QT_TRANSLATE_NOOP(
                "RosIntegrationDialog",
                "Начать приём",
            )),
            (self.stop_button, QT_TRANSLATE_NOOP("RosIntegrationDialog", "Остановить и отключить")), (self.codegen_button, QT_TRANSLATE_NOOP(
                "RosIntegrationDialog",
                "Экспорт для агента…",
            )),
            (self.close_button, QT_TRANSLATE_NOOP("RosIntegrationDialog", "Закрыть")),
        ):
            button.setText(self.tr(source))
        set_compact_icon(self.python_browse, self.tr("Выбрать исполняемый файл Python среды ROS"), glyph="folder-open")
        set_compact_icon(self.project_browse, self.tr("Выбрать JSON сохранённого проекта Screph"), glyph="folder-open")
        set_compact_icon(self.subject_refresh, self.tr("Обновить список объектов со схемой обработки"), glyph="refresh")
        set_compact_icon(self.graph_button, self.tr("Обновить топики ROS"), glyph="refresh")
        self.evaluate_checkbox.setText(self.tr("Обрабатывать кадры выбранной схемой и публиковать результаты в ROS"))
        self._mode_note()
        self.codegen_info.setText(self.tr("Экспорт создаёт рабочую папку для кодового агента с инструкциями, навыком ROS 2 и выбранным профилем. Установленная среда ROS для экспорта не требуется."))
        if self._embedded:
            self.codegen_info.setText(self.tr("Screph помогает настроить и проверить CV-схему и получить её код. Экспортированный ROS-узел выполняет этот код во внешней среде. Обмен кадрами и live-мост здесь включаются по необходимости."))
        self.graph.setHeaderLabels([self.tr("Топик"), self.tr("Типы сообщений")])
        self.graph.setAccessibleName(self.tr("Топики графа ROS"))
        self.preview.setAccessibleName(self.tr("Предпросмотр кадра ROS"))
        self.python.setAccessibleName(self.tr("Python среды ROS"))
        self.project_path.setAccessibleName(self.tr("Сохранённый проект Screph"))
        self.subject_id.setToolTip(self.tr("Выберите объект с сохранённой схемой обработки. При необходимости можно ввести ID вручную."))
        self.subject_id.setAccessibleName(self.tr("Объект со схемой обработки"))
        self.subject_id.lineEdit().setPlaceholderText(self.tr("Выберите объект из сохранённого проекта"))
        self.code_subject_id.setAccessibleName(self.tr("Сохранённый расчёт для Code"))
        self.code_subject_id.setPlaceholderText(self.tr("Выберите сохранённый расчёт"))
        self.code_subject_id.setToolTip(self.tr("Экспорт использует точно выбранный сохранённый расчёт этого объекта. При нескольких расчётах выбор обязателен; текущие несохранённые параметры не экспортируются."))
        self._show_code_subjects(self.code_subject_id.currentData() or self._pending_code_subject_id, notify=False)
        self.python.setPlaceholderText(self.tr("Python отдельной среды с установленным ROS 2"))
        self.project_path.setPlaceholderText(self.tr("Выберите сохранённый проект со схемами CV"))
        self.graph.setToolTip(self.tr("Выберите sensor_msgs/msg/Image и нажмите «Использовать для приёма». Двойной щелчок делает то же самое."))
        self.advanced_button.setToolTip(self.tr("Домен ROS, QoS и выходные топики. В режиме генерации кода — также входной топик."))
        self.connect_button.setToolTip(self.tr("Применяет выбранные настройки и проверяет ROS 2 в отдельном процессе. Старое подключение закрывается."))
        self.apply_button.setToolTip(self.tr("Только сохранить настройки. Текущее подключение закроется."))
        self.evaluate_checkbox.setToolTip(self.tr("По умолчанию выключено. После Stop нужно включить заново. Ошибка обработки выключает публикацию; приём кадров продолжается."))
        if self._frame is None:
            self.preview.setText(self.tr("Получите снимок или начните приём кадров"))
        self._frame_text()
        self._set_status(self._status_source, self._status_detail)
        self._update_controls()
