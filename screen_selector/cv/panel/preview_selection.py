"""One region-scoped choice of displayed output for both preview surfaces."""

from dataclasses import dataclass

from PySide6.QtCore import QObject, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from shiboken6 import isValid

from .constants import get_current_algo_ui_mode, UI_MODE_PIPELINE_GRAPH, UI_MODE_PIPELINE_LINEAR
from .roles import CVPanelRole
from ..pipeline.result_identity import ResultDisplay, displayed_publication, trace_publication, variant_publication
from ..pipeline.ui.step_result_model import collect_step_results
from ..pipeline.registry import get_step_title
from ..variant_lab.editor_scope import active_scope


@dataclass
class PreviewChoice:
    target: str = "current"
    pinned: bool = False


class ProcessingPreviewSelection(QObject):
    changed = Signal()
    image_changed = Signal(object, str)

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.preview = panel.preview
        self.preview.processing_preview = self
        self._choices = {}
        self._scope = None
        self._project = None
        self.choice = PreviewChoice()
        self._active_id = ""
        self._editing_override = None
        self._rendering = False
        self._final_image = None
        self._final_display = None
        self._final_text = ""
        self._trace_scope = None
        self._editor_binding = None
        self._variant_result = None
        self._trial_preview = None
        self.image = None
        self.empty_text = ""
        self._last_image_key = None
        self.preview.preview_changed.connect(self._accept_preview)
        panel.result_ready.connect(self._result_ready)
        for combo in (panel.mode_box, panel.single_method_box):
            combo.currentIndexChanged.connect(self.refresh)
        linear = self.linear_editor()
        if linear is not None:
            linear.steps_list.currentItemChanged.connect(self._selection_changed)
            linear.changed.connect(self.refresh)
        graph = getattr(panel, "pipeline_graph_editor", None)
        if graph is not None:
            graph.graph_view.selectionChanged.connect(self._selection_changed)
            graph.changed.connect(self.refresh)
        # Context changes and history restores need no parallel project state.
        self._context_timer = QTimer(self)
        self._context_timer.setInterval(200)
        self._context_timer.timeout.connect(self._check_context)
        self._context_timer.start()
        ports = getattr(panel, "context_ports", None)
        if ports is not None:
            ports.close_callbacks.append(self.close)
        self.refresh()

    def linear_editor(self):
        if getattr(self.panel, "panel_role", None) is CVPanelRole.PRESENTATION_FULL_IMAGE:
            return self.panel.pipeline_editor
        return getattr(self.panel, "pipeline_linear_editor", None)

    def _context(self):
        token = self.panel.current_selection_context_token()
        canvas = getattr(getattr(self.panel, "mw", None), "canvas_controller", None)
        project = getattr(canvas, "_project_generation", None)
        scope = (str(token.element_id), str(getattr(token, "presentation_id", "")))
        return project, scope

    def _check_context(self):
        if not isValid(self.panel):
            self.close()
            return
        project, scope = self._context()
        if (project != self._project or scope != self._scope
                or self.authoring_binding() != self._editor_binding
                or self._variant_result_key() != self._variant_result):
            self.refresh()

    def authoring_binding(self):
        scope = getattr(self.linear_editor(), "authoring_scope", None)
        return (bool(getattr(scope, "active", False)), getattr(scope, "generation", 0))

    def _variant_result_key(self):
        scope = active_scope(self.panel)
        run = scope.lab.selected_run() if scope is not None else None
        return (getattr(run, "run_id", None), getattr(run, "state", None), id(getattr(run, "frame", None)))

    def runtime_mode(self):
        return get_current_algo_ui_mode(self.panel)

    def _stage_specs(self, mode):
        if mode == UI_MODE_PIPELINE_LINEAR:
            editor = self.linear_editor()
            return editor.committed_spec.steps if editor is not None else ()
        if mode == UI_MODE_PIPELINE_GRAPH:
            host = getattr(self.panel, "pipeline_graph_editor", None)
            return host.committed_spec.nodes if host is not None else ()
        return ()

    def _stage_label(self, mode, stage):
        if mode == UI_MODE_PIPELINE_LINEAR:
            title = get_step_title(stage.type, cv_mode=self.linear_editor().committed_spec.cv_mode)
        else:
            title = str(stage.title or stage.node_type)
        return str(stage.id), title

    def stages(self):
        mode = self.runtime_mode()
        return tuple(self._stage_label(mode, stage) for stage in self._stage_specs(mode))

    def _active_stage(self, mode):
        stages = self._stage_specs(mode)
        if self._editing_override is not None and self._editing_override[0] == mode:
            editing = next((stage for stage in stages if str(stage.id) == self._editing_override[1]), None)
            if editing is not None:
                return editing
        if mode == UI_MODE_PIPELINE_LINEAR:
            editor = self.linear_editor()
            if editor is None or editor.steps_list.currentItem() is None:
                return None
            if getattr(self.panel, "panel_role", None) is CVPanelRole.PRESENTATION_FULL_IMAGE:
                row = editor.steps_list.currentRow()
                return stages[row] if 0 <= row < len(stages) else None
            selected = editor.steps_list.currentItem().data(Qt.ItemDataRole.UserRole)
        elif mode == UI_MODE_PIPELINE_GRAPH:
            host = getattr(self.panel, "pipeline_graph_editor", None)
            selected = host.graph_view.get_selected_node_id() if host is not None else None
        else:
            return None
        return next((stage for stage in stages if str(stage.id) == selected), None)

    def active_stage_id(self):
        mode = self.runtime_mode()
        if mode not in (UI_MODE_PIPELINE_LINEAR, UI_MODE_PIPELINE_GRAPH):
            return "final"
        stage = self._active_stage(mode)
        return str(stage.id) if stage is not None else ""

    def active_stage(self) -> tuple[str, str] | None:
        """Read only the selected stage, resolving its title in the current language."""
        mode = self.runtime_mode()
        stage = self._active_stage(mode)
        return self._stage_label(mode, stage) if stage is not None else None

    def editing_stage(self, mode, stage_id):
        self._editing_override = (mode, str(stage_id))
        self.refresh()

    def finish_editing_stage(self, mode, stage_id):
        if self._editing_override == (mode, str(stage_id)):
            self._editing_override = None
            self.refresh()

    def _selection_changed(self, *_args):
        self._editing_override = None
        self.refresh()

    def options(self):
        trials = getattr(self.panel, "frame_trials", None)
        if self._trial_preview is not None and trials is not None and trials.manifest is not None and not trials.editable:
            return tuple((f"trial:{index}", self.tr("Пробный результат · кадр {frame}").format(frame=index + 1))
                         for index in trials.manifest["metadata"]["indices"])
        if self.runtime_mode() not in (UI_MODE_PIPELINE_LINEAR, UI_MODE_PIPELINE_GRAPH):
            return (("current", self.tr("Текущая операция")),)
        return (("current", self.tr("Текущий шаг")), ("final", self.tr("Конечный результат"))) + tuple(
            (stage_id, self.tr("{number}. {title}").format(number=index, title=title))
            for index, (stage_id, title) in enumerate(self.stages(), 1)
        )

    def select(self, target):
        target = str(target)
        if target.startswith("trial:"):
            self.panel.frame_trials.show_frame(int(target[6:]))
            return
        self.choice.target = self.active_stage_id() if self.choice.pinned and target == "current" else target
        self.refresh()

    def pin(self, pinned):
        target = self.resolved_target()
        if pinned and target:
            self.choice.target = target
            self.choice.pinned = True
        else:
            self.choice = PreviewChoice()
            self._choices[self._scope] = self.choice
        self.refresh()

    def resolved_target(self):
        return self.active_stage_id() if self.choice.target == "current" else self.choice.target

    def _sync_context(self):
        project, scope = self._context()
        project_changed = project != self._project
        if project_changed:
            self._choices.clear()
            self._project = project
        if project_changed or scope != self._scope:
            self._scope = scope
            self.choice = self._choices.setdefault(scope, PreviewChoice())
            self._editing_override = None
            self._active_id = ""
            self._final_image = self._final_display = None
            self._final_text = ""
            self._trace_scope = None
            popup = self.preview._preview_popup
            if popup is not None and isValid(popup):
                popup.close()

    def refresh(self, *_args):
        self._sync_context()
        self._editor_binding = self.authoring_binding()
        self._variant_result = self._variant_result_key()
        active = self.active_stage_id()
        if active != self._active_id:
            if not self.choice.pinned:
                self.choice.target = "current"
            self._active_id = active
        self._render()
        self.changed.emit()

    def _accept_preview(self):
        if self._rendering:
            return
        # A writer/restore supplies the final bitmap. Our own choice rendering
        # must never replace that retained final output.
        pixmap = self.preview.pixmap()
        image = pixmap.toImage().copy() if pixmap is not None and not pixmap.isNull() else None
        text = self.preview.text()
        self._sync_context()
        self._final_image, self._final_text = image, text
        # The output owner attaches publication after setPixmap/setText.
        scope = (self._project, self._scope)
        QTimer.singleShot(0, self, lambda: self._accept_publication(scope))

    def _accept_publication(self, expected_scope=None):
        if expected_scope is not None and expected_scope != self._context():
            return
        publication = displayed_publication(self.panel)
        if publication is not None:
            final_image = getattr(self.panel, "last_preview_qimg", None)
            self._final_image = QImage(final_image) if isinstance(final_image, QImage) and not final_image.isNull() else None
        self._final_display = ResultDisplay(publication, "result", "preview", "", "preview") if publication else None
        self._trace_scope = (self._project, self._scope)
        self.refresh()

    def _result_ready(self, *_args):
        self._sync_context()
        image = getattr(self.panel, "last_preview_qimg", None)
        if isinstance(image, QImage) and not image.isNull():
            self._final_image = image.copy()
        self._accept_publication()

    def _selected_image(self):
        from ..frame_trials.runtime import active_trials, trial_publication
        trials = active_trials(self.panel)
        if trials is not None and trials.editable:
            result = trials.selected_result
            if result is None:
                return None, None, self._trial_preview[1] if self._trial_preview else self.tr("Кадр ещё не рассчитан")
            publication = trial_publication(trials)
            target = self.resolved_target()
            if target == "final" or result.mode != "Pipeline":
                display = ResultDisplay(publication, "result", "preview", "", "preview") if publication else None
                return result.frame.preview_qimg, display, str(result.frame.text or "")
            for stage in collect_step_results(result.pipeline_trace):
                if stage.stage_id == target:
                    for material in stage.materials:
                        if material.direction != "input" and material.available and material.image is not None:
                            display = ResultDisplay(publication, target, material.direction, material.port_key, material.kind) if publication else None
                            return material.image, display, ""
                    return None, None, self.tr("У этого шага нет изображения результата")
            return None, None, self.tr("Изображение выбранного шага ещё не рассчитано")
        if self._trial_preview is not None:
            image, text = self._trial_preview
            return image, None, text
        target = self.resolved_target()
        scope = active_scope(self.panel)
        if target == "final" and scope is None:
            empty = self.tr("У результата нет изображения") if self._final_display is not None else self.tr("Результат ещё не рассчитан")
            return self._final_image, self._final_display, self._final_text or empty
        if target != "final" and target not in dict(self.stages()):
            return None, None, self.tr("Выбранный шаг недоступен")
        if scope is not None:
            run = scope.lab.selected_run()
            publication = variant_publication(run, scope.lab.study, self.panel.mw)
            if publication is None:
                return None, None, self.tr("Результат выбранного варианта ещё не рассчитан")
            if target == "final":
                image = getattr(run.frame, "preview_qimg", None)
                display = ResultDisplay(publication, "result", "preview", "", "preview")
                if isinstance(image, QImage) and not image.isNull():
                    return image, display, ""
                return None, display, self.tr("У результата нет изображения")
            trace = run.trace
            accepted = True
        else:
            trace = getattr(self.panel, "_pipeline_step_previews", None)
            publication = trace_publication(self.panel, trace)
            accepted = (self._trace_scope == (self._project, self._scope)
                        and publication is not None and publication == displayed_publication(self.panel))
        # Keep the accepted trace attached to its execution, never borrow a
        # previous ROI's trace after the output owner replaced its material.
        runtime = "chain" if self.runtime_mode() == UI_MODE_PIPELINE_LINEAR else "graph"
        if accepted and publication.runtime == runtime:
            for stage in collect_step_results(trace):
                if stage.stage_id != target:
                    continue
                for material in stage.materials:
                    if material.direction != "input" and material.available and material.image is not None:
                        display = ResultDisplay(publication, target, material.direction, material.port_key, material.kind)
                        return material.image, display, ""
                return None, None, self.tr("У этого шага нет изображения результата")
        return None, None, self.tr("Изображение выбранного шага ещё не рассчитано")

    def _render(self):
        image, display, text = self._selected_image()
        key = (int(image.cacheKey()) if image is not None else None, display, text, self.resolved_target())
        self.image, self.empty_text = image, text
        if key == self._last_image_key:
            return
        self._last_image_key = key
        self._rendering = True
        try:
            if image is None:
                self.preview.setText(text)
            else:
                self.preview.setPixmap(QPixmap.fromImage(image).scaled(
                    QSize(400, 160), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                ))
            self.preview.result_display = display
        finally:
            self._rendering = False
        self.image_changed.emit(image, text)

    def sync_controls(self, combo, pin):
        if self._trial_preview is not None and not self.panel.frame_trials.editable:
            trials = self.panel.frame_trials
            options = list(self.options())
            with QSignalBlocker(combo), QSignalBlocker(pin):
                existing = [(combo.itemData(i), combo.itemText(i)) for i in range(combo.count())]
                if existing != options:
                    combo.clear()
                    for key, title in options:
                        combo.addItem(title, key)
                combo.setCurrentIndex(combo.findData(f"trial:{trials.frame_index}"))
                pin.setChecked(False)
                pin.setEnabled(False)
            return
        options = list(self.options())
        if self.choice.target not in dict(options):
            title = self.tr("Конечный результат") if self.choice.target == "final" else self.tr("Закреплённый шаг недоступен")
            options.append((self.choice.target, title))
        with QSignalBlocker(combo), QSignalBlocker(pin):
            existing = [(combo.itemData(i), combo.itemText(i)) for i in range(combo.count())]
            if existing != options:
                combo.clear()
                for key, title in options:
                    combo.addItem(title, key)
            combo.setCurrentIndex(combo.findData(self.choice.target))
            pin.setChecked(self.choice.pinned)
            pin.setEnabled(self.choice.pinned or (bool(self.resolved_target()) and len(options) > 1))

    def can_open(self):
        return self.preview.has_preview_image() or bool(self.stages()) or bool(
            getattr(getattr(self.panel, "method_params_editor", None), "get_mode", lambda: "")()
        )

    def open_window(self, origin=None, settings_dialog=None):
        if self._trial_preview is not None and not self.panel.frame_trials.editable:
            from ..widgets.preview_popup import PreviewPopup
            if self.image is None:
                return None
            self.preview._close_preview_popup()
            popup = PreviewPopup(self.image.copy(), self.preview)
            self.preview._preview_popup = popup
            popup.destroyed.connect(lambda: self.preview._popup_destroyed(popup))
            popup.show()
            return popup
        from ..widgets.processing_preview_window import ProcessingPreviewWindow
        popup = self.preview._preview_popup
        if popup is not None and isValid(popup) and popup.isVisible():
            popup.raise_()
            popup.activateWindow()
            return popup
        self.refresh()
        popup = ProcessingPreviewWindow(self, origin, settings_dialog)
        self.preview._preview_popup = popup
        popup.destroyed.connect(lambda: self.preview._popup_destroyed(popup))
        popup.showFullScreen()
        popup.viewer.setFocus(Qt.FocusReason.OtherFocusReason)
        return popup

    def close(self):
        if isValid(self._context_timer):
            self._context_timer.stop()
        if isValid(self.preview):
            self.preview._close_preview_popup()

    def set_trial_preview(self, image, text):
        self._trial_preview = (image, text)
        self.preview.setToolTip(text)
        self._render()
        self.changed.emit()

    def clear_trial_preview(self):
        if self._trial_preview is not None:
            self._trial_preview = None
            self.preview.setToolTip("")
            self.preview._close_preview_popup()
            self.refresh()
