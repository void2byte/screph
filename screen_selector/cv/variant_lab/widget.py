"""Compact variant controls inside CVMethodFlowWorkspace, using its previews."""

from __future__ import annotations

from dataclasses import asdict, replace
from functools import partial
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QEvent, QSignalBlocker, QTimer, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from runtime.qt_jobs import QtJobController, JobStatus
from .contracts import CVFrozenInput, CVVariantCase, CVVariantStudy, MAX_RESULTS_BYTES, semantic_changes
from .execution import CVCaseRun, execute_case, preflight_case, compare_runs, result_nbytes, ablate_case, MAX_RUN_HISTORY
from .persistence import build_library, restore_study, validate_library


class VariantLabWidget(QWidget):
    def __init__(self, workspace):
        super().__init__(workspace)
        self.setObjectName("CVVariantLab")
        self.workspace = workspace
        self.panel = workspace._panel
        self.study = None
        self.runs = []
        self.fragments = []
        self._queue = []
        self._current_job = None
        self._refreshing = False
        self._canvas_bindings = {}
        self._owned_presentations = set()
        self._local_project_id = "unsaved-cv-editor"
        self._jobs = QtJobController(self, current_context_revision=self.context_revision)
        self._jobs.finished.connect(self._finished)
        self._jobs.idle.connect(self._dispatch_next)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        self.toggle = QCheckBox(self)
        self.toggle.setObjectName("CVVariantLabToggle")
        self.undo_button = QPushButton(self)
        self.undo_button.setObjectName("CVVariantUndoApply")
        self.undo_button.hide()
        header.addWidget(self.toggle)
        header.addStretch()
        header.addWidget(self.undo_button)
        root.addLayout(header)
        self.body = QWidget(self)
        layout = QVBoxLayout(self.body)
        layout.setContentsMargins(0, 0, 0, 0)
        grid = QGridLayout()
        self.study_box = QComboBox(self)
        self.study_box.setObjectName("CVVariantStudySelector")
        self.case_box = QComboBox(self)
        self.case_box.setObjectName("CVVariantCaseSelector")
        self.case_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.case_box.setMinimumContentsLength(12)
        self.input_box = QComboBox(self)
        self.input_box.setObjectName("CVVariantInputSelector")
        self.input_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.input_box.setMinimumContentsLength(14)
        self.runtime_box = QComboBox(self)
        self.runtime_box.addItem(self.tr("Цепочка"), "linear")
        self.runtime_box.addItem(self.tr("Граф"), "graph")
        self.runtime_box.setObjectName("CVVariantRuntimeSelector")
        self.duplicate_button = QPushButton(self)
        self.baseline_button = QPushButton(self)
        self.demo_box = QComboBox(self)
        self.demo_box.setObjectName("CVVariantDemoSelector")
        self.demo_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.demo_box.setMinimumContentsLength(14)
        from ..demo_images import list_demo_images
        for demo in list_demo_images():
            self.demo_box.addItem(demo.title, demo.image_id)
            self.demo_box.setItemData(self.demo_box.count() - 1, demo.description, Qt.ItemDataRole.ToolTipRole)
        self.demo_button = QPushButton(self)
        self.current_button = QPushButton(self)
        self.file_button = QPushButton(self)
        self.import_pane_button = QPushButton(self)
        grid.addWidget(self.study_box, 0, 0, 1, 2)
        grid.addWidget(self.case_box, 1, 0)
        grid.addWidget(self.runtime_box, 1, 1)
        grid.addWidget(self.duplicate_button, 2, 0)
        grid.addWidget(self.baseline_button, 2, 1)
        grid.addWidget(self.input_box, 3, 0, 1, 2)
        grid.addWidget(self.current_button, 4, 0)
        grid.addWidget(self.file_button, 4, 1)
        grid.addWidget(self.demo_box, 5, 0)
        grid.addWidget(self.demo_button, 5, 1)
        grid.addWidget(self.import_pane_button, 6, 0, 1, 2)
        layout.addLayout(grid)
        actions = QGridLayout()
        self.preview_button = QPushButton(self)
        self.preview_button.setObjectName("CVVariantPreview")
        self.run_button = QPushButton(self)
        self.run_button.setObjectName("CVVariantRunSet")
        self.cancel_button = QPushButton(self)
        self.cancel_button.setObjectName("CVVariantCancel")
        self.save_button = QPushButton(self)
        self.save_button.setObjectName("CVVariantSaveStudy")
        self.apply_button = QPushButton(self)
        self.apply_button.setObjectName("CVVariantApplyToDraft")
        for index, control in enumerate((self.preview_button, self.run_button, self.cancel_button, self.save_button)):
            actions.addWidget(control, index // 2, index % 2)
        actions.addWidget(self.apply_button, 2, 0, 1, 2)
        layout.addLayout(actions)
        self.comment = QLineEdit(self)
        self.comment.setObjectName("CVVariantComment")
        layout.addWidget(self.comment)
        self.table = QTableWidget(0, 5, self)
        self.table.setObjectName("CVVariantResults")
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setMaximumHeight(200)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        compare = QGridLayout()
        self.channel_box = QComboBox(self)
        for channel in ("mask", "image", "contours", "detections", "elements", "text"):
            self.channel_box.addItem(channel, channel)
        self.compare_button = QPushButton(self)
        self.pane_box = QComboBox(self)
        self.pane_box.setObjectName("CVVariantTargetPane")
        self.show_button = QPushButton(self)
        self.show_input_button = QPushButton(self)
        self.show_difference_button = QPushButton(self)
        compare.addWidget(self.channel_box, 0, 0)
        compare.addWidget(self.pane_box, 0, 1)
        compare.addWidget(self.compare_button, 1, 0, 1, 2)
        compare.addWidget(self.show_input_button, 2, 0)
        compare.addWidget(self.show_button, 2, 1)
        compare.addWidget(self.show_difference_button, 3, 0, 1, 2)
        layout.addLayout(compare)
        tools = QGridLayout()
        self.ablate_button = QPushButton(self)
        self.interaction_button = QPushButton(self)
        self.fragment_save_button = QPushButton(self)
        self.fragment_insert_button = QPushButton(self)
        for index, control in enumerate((self.ablate_button, self.interaction_button, self.fragment_save_button, self.fragment_insert_button)):
            tools.addWidget(control, index // 2, index % 2)
        layout.addLayout(tools)
        history = QVBoxLayout()
        self.restore_run_button = QPushButton(self)
        self.clear_history_button = QPushButton(self)
        self.new_study_button = QPushButton(self)
        history.addWidget(self.restore_run_button)
        history.addWidget(self.clear_history_button)
        history.addWidget(self.new_study_button)
        layout.addLayout(history)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.status.setObjectName("CVVariantStatus")
        layout.addWidget(self.status)
        root.addWidget(self.body)
        self.body.hide()
        self.toggle.toggled.connect(self._toggle)
        self.case_box.currentIndexChanged.connect(self._case_changed)
        self.study_box.activated.connect(self._study_changed)
        self.input_box.currentIndexChanged.connect(self._input_changed)
        self.runtime_box.currentIndexChanged.connect(self._runtime_changed)
        self.comment.editingFinished.connect(self.capture_selected_case)
        self.table.cellClicked.connect(self._result_selected)
        for button, action in (
            (self.duplicate_button, self.duplicate_case), (self.baseline_button, self.pin_baseline),
            (self.demo_button, self.add_selected_demo), (self.current_button, self.add_current_input),
            (self.file_button, self.add_file_input), (self.preview_button, self.run_preview),
            (self.import_pane_button, self.import_pane_recipe),
            (self.run_button, self.run_all), (self.cancel_button, self.cancel),
            (self.save_button, self.save_study), (self.apply_button, self.apply_selected),
            (self.undo_button, self.undo_apply), (self.compare_button, self.compare_selected),
            (self.show_button, self.show_selected_on_canvas), (self.show_input_button, self.show_input_on_canvas),
            (self.show_difference_button, self.show_difference_on_canvas),
            (self.ablate_button, self.ablate_selected), (self.interaction_button, self.interaction_cases),
            (self.fragment_save_button, self.save_fragment), (self.fragment_insert_button, self.insert_fragment),
            (self.restore_run_button, self.restore_run_case), (self.clear_history_button, self.clear_history),
            (self.new_study_button, self.new_study),
        ):
            button.clicked.connect(partial(self._action, action))
        self._project_timer = QTimer(self)
        self._project_timer.setInterval(350)
        self._project_timer.timeout.connect(self._check_project)
        self._project_timer.start()
        self.retranslate_ui()

    @property
    def scope(self):
        return self.workspace.variant_scope

    def data_manager(self):
        return getattr(getattr(self.panel, "mw", None), "data_manager", None)

    def project_id(self):
        return str(getattr(self.data_manager(), "current_project_id", "") or self._local_project_id)

    def context_revision(self):
        return f"{self.project_id()}:{self.study.study_id if self.study else ''}"

    def _action(self, action, *_args):
        try:
            action()
        except Exception as exc:
            self.status.setText(str(exc))

    def _toggle(self, enabled):
        try:
            if enabled:
                self.enable()
            else:
                self.capture_selected_case()
                self.scope.leave()
                self.body.hide()
        except Exception as exc:
            self.status.setText(str(exc))
            with QSignalBlocker(self.toggle):
                self.toggle.setChecked(False)

    def enable(self):
        if not self.scope.active:
            role = str(getattr(getattr(self.panel, "execution_context", None), "role", "main_roi"))
            if role != "main_roi":
                raise ValueError(self.tr("Откройте сравнение вариантов в основной панели компьютерного зрения. Персональная настройка области поддерживает только свою цепочку."))
            base = self.scope.enter()
            if self.study is None or self.study.project_id != self.project_id():
                self.study = CVVariantStudy(project_id=self.project_id()).with_case(base)
                self.runs, self.fragments = [], []
            self._refresh()
            self.scope.bind(self.selected_case())
            with QSignalBlocker(self.toggle):
                self.toggle.setChecked(True)
        self.body.show()
        self._refresh_studies()
        self._refresh_panes()
        self._input_changed()

    def start_single_method(self, method_key, params):
        from ..pipeline.models import PipelineSpec, new_step
        from ..pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
        self.enable()
        spec = PipelineSpec(cv_mode=self.workspace.get_spec().cv_mode, steps=[new_step(method_key, dict(params))])
        case = CVVariantCase.capture(str(method_key), spec, pipeline_spec_to_graph_spec(spec))
        if len(self.study.cases) == 1 and not any(step.enabled for step in self.study.cases[0].linear_spec().steps):
            self.study = replace(self.study, cases=(case,), baseline_case_id=case.case_id,
                                 preferred_case_id="", revision=self.study.revision + 1)
        else:
            self.study = self.study.with_case(case)
        self._refresh(case_id=case.case_id)
        self.scope.bind(case)

    def selected_case(self):
        if self.study is None:
            return None
        key = self.case_box.currentData()
        return next((v for v in self.study.cases if v.case_id == key), self.study.cases[0] if self.study.cases else None)

    def selected_input(self):
        if self.study is None:
            return None
        key = self.input_box.currentData()
        return next((v for v in self.study.inputs if v.input_id == key), None)

    def selected_run(self):
        case, value = self.selected_case(), self.selected_input()
        if case is None or value is None:
            return None
        return next((run for run in reversed(self.runs) if run.matches(case, value)), None)

    def selected_code_context(self):
        self.capture_selected_case()
        return {"case": self.selected_case(), "input": self.selected_input(), "run": self.selected_run()}

    def capture_selected_case(self):
        if not self.scope.active or self.scope.binding or self._refreshing or self.study is None:
            return
        previous = next((v for v in self.study.cases if v.case_id == getattr(self, "_bound_case_id", "")), self.selected_case())
        if previous is None:
            return
        captured = replace(self.scope.capture(previous.label, previous=previous), comment=self.comment.text())
        if captured != previous:
            self.study = self.study.with_case(captured)
            self.status.setText(self.tr("Вариант изменён. Старые результаты сохраняются как история; запустите новый расчёт."))

    def _case_changed(self, *_args):
        if self._refreshing or not self.scope.active:
            return
        self.capture_selected_case()
        case = self.selected_case()
        if case is not None:
            self.scope.bind(case)
            self._bound_case_id = case.case_id
            self.comment.setText(case.comment)
            with QSignalBlocker(self.runtime_box):
                self.runtime_box.setCurrentIndex(self.runtime_box.findData(case.runtime_kind))
            self._input_changed()

    def _input_changed(self, *_args):
        if self._refreshing or not self.scope.active:
            return
        self.workspace.linear_editor.refresh_step_previews()
        self.workspace.graph_host._schedule_runtime_ui_refresh(immediate=True)
        value = self.selected_input()
        if value is not None:
            self.status.setText(self.tr("Контрольный вход: {label}, {width} × {height}. Изображение проекта не изменено.").format(
                label=value.label, width=value.shape[1], height=value.shape[0]))

    def _runtime_changed(self, *_args):
        if self._refreshing or not self.scope.active:
            return
        from ..panel.constants import UI_MODE_PIPELINE_GRAPH, UI_MODE_PIPELINE_LINEAR
        self.workspace.select_runtime_mode(UI_MODE_PIPELINE_GRAPH if self.runtime_box.currentData() == "graph" else UI_MODE_PIPELINE_LINEAR)
        self.scope._sync_mode_widgets(self.workspace.get_runtime_mode_key())
        self.capture_selected_case()

    def _refresh(self, *, case_id=None, input_id=None):
        self._refreshing = True
        try:
            case_id = case_id or self.case_box.currentData()
            input_id = input_id or self.input_box.currentData()
            self.case_box.clear()
            self.input_box.clear()
            for case in self.study.cases:
                label = case.label + (" ★" if case.case_id == self.study.baseline_case_id else "")
                self.case_box.addItem(label, case.case_id)
            for value in self.study.inputs:
                self.input_box.addItem(value.label, value.input_id)
            self.case_box.setCurrentIndex(max(0, self.case_box.findData(case_id)))
            self.input_box.setCurrentIndex(max(0, self.input_box.findData(input_id)))
            case = self.selected_case()
            if case is not None:
                self._bound_case_id = case.case_id
                self.comment.setText(case.comment)
                self.runtime_box.setCurrentIndex(self.runtime_box.findData(case.runtime_kind))
            self._refresh_table()
        finally:
            self._refreshing = False

    def duplicate_case(self):
        self.capture_selected_case()
        source = self.selected_case()
        value = source.duplicate(self.tr("Вариант {number}").format(number=len(self.study.cases) + 1))
        self.study = self.study.with_case(value)
        self._refresh(case_id=value.case_id)
        self.scope.bind(value)

    def pin_baseline(self):
        self.study = replace(self.study, baseline_case_id=self.selected_case().case_id, revision=self.study.revision + 1)
        self._refresh()

    def add_input(self, value):
        self.study = self.study.with_input(value)
        self._refresh(input_id=value.input_id)
        self._input_changed()

    def add_selected_demo(self):
        from ..demo_images import get_demo_image, load_demo_image_bgr
        demo = get_demo_image(self.demo_box.currentData())
        self.add_input(CVFrozenInput.freeze(load_demo_image_bgr(demo.image_id), demo.title, provenance=demo.provenance()))

    def add_current_input(self):
        ports = getattr(self.panel, "context_ports", None)
        if ports is None:
            raise ValueError(self.tr("Владелец входа CV недоступен."))
        value = ports.input.capture_selected_roi(self.panel)
        if value is None:
            value = ports.input.capture_full_image(self.panel)
        if value is None:
            raise ValueError(self.tr("Изображение проекта недоступно; добавьте учебное изображение."))
        from ..panel.context_ports import _plain_copy
        provenance = {"source_ref": value.canonical_source_ref, "source_revision": value.source_revision,
                      "context_revision": value.context_revision, "rect": list(value.rect),
                      "presentation_id": value.presentation_id,
                      "ancestor_execution_recipe": _plain_copy(value.ancestor_execution_recipe),
                      "selection_geometry": _plain_copy(value.selection_geometry),
                      "scope_token": _plain_copy(value.scope_token), "source_sha256": value.canonical_source_sha256}
        if value.roi_shape_mask is not None and not np.all(value.roi_shape_mask):
            raise ValueError(self.tr("Для этого опыта выберите прямоугольную область обработки; фигурная маска требует отдельного контракта входных данных."))
        self.add_input(CVFrozenInput.freeze(value.image, self.tr("Текущая область обработки / изображение"), provenance=provenance))

    def add_file_input(self):
        path, _filter = QFileDialog.getOpenFileName(self, self.tr("Контрольное изображение"), "", "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)")
        if not path:
            return
        source = Path(path)
        if source.stat().st_size > 16 * 1024 * 1024:
            raise ValueError(self.tr("Файл превышает лимит 16 MiB."))
        content = source.read_bytes()
        # Inspect the same bytes before OpenCV allocates the decoded raster.
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QImageReader
        buffer = QBuffer()
        buffer.setData(content)
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        geometry = QImageReader(buffer).size()
        if not geometry.isValid():
            raise ValueError(self.tr("Не удалось прочитать изображение."))
        if geometry.width() * geometry.height() * 4 > 16 * 1024 * 1024:
            raise ValueError("Decoded image exceeds the 16 MiB pixel budget.")
        image = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_UNCHANGED)
        if image is None:
            raise ValueError(self.tr("Не удалось прочитать изображение."))
        import hashlib
        self.add_input(CVFrozenInput.freeze(image, source.name, provenance={"source_filename": source.name, "source_sha256": hashlib.sha256(content).hexdigest()}))

    def run_preview(self):
        self.capture_selected_case()
        self._start([(self.selected_case(), self.selected_input())])

    def run_all(self):
        self.capture_selected_case()
        self._start([(case, value) for case in self.study.cases for value in self.study.inputs])

    def _start(self, pairs):
        if self._jobs.is_running or self._queue:
            raise ValueError(self.tr("Дождитесь завершения текущего расчёта или отмените его."))
        if not pairs or any(case is None or value is None for case, value in pairs):
            raise ValueError(self.tr("Добавьте контрольное изображение."))
        for case, _value in pairs:
            preflight_case(case)
        if len(self.runs) + len(pairs) > MAX_RUN_HISTORY:
            raise ValueError(self.tr("Достигнут предел 256 запусков. Сохраните опыт и очистите историю либо создайте новый опыт."))
        self._queue = list(pairs)
        self._dispatch_next()

    def _dispatch_next(self, *_args):
        if self._jobs.is_running or not self._queue or not self.scope.active:
            return
        case, value = self._queue.pop(0)
        pending = CVCaseRun(case.case_id, value.input_id, case.spec_digest, value.sha256, "running", case_snapshot=asdict(case))
        self._current_job = (case, value, pending.run_id)
        self.runs.append(pending)
        self._refresh_table()
        self.status.setText(self.tr("Расчёт: {case} / {input}. В очереди: {count}").format(case=case.label, input=value.label, count=len(self._queue)))
        self._jobs.start("cv_variant", lambda _request, token: execute_case(case, value, checkpoint=token.checkpoint),
                         context_revision=self.context_revision(), timeout_seconds=30.0)

    def _finished(self, result):
        if self._current_job is None:
            return
        case, value, pending_id = self._current_job
        self._current_job = None
        if result.request.context_revision != self.context_revision() or self.study is None:
            return
        self.runs = [r for r in self.runs if r.run_id != pending_id]
        if result.status == JobStatus.SUCCEEDED:
            run = result.value
            used = sum(result_nbytes((r.frame, r.trace)) for r in self.runs)
            if used + result_nbytes((run.frame, run.trace)) > MAX_RESULTS_BYTES:
                run.frame, run.trace, run.state, run.error = None, [], "failed", self.tr("Превышен лимит 128 MiB результатов опыта.")
                self._queue.clear()
        else:
            run = CVCaseRun(case.case_id, value.input_id, case.spec_digest, value.sha256,
                            "cancelled" if result.status in {JobStatus.CANCELLED, JobStatus.STALE} else "failed",
                            case_snapshot=asdict(case),
                            error=result.error.message if result.error else result.status.value)
        self.runs.append(run)
        self._refresh_table()
        self._input_changed()
        self.status.setText(run.error or self.tr("Готово: {case} / {input}, {ms:.1f} мс").format(case=case.label, input=value.label, ms=run.elapsed_ms))

    def cancel(self):
        for case, value in self._queue:
            self.runs.append(CVCaseRun(case.case_id, value.input_id, case.spec_digest, value.sha256, "cancelled", case_snapshot=asdict(case)))
        self._queue.clear()
        self._jobs.cancel("Variant experiment cancelled.")
        if self.study is not None:
            self._refresh_table()

    def _refresh_table(self):
        self.table.setRowCount(len(self.runs))
        if self.study is None:
            return
        for row, run in enumerate(self.runs):
            case = next((c for c in self.study.cases if c.case_id == run.case_id), None)
            value = next((v for v in self.study.inputs if v.input_id == run.input_id), None)
            state = run.state
            if case and value and not run.matches(case, value):
                state += " · " + self.tr("предыдущая версия")
            for col, text in enumerate((case.label if case else run.case_id, value.label if value else run.input_id,
                                        state, f"{run.elapsed_ms:.1f}", run.error)):
                item = QTableWidgetItem(str(text))
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, run)
                self.table.setItem(row, col, item)

    def _result_selected(self, row, _column):
        run = self.runs[row]
        self.case_box.setCurrentIndex(self.case_box.findData(run.case_id))
        self.input_box.setCurrentIndex(self.input_box.findData(run.input_id))
        if not run.matches(self.selected_case(), self.selected_input()):
            self.status.setText(self.tr("Выбран результат предыдущей версии. «Вариант из результата» восстановит его схему отдельной копией."))

    def restore_run_case(self):
        row = self.table.currentRow()
        if row < 0 or not self.runs[row].case_snapshot:
            raise ValueError(self.tr("Выберите результат с зафиксированной схемой."))
        run = self.runs[row]
        self.capture_selected_case()
        case = CVVariantCase(**run.case_snapshot).duplicate(self.tr("Из результата {id}").format(id=run.run_id[:8]))
        self.study = self.study.with_case(case)
        self._refresh(case_id=case.case_id, input_id=run.input_id)
        self.scope.bind(case)
        self._input_changed()

    def clear_history(self):
        if self._jobs.is_running or self._queue:
            raise ValueError(self.tr("Сначала завершите или отмените расчёт."))
        latest = {}
        for run in self.runs:
            latest[(run.case_id, run.input_id)] = run
        self.runs = list(latest.values())
        self._refresh_table()
        self.status.setText(self.tr("Оставлены последние результаты каждой пары. Изменение попадёт в проект после сохранения опыта."))

    def new_study(self):
        if self._jobs.is_running or self._queue:
            raise ValueError(self.tr("Сначала завершите или отмените расчёт."))
        title, ok = QInputDialog.getText(self, self.tr("Новый опыт"), self.tr("Название"))
        if not ok or not title.strip():
            return
        self.save_study()
        case = self.selected_case().duplicate(self.tr("Вариант A"))
        self.study = CVVariantStudy(project_id=self.project_id(), title=title.strip()).with_case(case)
        self.runs, self.fragments = [], []
        self._refresh(case_id=case.case_id)
        self.scope.bind(case)
        self._refresh_studies()
        self._input_changed()

    def compare_selected(self):
        comparison, changes = self._comparison()
        self.status.setText((self.tr("Изменено {changed}/{total} значений, средняя абсолютная разница {mean:.3f}. Это изменение, а не оценка качества.").format(
            changed=comparison.changed_values, total=comparison.total_values, mean=comparison.mean_absolute_difference)
            if comparison.comparable else comparison.reason) + ("\n" + "\n".join(changes[:3]) if changes else ""))

    def _comparison(self):
        current = self.selected_run()
        baseline = next((r for r in reversed(self.runs) if r.case_id == self.study.baseline_case_id
                         and self.selected_input() and r.input_id == self.selected_input().input_id), None)
        if current is None or baseline is None:
            raise ValueError(self.tr("Запустите базовый и выбранный варианты на одном входе."))
        baseline_case = next(c for c in self.study.cases if c.case_id == self.study.baseline_case_id)
        if not baseline.matches(baseline_case, self.selected_input()):
            raise ValueError(self.tr("Результат базового варианта устарел."))
        comparison = compare_runs(baseline, current, self.channel_box.currentData())
        changes = semantic_changes(baseline_case, self.selected_case())
        return comparison, changes

    def show_difference_on_canvas(self):
        comparison, _changes = self._comparison()
        if not comparison.comparable or comparison.difference is None:
            raise ValueError(comparison.reason)
        material = np.clip(comparison.difference, 0, 255).astype(np.uint8)
        self._show_material(self.selected_input(), material, pane_id=self.pane_box.currentData(),
                            label=self.tr("Абсолютная разница с базовым"), case_id=self.selected_case().case_id,
                            run_id=self.selected_run().run_id, channel="absolute_difference:" + comparison.channel)

    def save_study(self):
        self.capture_selected_case()
        manager = self.data_manager()
        if manager is None:
            raise ValueError(self.tr("Сохранение опыта доступно внутри проекта Selector."))
        state = manager.get_current_cv_variant_library_state()
        if state.get("error"):
            raise ValueError(state["error"])
        payload = build_library(self.study, self.runs, previous=state.get("payload"), fragments=self.fragments)
        manager.set_current_cv_variant_library_state(payload=payload, error="")
        manager.trigger_auto_save()
        self._refresh_studies()
        self.status.setText(self.tr("Опыт передан в сохранение проекта. Входы и результаты сохраняются с проверкой целостности."))

    def _refresh_studies(self):
        manager = self.data_manager()
        self.study_box.clear()
        self.study_box.addItem(self.study.title, self.study.study_id)
        if manager is None:
            return
        state = manager.get_current_cv_variant_library_state()
        if state.get("error"):
            self.status.setText(state["error"])
            return
        if state.get("payload"):
            for raw in state["payload"]["studies"]:
                if raw["study_id"] != self.study.study_id:
                    self.study_box.addItem(raw["title"], raw["study_id"])

    def _study_changed(self, *_args):
        if self.study_box.currentData() == self.study.study_id:
            return
        def restore():
            if self._jobs.is_running:
                raise ValueError(self.tr("Сначала отмените или завершите расчёт."))
            target_id = self.study_box.currentData()
            self.save_study()
            state = self.data_manager().get_current_cv_variant_library_state()
            payload, codec = validate_library(state["payload"])
            raw = next(item for item in payload["studies"] if item["study_id"] == target_id)
            self.study, self.runs, self.fragments = restore_study(raw, codec)
            self._refresh()
            self.scope.bind(self.selected_case())
            self._refresh_studies()
            self._input_changed()
        self._action(restore)

    def apply_selected(self):
        self.capture_selected_case()
        case = self.selected_case()
        preflight_case(case)
        self.study = replace(self.study, preferred_case_id=case.case_id, revision=self.study.revision + 1)
        self.scope.apply_to_ordinary(case)
        with QSignalBlocker(self.toggle):
            self.toggle.setChecked(False)
        self.body.hide()
        self.undo_button.show()

    def undo_apply(self):
        self.scope.undo_apply()
        self.undo_button.hide()

    def _selected_step_ids(self):
        if self.selected_case().runtime_kind == "graph":
            keys = tuple(self.workspace.graph_host.graph_view.get_selected_node_ids())
            if not keys:
                raise ValueError(self.tr("Выберите операцию в графе."))
            return keys
        step = self.workspace.linear_editor._get_selected_step()
        if step is None:
            raise ValueError(self.tr("Выберите шаг цепочки."))
        return (step.id,)

    def ablate_selected(self):
        self.capture_selected_case()
        case = self.selected_case()
        variant = ablate_case(case, self._selected_step_ids(), self.tr("Без выбранного шага"))
        self.study = self.study.with_case(variant)
        self._refresh(case_id=variant.case_id)
        self.scope.bind(variant)

    def interaction_cases(self):
        self.capture_selected_case()
        case = self.selected_case()
        if case.runtime_kind != "linear":
            raise ValueError(self.tr("Парное взаимодействие выбирается в редакторе цепочки. В графе создайте копии с явным обходом узлов."))
        first = self._selected_step_ids()[0]
        others = [v for v in case.linear_spec().steps if v.id != first]
        if not others:
            raise ValueError(self.tr("Для взаимодействия нужны два шага."))
        labels = [f"{v.type} ({v.id})" for v in others]
        label, ok = QInputDialog.getItem(self, self.tr("Второй шаг"), self.tr("Сравнить взаимодействие с"), labels, 0, False)
        if not ok:
            return
        second = others[labels.index(label)].id
        candidates = [ablate_case(case, ids, name) for ids, name in (
            ((first,), self.tr("Без шага 1")), ((second,), self.tr("Без шага 2")),
            ((first, second), self.tr("Без обоих шагов")))]
        study = self.study
        for candidate in candidates:
            study = study.with_case(candidate)
        self.study = study
        self._refresh()

    def save_fragment(self):
        from .fragments import capture_fragment
        self.capture_selected_case()
        fragment = capture_fragment(self.workspace, self.selected_case())
        if len(self.fragments) >= 32:
            raise ValueError(self.tr("В опыте уже 32 фрагмента."))
        self.fragments.append(fragment)
        self.status.setText(self.tr("Фрагмент с входами и выходами добавлен в опыт. Нажмите «Сохранить опыт»."))

    def insert_fragment(self):
        from .fragments import insert_fragment
        if not self.fragments:
            raise ValueError(self.tr("В опыте нет сохранённых фрагментов."))
        labels = [f"{i + 1}. {item['title']}" for i, item in enumerate(self.fragments)]
        choice, ok = QInputDialog.getItem(self, self.tr("Вставить фрагмент"), self.tr("Фрагмент"), labels, 0, False)
        if ok:
            insert_fragment(self.workspace, self.fragments[labels.index(choice)])
            self.capture_selected_case()

    def _refresh_panes(self):
        self.pane_box.clear()
        workspace = getattr(getattr(self.panel, "mw", None), "canvas_workspace", None)
        if workspace is not None:
            for pane in workspace.panes():
                self.pane_box.addItem(str(pane.pane_id), pane.pane_id)

    def show_selected_on_canvas(self):
        run = self.selected_run()
        if run is None or run.frame is None:
            raise ValueError(self.tr("Сначала выполните выбранный вариант."))
        channel = self.channel_box.currentData()
        if channel not in {"image", "mask"}:
            raise ValueError(self.tr("Структурированный результат доступен в текущем инспекторе."))
        material = dict(run.frame.artifacts.get("compiled_result_values") or {}).get("result:" + channel)
        self._show_material(self.selected_input(), material,
                              pane_id=self.pane_box.currentData(), label=self.selected_case().label,
                              case_id=run.case_id, run_id=run.run_id, channel=channel)

    def show_input_on_canvas(self):
        value = self.selected_input()
        if value is None:
            raise ValueError(self.tr("Выберите контрольное изображение."))
        self._show_material(value, value.image(), pane_id=self.pane_box.currentData(),
                              label=value.label, case_id="", run_id="", channel="image")

    def _show_material(self, value, material, **selection):
        from .canvas import show_variant_material
        controller = getattr(getattr(self.panel, "mw", None), "canvas_presentation_controller", None)
        if controller is None:
            raise ValueError(self.tr("Владелец представлений Canvas недоступен."))
        pane_id = selection["pane_id"]
        previous = controller.assignment(pane_id)
        spec = show_variant_material(self.panel, value, material, **selection, study_id=self.study.study_id)
        original = self._canvas_bindings.get(pane_id, (previous, ""))[0]
        self._canvas_bindings[pane_id] = (original, spec.presentation_id)
        self._owned_presentations.add(spec.presentation_id)
        self._cleanup_presentations()

    def _cleanup_presentations(self):
        controller = getattr(getattr(self.panel, "mw", None), "canvas_presentation_controller", None)
        if controller is None:
            return
        for key in tuple(self._owned_presentations):
            if not controller.assigned_panes(key):
                removed = controller.remove(key)
                if removed.ok:
                    self._owned_presentations.discard(key)

    def restore_canvas(self):
        main_window = getattr(self.panel, "mw", None)
        controller = getattr(main_window, "canvas_presentation_controller", None)
        workspace = getattr(main_window, "canvas_workspace", None)
        service = getattr(main_window, "canvas_comparison_service", None)
        if controller is not None and workspace is not None and service is not None:
            assignments = {pane_id: previous for pane_id, (previous, expected) in self._canvas_bindings.items()
                           if workspace.pane(pane_id) is not None and controller.assignment(pane_id) == expected
                           and controller.spec(previous) is not None}
            if assignments:
                service.assign_comparison_panes(assignments)
        self._canvas_bindings.clear()
        self._cleanup_presentations()

    def edit_inspection(self, provenance):
        if self.study is None or provenance.get("study_id") != self.study.study_id:
            raise ValueError(self.tr("Откройте сохранённый опыт, которому принадлежит этот результат."))
        case_id, input_id = provenance.get("case_id"), provenance.get("input_id")
        if case_id not in {c.case_id for c in self.study.cases} or input_id not in {v.input_id for v in self.study.inputs}:
            raise ValueError(self.tr("Вариант или вход этого результата больше не доступен в опыте."))
        self.enable()
        self.case_box.setCurrentIndex(self.case_box.findData(case_id))
        self.input_box.setCurrentIndex(self.input_box.findData(input_id))
        from ..panel.constants import set_current_algo_ui_mode, UI_MODE_PIPELINE_GRAPH, UI_MODE_PIPELINE_LINEAR
        set_current_algo_ui_mode(self.panel, UI_MODE_PIPELINE_GRAPH if self.selected_case().runtime_kind == "graph" else UI_MODE_PIPELINE_LINEAR)
        self.workspace.show()
        self.toggle.setFocus()
        return self

    def import_pane_recipe(self):
        from .presentation_import import capture_presentation_case
        main_window = getattr(self.panel, "mw", None)
        workspace = getattr(main_window, "canvas_workspace", None)
        if workspace is None:
            raise ValueError(self.tr("Рабочие зоны Canvas недоступны."))
        pane_id = workspace.active_pane().pane_id
        choice, ok = QInputDialog.getItem(self, self.tr("Схема активного представления"), self.tr("Импортировать снимок"),
                                         [self.tr("Выполненная схема"), self.tr("Текущий черновик (не вычислен)")], 0, False)
        if not ok:
            return
        case, value = capture_presentation_case(main_window, pane_id=pane_id,
                                                draft=choice == self.tr("Текущий черновик (не вычислен)"))
        self.capture_selected_case()
        existing = next((item for item in self.study.inputs if item.sha256 == value.sha256 and item.provenance == value.provenance), None)
        study = self.study.with_case(case)
        if existing is None:
            study = study.with_input(value)
        else:
            value = existing
        self.study = study
        self._refresh(case_id=case.case_id, input_id=value.input_id)
        self.scope.bind(case)
        self._input_changed()

    def _check_project(self):
        if self.study is not None and self.project_id() != self.study.project_id:
            self.cancel()
            self.scope.leave(restore=False)
            self._canvas_bindings.clear()
            self._owned_presentations.clear()
            self.study, self.runs, self.fragments = None, [], []
            with QSignalBlocker(self.toggle):
                self.toggle.setChecked(False)
            self.body.hide()

    def shutdown(self):
        self.cancel()
        self._project_timer.stop()
        self._jobs.shutdown()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self):
        self.toggle.setText(self.tr("Варианты"))
        self.runtime_box.setItemText(0, self.tr("Цепочка"))
        self.runtime_box.setItemText(1, self.tr("Граф"))
        for control, text in ((self.duplicate_button, self.tr("Копировать вариант")),
                              (self.baseline_button, self.tr("Базовый")), (self.demo_button, self.tr("Добавить пример")),
                              (self.current_button, self.tr("Из проекта")), (self.file_button, self.tr("Из файла…")),
                              (self.import_pane_button, self.tr("Импортировать схему активного представления…")),
                              (self.preview_button, self.tr("Запустить вариант")), (self.run_button, self.tr("Запустить набор")),
                              (self.cancel_button, self.tr("Отмена")), (self.save_button, self.tr("Сохранить опыт")),
                              (self.apply_button, self.tr("Применить к схеме")), (self.undo_button, self.tr("Отменить выбор варианта")),
                              (self.compare_button, self.tr("Сравнить с базовым")), (self.show_button, self.tr("Результат в окне просмотра")),
                              (self.show_input_button, self.tr("Вход в окне просмотра")), (self.ablate_button, self.tr("Без шага")),
                              (self.show_difference_button, self.tr("Разница с базовым в окне просмотра")),
                              (self.interaction_button, self.tr("Взаимодействие шагов…")),
                              (self.fragment_save_button, self.tr("Сохранить фрагмент")),
                              (self.fragment_insert_button, self.tr("Вставить фрагмент…"))):
            control.setText(text)
            control.setAccessibleName(text)
        for control, text in ((self.restore_run_button, self.tr("Вариант из результата")),
                              (self.clear_history_button, self.tr("Очистить старые результаты")),
                              (self.new_study_button, self.tr("Новый опыт…"))):
            control.setText(text)
            control.setAccessibleName(text)
        self.comment.setPlaceholderText(self.tr("Комментарий к варианту и причине выбора"))
        self.table.setHorizontalHeaderLabels([self.tr("Вариант"), self.tr("Вход"), self.tr("Состояние"), self.tr("мс"), self.tr("Причина")])
