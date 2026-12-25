"""CV-owned trial lifecycle; Capture and ordinary result owners remain read-only."""
from dataclasses import replace
import json
import logging
import numpy as np
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal, Qt
from PySide6.QtWidgets import QMenu
from runtime.qt_jobs import QtJobController

from screen_selector.capture.application.temporal_reader import TemporalInputSnapshot
from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.cv.async_ops.work_request import CVPanelWorkRequest
from screen_selector.cv.panel.apply_handler import capture_apply_request
from screen_selector.cv.panel.constants import get_current_algo_mode_key, get_current_algo_ui_mode
from screen_selector.cv.variant_lab.editor_scope import active_scope

from .execution import run_frames, TrialWorkLifetime
from .store import FrameTrialStore


class FrameTrialsController(QObject):
    changed = Signal()
    completed = Signal(object)
    frame_finished = Signal(str, int, int, int, object)

    def __init__(self, panel, *, store=None):
        super().__init__(panel)
        self.panel = panel
        self._store = store if store is not None else FrameTrialStore()
        self._lifetime = TrialWorkLifetime(self._store)
        self.host = None
        self.run_id = ""
        self.manifest = None
        self.frame_index = -1
        self.viewing = False
        self.is_running = False
        self._closed = Event()
        self._identity = None
        self._connections = []
        self._progress_generation = ""
        self._ordinary_metrics = None
        self._preview_generation = 0
        self._pending_preview = None
        self.selected_result = None
        self._snapshot = None
        self._service = None
        self._input_snapshot = None
        self._draft_generation = 0
        self._run_generation = 0
        self._rerun_pending = False
        self._batch_run = False
        from .editor_scope import TrialEditorScope
        self.editor_scope = TrialEditorScope(panel, self.authored)
        from .pinning import PinnedFrameSession
        self.pin_session = PinnedFrameSession(self)
        from .session_drafts import FrameTrialDrafts
        self.session_drafts = FrameTrialDrafts(self)
        from .canvas_roi import TrialCanvasRoi
        self.canvas_roi = TrialCanvasRoi(self)
        from .comparison import TrialCanvasComparison
        self.comparison = TrialCanvasComparison(self)
        self._edit_timer = QTimer(self)
        self._edit_timer.setSingleShot(True)
        self._edit_timer.setInterval(250)
        self._edit_timer.timeout.connect(self.rerun)
        self._preview_jobs = QtJobController(self, current_context_revision=self._preview_revision)
        self._preview_jobs.finished.connect(self._preview_ready)
        self._preview_jobs.idle.connect(self._dispatch_preview)
        self.frame_finished.connect(self._on_frame)
        self._watch = QTimer(self)
        self._watch.setInterval(200)
        self._watch.timeout.connect(self._check_source)
        self._watch.start()
        canvas = getattr(panel.mw, "canvas_controller", None)
        signal = getattr(canvas, "source_image_changed", None)
        if signal is not None:
            panel.bind_external_signal(signal, self.source_changed)
        panel.context_ports.close_callbacks.append(self.close)
        panel.preview.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        panel.preview.customContextMenuRequested.connect(self._preview_menu)

    @property
    def pinned(self):
        return self.pin_session.active

    @property
    def editable(self):
        return self.editor_scope.active

    @property
    def store(self):
        if self._store is None:
            self._store = FrameTrialStore()
            self._lifetime = TrialWorkLifetime(self._store)
        return self._store

    def bind_host(self, host):
        if self.host is not None and getattr(self.host, "frame_trials", None) is self:
            self.host.frame_trials = None
        self.host = host
        if host is not None:
            host.frame_trials = self

    def _source_identity(self):
        model = getattr(self.panel, "_capture_model", None)
        manager = getattr(model, "frame_manager", None)
        canvas = getattr(self.panel.mw, "canvas_controller", None)
        return (getattr(canvas, "_project_generation", None),
                getattr(manager, "timeline_id", None), getattr(manager, "timeline_revision", None),
                getattr(manager, "external_source_generation", None))

    def _check_source(self):
        self.session_drafts.target()  # Retire old project drafts even while the mode is off.
        if self.pinned:
            if not self.session_drafts.is_current() or self._identity[0] != self._source_identity()[0]:
                self.leave_preview()
            else:
                self.pin_session.source_changed()
            return
        if self._identity is not None and (self._source_identity() != self._identity
                or self.editable and not self.editor_scope.can_restore()):
            if self.is_running:
                self.cancel()
            self.leave_preview()
            self._identity = None

    def selected_indices(self):
        if self.host is None:
            return ()
        indices = set()
        for row in self.host.get_interval_selection_snapshot().selections:
            if row.interval is not None and not row.is_draft:
                start, end = row.interval.normalized_start_frame, row.interval.normalized_end_frame
                if start < 0 or end >= self.host._state.frame_count:
                    raise ValueError(self.tr("Выделение выходит за границы таймлайна."))
                if end - start + 1 > 10000:
                    raise ValueError(self.tr("Для одной проверки выберите не более 10000 кадров."))
                indices.update(range(start, end + 1))
        if len(indices) > 10000:
            raise ValueError(self.tr("Для одной проверки выберите не более 10000 кадров."))
        return tuple(sorted(indices))

    def can_start(self):
        return bool(not self._closed.is_set() and self.host is not None
                    and self.host._recording_state == "stopped"
                    and not self.panel.context_ports.jobs.is_running
                    and not self.is_running and self.selected_indices())

    def _capture(self):
        from screen_selector.program_mode_runtime import program_mode_projection_error
        error = program_mode_projection_error(self.panel)
        if error:
            raise ValueError(str(error))
        if active_scope(self.panel) is not None:
            raise ValueError(self.tr("Сначала вернитесь из сравнения вариантов к текущей обработке."))
        mode, ui_mode = get_current_algo_mode_key(self.panel), get_current_algo_ui_mode(self.panel)
        if ui_mode not in {"single_method", "pipeline_linear", "pipeline_graph"}:
            raise ValueError(self.tr("Выберите операцию, цепочку или граф обработки."))
        full = self.panel.apply_to_full_image_chk.isChecked()
        ports = self.panel.context_ports
        source = self._input_snapshot if self.editable else (
            ports.input.capture_full_image(self.panel) if full else ports.input.capture_selected_roi(self.panel))
        if source is None:
            raise ValueError(self.tr("Выберите область обработки или включите обработку полного изображения."))
        if not self.editable:
            self._input_snapshot = source
        if source.presentation_id or source.ancestor_execution_recipe or source.data_kind != "image":
            raise ValueError(self.tr("Проверка кадров требует исходного изображения. Выбранное представление не подменяется исходником."))
        if source.roi_shape_mask is not None and not np.all(source.roi_shape_mask):
            raise ValueError(self.tr("Для проверки кадров выберите прямоугольную область обработки."))
        runtime = getattr(self.panel.pipeline_editor, "get_runtime_mode_key", lambda: "")()
        request = capture_apply_request(self.panel, input_snapshot=source, mode=mode, ui_mode=ui_mode,
                                        pipeline_runtime=runtime, force_save=False, is_full_image=full,
                                        show_warning_dialogs=False, explicit_run=True)
        recipe = request.execution_recipe()
        if request.calibration_source_json:
            raise ValueError(self.tr("Проверка кадров не переносит привязку калибровки текущего источника."))
        if len(recipe.inputs) != 1 or recipe.lineage.derived:
            raise ValueError(self.tr("Для проверки нужен один вход — исходный кадр."))
        if request.method_flow_json and json.loads(request.method_flow_json).get("execution_family", "frame") != "frame":
            raise ValueError(self.tr("Временную схему запускайте в обработке последовательности."))
        return replace(request, force_save=False, auto_save_on_apply=False, persistence_admission=None)

    def start(self):
        return self.start_batch()

    def start_batch(self, *, all_frames=False):
        if self.host is None:
            raise ValueError(self.tr("Для пакетной проверки откройте таймлайн с изображениями."))
        if not self.pinned:
            self.set_pinned(True)
        if self.is_running:
            raise ValueError(self.tr("Дождитесь завершения текущего расчёта."))
        indices = tuple(range(self.host._state.frame_count)) if all_frames else self.selected_indices()
        if not indices or len(indices) > 10000:
            raise ValueError(self.tr("Для пакетной проверки нужно от 1 до 10000 кадров."))
        identity = self._source_identity()
        service = CaptureTemporalSourceService(self.panel._capture_model.frame_manager)
        entries = tuple(replace(service.freeze_range(index, index).entries[0], sequence_number=i)
                        for i, index in enumerate(indices))
        self._snapshot = TemporalInputSnapshot(uuid4().hex, entries, identity[1], identity[2])
        self._service = service
        self.pin_session.clear()
        self._batch_run = True
        self.pin_session.timer.stop()
        self.frame_index = self.host._state.current_frame
        return self._run(self._capture(), identity)

    def authored(self):
        if not self.editable or self.editor_scope.binding:
            return
        self._draft_generation += 1
        self.selected_result = None
        self._preview_generation += 1
        self._pending_preview = None
        self._preview_jobs.cancel("Trial draft changed")
        self._present(None, self.tr("Настройки проверки изменены. Нажмите «Пересчитать проверку» для текущего изображения."))
        self._refresh_runtime()
        if self.pinned:
            self.pin_session.authored()
            return
        from ..panel.params import auto_recalculate_result_enabled
        if auto_recalculate_result_enabled(self.panel):
            self._edit_timer.start()

    def set_pinned(self, enabled):
        if enabled:
            self.pin_session.enter()
        else:
            self.leave_preview()

    def source_changed(self, *_args):
        if self.pinned:
            if not self.session_drafts.is_current() or self._identity[0] != self._source_identity()[0]:
                self.leave_preview()
            else:
                self.pin_session.source_changed()

    def intercept_context_change(self):
        """Keep input navigation; release the editor before another subject hydrates."""
        self.session_drafts.target()
        if not self.pinned or not self.editable:
            return False
        if not self.session_drafts.is_current():
            self.leave_preview(sync_ordinary=False)
            return False
        self.source_changed()
        return True

    def roi_changed(self, rect):
        self.pin_session.roi_changed(rect)

    def rerun(self):
        if self.pinned:
            return self.pin_session.refresh(force=True)
        if not self.editable or self._snapshot is None or self._closed.is_set():
            return False
        if self._source_identity() != self._identity:
            self.leave_preview()
            return False
        if self.is_running or self.panel.context_ports.jobs.is_running:
            self._rerun_pending = True
            self.cancel()
            return False
        self._rerun_pending = False
        request = self._capture()
        return self._run(request, self._identity)

    def _run(self, request, identity):
        indices = tuple(entry.timeline_placement.timeline_frame_index for entry in self._snapshot.entries)
        # The inspected image is recomputed first, then the rest of the frozen selection.
        entries = sorted(self._snapshot.entries, key=lambda entry:
                         entry.timeline_placement.timeline_frame_index != self.frame_index)
        snapshot = replace(self._snapshot, entries=tuple(replace(entry, sequence_number=i) for i, entry in enumerate(entries)))
        reader = self._service.create_reader(snapshot)
        if self.run_id:
            self.store.clear_run(self.run_id)
        self.selected_result = None
        self._preview_generation += 1
        self._pending_preview = None
        self._preview_jobs.cancel("Trial recomputed")
        self._run_generation = generation = self._draft_generation
        metadata = {"recipe": request.execution_recipe().to_dict(), "indices": list(indices),
                    "mode": request.mode, "ui_mode": request.ui_mode, "roi_rect": list(request.roi_rect),
                    "full_image": request.is_full_image, "timeline_id": identity[1],
                    "timeline_revision": identity[2], "source_generation": identity[3],
                    "draft_generation": generation}
        run_id = self.store.create_run(metadata)
        self.run_id, self._identity = run_id, identity
        self._progress_generation = run_id
        self.manifest = self.store.inspect_run(run_id)
        self.is_running, self.viewing = True, True
        if self.frame_index not in indices and not self.pinned:
            self.frame_index = indices[0]
        self.panel.automatic_compute.invalidate()
        self._show_pending()
        store, closed, lifetime = self.store, self._closed, self._lifetime
        roi_rects = dict(self.pin_session.frame_rects) if self.pinned else {}
        def progress(*args):
            if not closed.is_set():
                self.frame_finished.emit(*args)
        def work(token):
            return lifetime.execute(lambda token: run_frames(request, snapshot, reader, store, run_id, token, progress,
                                                             roi_rects=roi_rects), token)
        job = CVPanelWorkRequest(request.owner_id, run_id, work,
                                lambda: run_id if not closed.is_set() and self._source_identity() == identity
                                and generation == self._draft_generation else "",
                                force_save=False, operation="frame_trial")
        try:
            accepted = self.panel.context_ports.jobs.submit(job, self._on_done)
        except Exception:
            self.is_running = False
            self.clear_current()
            raise
        if not accepted:
            self.is_running = False
            self.clear_current()
            return False
        self.changed.emit()
        return True

    def _on_frame(self, run_id, index, done, total, entry):
        if (self._closed.is_set() or run_id != self.run_id or run_id != self._progress_generation
                or self._source_identity() != self._identity):
            return
        self.manifest["frames"].append(entry)
        progress = getattr(self.panel, "_progress_widget", None)
        if progress is not None:
            progress.update_progress(done * 100 // total, self.tr("Проверка кадров: {done}/{total}").format(done=done, total=total))
        if self.frame_index == index and self.viewing and not (self.pinned and self.pin_session.pending):
            self.show_frame(index)
        self.changed.emit()
        self.panel.preview_selection.refresh()

    def _on_done(self, result):
        self.is_running = False
        self._progress_generation = ""
        if self._closed.is_set():
            return
        state = result.status.value
        if state != "succeeded":
            self.store.finish_run(self.run_id, "cancelled" if state in {"cancelled", "stale"} else "failed")
        self.manifest = result.value if state == "succeeded" else self.store.inspect_run(self.run_id)
        self._batch_run = False
        if self.pinned and state == "succeeded":
            self.pin_session.register_batch(self.manifest)
        if self.viewing and result.error is not None:
            self.panel.metrics_label.setText(str(result.error.message))
        if self.viewing and self._identity == self._source_identity() and not (self.pinned and self.pin_session.pending):
            self.show_frame(self.frame_index)
        self.changed.emit()
        self.completed.emit(self.manifest)
        if self._rerun_pending and self.editable:
            QTimer.singleShot(0, self, self.rerun)
        elif self.pinned and self.pin_session.pending:
            self.pin_session.timer.start()

    def _show_pending(self):
        text = self.tr("Пробный результат · текущее изображение: ещё не рассчитан") if (
            self.manifest is not None and self.manifest["metadata"].get("pinned")) else self.tr(
                "Пробный результат · кадр {frame}: ещё не рассчитан").format(frame=self.frame_index + 1)
        if self.manifest is not None and self.manifest["state"] in {"failed", "cancelled"}:
            text += "\n" + self.tr("Проверка остановлена.")
        self._present(None, text)

    def _present(self, image, text):
        if self._ordinary_metrics is None:
            self._ordinary_metrics = self.panel.metrics_label.text()
        self.panel.metrics_label.setText(text[:500])
        self.panel.preview_selection.set_trial_preview(image, text)

    def show_frame(self, index):
        if not self.run_id or self.manifest is None:
            return False
        indices = self.manifest["metadata"]["indices"]
        if index not in indices:
            return False
        self.viewing, self.frame_index = True, index
        self.selected_result = None
        self.panel.automatic_compute.invalidate()
        if self.editable and self._run_generation != self._draft_generation:
            self._present(None, self.tr("Настройки проверки изменены. Нажмите «Пересчитать проверку» для текущего изображения."))
            self._refresh_runtime()
            return True
        entry = next((row for row in self.manifest["frames"] if row["frame_index"] == index), None)
        if entry is None:
            self._show_pending()
        else:
            text = (self.tr("Пробный результат · текущее изображение") if self.manifest["metadata"].get("pinned")
                    else self.tr("Пробный результат · кадр {frame}").format(frame=index + 1))
            detail = entry["error"] or entry["text"]
            if detail:
                text += "\n" + detail
            elif entry["image"] is None:
                text += "\n" + self.tr("У результата нет изображения.")
            self._preview_generation += 1
            self._preview_jobs.cancel("Another trial preview selected")
            self._present(None, text + "\n" + self.tr("Загрузка…"))
            run_id = self.run_id
            self._pending_preview = (run_id, index, text, self._preview_revision())
            self._dispatch_preview()
        self._refresh_runtime()
        self.changed.emit()
        return True

    def intercept_navigation(self, index):
        if self.pinned:
            return False
        if not self.viewing:
            return False
        identity = self._source_identity()
        metadata = self.manifest["metadata"] if self.manifest is not None else {}
        if identity is None or identity[1] is None or tuple(metadata.get(key) for key in
                                     ("timeline_id", "timeline_revision", "source_generation")) != identity[1:]:
            self._preview_generation += 1
            self._pending_preview = None
            self._preview_jobs.cancel("Saved trial belongs to another timeline")
            self._present(None, self.tr("Проверка относится к другому таймлайну. Выберите её кадр в списке над превью."))
            return True
        if self.show_frame(index):
            return True
        self.frame_index = index
        self._preview_generation += 1
        self._pending_preview = None
        self._preview_jobs.cancel("Frame outside trial")
        self._present(None, self.tr("Этот кадр не входит в проверку."))
        return True

    def leave_preview(self, *, preserve_adopted=False, sync_ordinary=True):
        pinned = self.pinned
        if pinned:
            self.session_drafts.remember()
        target_changed = pinned and not self.editor_scope.can_restore()
        self.pin_session.stop()
        self.comparison.clear()
        self._edit_timer.stop()
        self._rerun_pending = False
        if self.is_running and self.editable:
            self._progress_generation = ""
            self.cancel()
        self.editor_scope.leave(allow_source_change=pinned)
        self.viewing = False
        self.selected_result = None
        self._preview_generation += 1
        self._pending_preview = None
        self._preview_jobs.cancel("Trial preview closed")
        self.panel.preview_selection.clear_trial_preview()
        if self._ordinary_metrics is not None:
            self.panel.metrics_label.setText(self._ordinary_metrics)
            self._ordinary_metrics = None
        self.changed.emit()
        self._refresh_runtime()
        router = getattr(self.panel, "roi_source_router", None)
        if router is not None:
            router.refresh(initial=True)
        if target_changed and sync_ordinary:
            canvas = getattr(self.panel.mw, "canvas_controller", None)
            subject = getattr(canvas, "selection_subject", None)
            self.panel.sync_to_selected_element(getattr(subject, "id", None), stale_policy="clear",
                                                preserve_cv_draft=preserve_adopted)

    def use_configuration(self):
        if not self.editable or self.is_running:
            return False
        if self.pinned:
            self.session_drafts.remember()
        self.editor_scope.apply_to_ordinary(allow_source_change=self.pinned)
        self.leave_preview(preserve_adopted=True)
        return True

    def save_current(self):
        if (self.is_running or not self.run_id
                or self.editable and self._run_generation != self._draft_generation
                or self.pinned and (self.pin_session.pending or self.selected_result is None)):
            return False
        store, run_id = self.store, self.run_id
        run_ids = self.pin_session.saved_run_ids() if self.pinned else (run_id,)
        def work(token):
            for identifier in run_ids or (run_id,):
                token.checkpoint()
                store.save_run(identifier)
            return store.inspect_run(run_id)
        return self._submit_storage(work, self._saved)

    def _saved(self, manifest):
        self.manifest = manifest
        self.changed.emit()

    def _submit_storage(self, work, callback):
        if self.panel.context_ports.jobs.is_running:
            return False
        owner = self.panel.execution_context.owner_id
        revision, lifetime, identity = uuid4().hex, self._lifetime, self._source_identity()
        target = self.session_drafts.target()
        context_revision = self.session_drafts.context_revision
        preview_generation = self._preview_generation
        def current():
            return (not self._closed.is_set() and self._source_identity() == identity
                    and self.session_drafts.target() == target
                    and self.session_drafts.context_revision == context_revision
                    and self._preview_generation == preview_generation)
        self.is_running = True
        def complete(result):
            self.is_running = False
            if not self._closed.is_set():
                if current() and result.status.value == "succeeded":
                    callback(result.value)
                elif current() and result.error is not None:
                    self.panel.metrics_label.setText(str(result.error.message))
                self.changed.emit()
                if self.pinned and self.pin_session.pending:
                    self.pin_session.timer.start()
        request = CVPanelWorkRequest(owner, revision, lambda token: lifetime.execute(work, token),
                                     lambda: revision if current() else "", force_save=False,
                                     operation="trial_storage")
        accepted = self.panel.context_ports.jobs.submit(request, complete)
        if not accepted:
            self.is_running = False
        return accepted

    def open_saved(self, run_id):
        if self.is_running:
            return False
        store = self.store
        def opened(manifest):
            if not manifest["saved"]:
                raise ValueError(self.tr("Проверка не сохранена."))
            self.clear_current()
            self.run_id, self.manifest = run_id, manifest
            self._identity = self._source_identity()
            self.show_frame(manifest["metadata"]["indices"][0])
        return self._submit_storage(lambda token: store.read_run(run_id), opened)

    def clear_current(self):
        if self.is_running:
            return False
        self.leave_preview()
        self.pin_session.clear()
        if self.run_id:
            self.store.clear_run(self.run_id)
        self.run_id, self.manifest, self.frame_index = "", None, -1
        self.changed.emit()
        return True

    def cancel(self):
        if self.is_running:
            self.panel.context_ports.jobs.cancel("Frame trial cancelled")

    def _preview_revision(self):
        return f"{self.run_id}:{self.frame_index}:{self._preview_generation}:{self.viewing}"

    def _dispatch_preview(self, *_args):
        if self._closed.is_set() or self._preview_jobs.is_running or self._pending_preview is None:
            return
        run_id, index, text, revision = self._pending_preview
        self._pending_preview = None
        store, lifetime = self.store, self._lifetime
        self._preview_jobs.start("cv_trial_preview", lambda job, token: lifetime.execute(
            lambda token: (store.read_image(run_id, index), store.read_result(run_id, index), text), token),
            context_revision=revision, timeout_seconds=30)

    def _preview_ready(self, result):
        if (self._closed.is_set() or not self.viewing
                or result.request.context_revision != self._preview_revision()):
            return
        if result.status.value != "succeeded":
            if result.error is not None:
                self._present(None, str(result.error.message))
            return
        image, self.selected_result, text = result.value
        self._present(image, text)
        self._refresh_runtime()

    def _refresh_runtime(self):
        from ..panel.segmentation import refresh_selected_outputs_bar
        refresh_selected_outputs_bar(self.panel)
        editor = getattr(self.panel, "pipeline_linear_editor", None)
        if editor is not None:
            editor.refresh_step_previews()
        graph = getattr(self.panel, "pipeline_graph_editor", None)
        if graph is not None:
            graph._schedule_runtime_ui_refresh(immediate=True)
        if self.comparison.enabled:
            try:
                self.comparison.show_current()
            except (ValueError, RuntimeError) as exc:
                self.panel.metrics_label.setText(str(exc))

    def invoke(self, key):
        try:
            if key == "run":
                self.start_batch()
            elif key == "all":
                self.start_batch(all_frames=True)
            elif key == "save":
                self.save_current()
            elif key == "clear":
                self.clear_current()
            elif key == "leave":
                self.leave_preview()
            elif key == "use":
                self.use_configuration()
            elif key.startswith("open:"):
                self.open_saved(key[5:])
        except (ValueError, RuntimeError, OSError) as exc:
            logging.getLogger(__name__).warning("Frame trial action %s failed: %s", key, exc)
            self.panel.metrics_label.setText(str(exc))

    def _preview_menu(self, position):
        from ..context_feedback.menu import add_result_message
        from .menu import add_actions
        menu = QMenu(self.panel.preview)
        actions = add_actions(menu, self)
        add_result_message(menu, self.panel.preview)
        try:
            selected = menu.exec(self.panel.preview.mapToGlobal(position))
            if selected in actions:
                self.invoke(actions[selected])
        finally:
            menu.deleteLater()

    def close(self):
        if self._closed.is_set():
            return
        self._closed.set()
        self.session_drafts.clear()
        self._watch.stop()
        self.pin_session.stop()
        self.comparison.close()
        self._edit_timer.stop()
        self._preview_jobs.cancel("Trial owner closed")
        self.bind_host(None)
        if self.is_running:
            self.cancel()
        if self._lifetime is not None:
            self._lifetime.close()
