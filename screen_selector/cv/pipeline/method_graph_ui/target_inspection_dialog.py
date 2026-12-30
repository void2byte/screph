"""Transient selected-output inspection through the panel's existing job owner."""
from __future__ import annotations

import time
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QSplitter, QVBoxLayout
from shiboken6 import isValid

from runtime.qt_jobs import JobRequest
from ...async_ops.processing import execute_cv_apply_request
from ...async_ops.work_request import CVPanelWorkRequest
from ...panel.apply_handler import capture_apply_request
from ...panel.input_scope import capture_input_scope
from ..ui.step_previews import StepPreviewsPanel
from .models import graph_spec_semantic_digest
from .node_presentation import port_display_text
from .payload_browser import StructuredPayloadBrowser
from .payload_inspector import get_node_payload_preview_qimg, get_node_payload_tables
from .target_execution import INSPECTABLE_KINDS, build_target_graph


class GraphTargetInspectionDialog(QDialog):
    def __init__(self, host, node):
        super().__init__(host)
        self.host, self.panel, self.node_id = host, host._panel, node.id
        self._node = node
        self._running = False
        self._closed = False
        self._snapshot = None
        self._completed_revision = ""
        self._completed_source = ""
        self._completed_port = ""
        self._run_port = ""
        self._stale = False
        self.setObjectName("cvGraphTargetInspection")
        self.resize(980, 760)
        root = QVBoxLayout(self)
        self.help = QLabel(self)
        self.help.setWordWrap(True)
        root.addWidget(self.help)
        row = QHBoxLayout()
        self.port_label = QLabel(self)
        self.ports = QComboBox(self)
        self.ports.setObjectName("cvTargetOutputPort")
        for port in node.outputs:
            if port.kind in INSPECTABLE_KINDS:
                self.ports.addItem("", port.key)  # named by retranslate_ui
        self.port_label.setBuddy(self.ports)
        row.addWidget(self.port_label)
        row.addWidget(self.ports, 1)
        self.run_btn, self.cancel_btn = QPushButton(self), QPushButton(self)
        self.run_btn.setObjectName("cvRunTargetOutput")
        self.cancel_btn.setObjectName("cvCancelTargetOutput")
        self.cancel_btn.setEnabled(False)
        self.run_btn.setEnabled(self.ports.count() > 0)
        row.addWidget(self.run_btn)
        row.addWidget(self.cancel_btn)
        root.addLayout(row)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.status)
        splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.previews = StepPreviewsPanel(splitter)
        self.browser = StructuredPayloadBrowser(splitter)
        splitter.addWidget(self.previews)
        splitter.addWidget(self.browser)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, 1)
        self.run_btn.clicked.connect(self.run)
        self.cancel_btn.clicked.connect(self.cancel)
        self.previews.stage_selected.connect(self._select_stage)
        self.browser.previewChanged.connect(self.previews.set_inspection_preview)
        host.changed.connect(self.mark_stale)
        self.ports.currentIndexChanged.connect(self.mark_stale)
        self._source_watch = QTimer(self)
        self._source_watch.setInterval(500)
        self._source_watch.timeout.connect(self._check_source)
        self._source_watch.start()
        self.retranslate_ui()

    def _source_revision(self):
        if self._closed or not isValid(self.panel) or not isValid(self.host):
            return ""
        context = self.panel.current_selection_context_token()
        return f"{context.stable_key}:{self.panel.apply_to_full_image_chk.isChecked()}"

    def _revision(self):
        source = self._source_revision()
        return f"{graph_spec_semantic_digest(self.host.get_graph_spec())}:{source}" if source else ""

    def _check_source(self):
        if self._snapshot is not None and not self._stale and self._completed_source != self._source_revision():
            self.mark_stale()

    def mark_stale(self):
        self._stale = True
        self.previews.mark_stale(True)
        self.browser.mark_stale(True)
        if self._snapshot is not None:
            self.status.setText(self.tr("Вход, настройки или выбранный выход изменены. Показан прошлый запуск; нажмите «Пересчитать выход»."))

    def run(self):
        if self._running:
            return
        try:
            from ..authoring_scope import active_authoring_scope
            from ...frame_trials.runtime import active_trials
            if active_authoring_scope(self.panel) is not None or active_trials(self.panel) is not None:
                raise ValueError(self.tr("В проверке кадров или сравнении вариантов используйте пересчёт в этой рабочей области."))
            jobs = self.panel.context_ports.jobs
            if jobs.is_running:
                raise ValueError(self.tr("Дождитесь текущей обработки или отмените её в панели."))
            graph, plan = build_target_graph(self.host.get_graph_spec(), self.node_id, self.ports.currentData())
            full = self.panel.apply_to_full_image_chk.isChecked()
            source = capture_input_scope(self.panel, "full_image" if full else "selection")
            request = capture_apply_request(self.panel, input_snapshot=source, mode="Pipeline", ui_mode="pipeline_graph",
                pipeline_runtime="advanced", force_save=False, is_full_image=full, show_warning_dialogs=False,
                explicit_run=True, method_flow_override=graph)
            revision = self._revision()
            worker_request = JobRequest(request.run_id, "graph_inspection", 0, request.context_revision, time.monotonic(), None)
            def work(token):
                return execute_cv_apply_request(worker_request, token, request)
            job = CVPanelWorkRequest(request.owner_id, revision, work, self._revision,
                                    force_save=False, operation="graph_inspection", apply_request=request)
            self.mark_stale()
            self._run_port = self.ports.currentData()
            self.ports.setEnabled(False)
            self._running = True
            self.run_btn.setEnabled(False)
            self.cancel_btn.setEnabled(True)
            if not jobs.submit(job, self._finished):
                self._running = False
                self.run_btn.setEnabled(True)
                self.cancel_btn.setEnabled(False)
                raise ValueError(self.tr("Запуск не принят: панель занята."))
            self.status.setText(self.tr("Пересчитываются зависимости выбранного выхода: {count} шагов. Источник: {source}. Кэш прошлых запусков не используется.").format(
                count=len(plan.nodes) - 1, source=source.canonical_source_ref))
        except (ValueError, TypeError, RuntimeError) as exc:
            self._running = False
            self.ports.setEnabled(True)
            self.run_btn.setEnabled(self.ports.count() > 0)
            self.cancel_btn.setEnabled(False)
            self.status.setText(str(exc))

    def _finished(self, result):
        if self._closed or not isValid(self):
            return
        self._running = False
        self.ports.setEnabled(True)
        self.run_btn.setEnabled(self.ports.count() > 0)
        self.cancel_btn.setEnabled(False)
        if not result.ok:
            self.status.setText(self.tr("Запуск не завершён: {reason}").format(reason=result.error.message if result.error else result.status.value))
            return
        value = result.value
        self._snapshot = SimpleNamespace(_pipeline_frame=value.frame, _pipeline_step_previews=list(value.pipeline_trace))
        self._completed_revision = self._revision()
        self._completed_source = self._source_revision()
        self._completed_port = self._run_port
        self._stale = False
        self.previews.set_trace(list(value.pipeline_trace))
        self.previews.mark_stale(False)
        self.browser.mark_stale(False)
        self.previews.select_stage(self.node_id)
        self._select_stage(self.node_id)
        self.status.setText(self.tr("Запуск завершён · {ms:.0f} мс · {status}. Просмотр шагов использует эту запись. Результат проверки не применяется к проекту.").format(
            ms=value.duration_ms, status=value.frame.normalized_status().value))

    def _select_stage(self, node_id):
        if self._snapshot is None:
            return
        if self._completed_revision != self._revision():
            self.mark_stale()
        self.browser.set_tables(get_node_payload_tables(self._snapshot, node_id))
        if node_id == self.node_id:
            entry = next((row for row in self._snapshot._pipeline_step_previews if row.get("id") == node_id), {})
            payload = next((item for item in entry.get("output_payloads", []) if item.get("port_key") == self._completed_port), {})
            image = payload.get("preview_qimg")
        else:
            image = get_node_payload_preview_qimg(self._snapshot, node_id)
        self.browser.set_default_preview(image)

    def cancel(self):
        if self._running:
            self.panel.context_ports.jobs.cancel(self.tr("Проверка выхода отменена пользователем"))

    def done(self, result):
        self.cancel()
        self._source_watch.stop()
        self._closed = True
        super().done(result)

    def retranslate_ui(self):
        for port in self._node.outputs:
            if (index := self.ports.findData(port.key)) >= 0:
                self.ports.setItemText(index, f"{port_display_text(self._node, port, is_output=True)} · {port.kind}")
        self.setWindowTitle(self.tr("Проверка выбранного выхода"))
        self.help.setText(self.tr("Выполняется выбранный выход и его зависимости на текущем входе панели. Остальные ветви схемы не запускаются. "
            "Просмотр таблиц и вложенных запусков использует записанные результаты; новый расчёт начинается только кнопкой ниже."))
        self.port_label.setText(self.tr("Выход"))
        self.ports.setAccessibleName(self.tr("Выход выбранного шага"))
        self.run_btn.setText(self.tr("Пересчитать выход"))
        self.cancel_btn.setText(self.tr("Отменить запуск"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "run_btn"):
            self.retranslate_ui()


def open_target_inspection(host):
    node = host.graph_view.get_selected_node()
    if node is None or host._panel is None:
        host.set_status_message(QCoreApplication.translate(
            "host", "Выберите операцию в графе для проверки её выхода."))
        return
    dialog = GraphTargetInspectionDialog(host, node)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()
