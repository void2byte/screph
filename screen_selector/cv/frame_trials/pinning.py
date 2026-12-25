"""One editable processing draft following the user's normal Canvas input."""
from dataclasses import replace
from hashlib import sha256

from PySide6.QtCore import QCoreApplication, QTimer

from ..async_ops.work_request import CVPanelWorkRequest
from .pinned_inputs import source_key, execute_pinned


class PinnedFrameSession:
    def __init__(self, owner):
        self.owner = owner
        self.active = False
        self.cache = {}
        self.current_key = ""
        self.generation = 0
        self.pending = False
        self.force_pending = False
        self.automatic = True
        self.auto_scope = "current"
        self.pending_batch = False
        self.rects = {}
        self.frame_rects = {}
        self.batch_cache = {}
        self.current_frame_ref = ""
        self.default_rect = None
        self.current_rect = None
        self._source_token = None
        self.timer = QTimer(owner)
        self.timer.setSingleShot(True)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._refresh_pending)

    def _refresh_pending(self):
        if not self.active:
            return
        if self.pending_batch:
            if self.owner.is_running or self.owner.panel.context_ports.jobs.is_running:
                self.owner.cancel()
                return
            self.pending_batch = False
            try:
                self.owner.start_batch(all_frames=self.auto_scope == "all")
            except (ValueError, RuntimeError, OSError) as exc:
                self.owner._present(None, str(exc))
        else:
            self.refresh()

    def enter(self):
        owner = self.owner
        if self.active:
            return
        if owner.is_running:
            raise ValueError(QCoreApplication.translate("owner", "Дождитесь завершения текущей проверки."))
        restored = owner.session_drafts.begin()
        if restored is None:
            owner._capture()
        else:
            owner._input_snapshot = owner.panel.context_ports.input.capture_full_image(owner.panel)
            if owner._input_snapshot is None:
                raise ValueError(QCoreApplication.translate("owner", "На Canvas нет доступного изображения."))
        self.default_rect = tuple(owner._input_snapshot.rect)
        self.current_rect = self.default_rect
        self.rects.clear()
        self.frame_rects.clear()
        owner.clear_current()
        owner.editor_scope.enter()
        try:
            # Restoring widgets already belongs to this trial. Their runtime
            # projections must not fall through to another editor's scope.
            self.active = owner.viewing = True
            if restored is not None:
                owner.session_drafts.restore(restored)
            else:
                self.automatic = True
                self.auto_scope = "current"
            self.current_rect = self.default_rect
            owner._identity = owner._source_identity()
            owner.canvas_roi.activate(self.default_rect)
            self.current_key = ""
            self._source_token = None
            self.generation += 1
            if restored is not None and restored["comparison"]:
                owner.comparison.set_enabled(True)
        except Exception:
            # A failed resume must leave the ordinary editor and Canvas usable.
            self.stop()
            owner.comparison.clear()
            owner.editor_scope.leave(allow_source_change=True)
            owner.viewing = False
            owner.changed.emit()
            raise
        owner.panel.automatic_compute.invalidate()
        owner.changed.emit()
        self.source_changed()

    def source_changed(self):
        if not self.active:
            return
        source = self.owner.panel.mw.canvas_controller.image_source
        token = None if source is None else (int(source.image.cacheKey()), source.source_ref, source.frame_ref)
        if token == self._source_token:
            return
        roi = getattr(self.owner, "canvas_roi", None)
        if roi is not None:
            roi.pause_for_source()
        self._source_token = token
        self.generation += 1
        self.pending = True
        owner = self.owner
        owner.selected_result = None
        owner._preview_generation += 1
        owner._pending_preview = None
        owner._preview_jobs.cancel("Pinned input changed")
        owner._present(None, QCoreApplication.translate("owner", "Проверка на кадрах · загрузка изображения…"))
        owner._refresh_runtime()
        self.timer.start()

    def refresh(self, *, force=False):
        owner = self.owner
        if not self.active or owner._closed.is_set():
            return False
        if owner.is_running or owner.panel.context_ports.jobs.is_running:
            self.pending = True
            self.force_pending = self.force_pending or force
            owner.cancel()
            return False
        force = force or self.force_pending
        self.force_pending = False
        self.pending = False
        try:
            source = owner.panel.context_ports.input.capture_pinned_source(owner.panel)
            if source is None:
                raise ValueError(QCoreApplication.translate("owner", "На Canvas нет доступного изображения."))
            canvas_source = owner.panel.mw.canvas_controller.image_source
            self.current_frame_ref = str(canvas_source.frame_ref or "")
            source_id = source_key(source) + ":" + self.current_frame_ref
            self.current_rect = self.rects.get(source_id, self.default_rect)
            key = (source_id, owner._draft_generation, self.current_rect)
            self.current_key = key[0]
            if self.current_frame_ref:
                self.frame_rects[self.current_frame_ref] = self.current_rect
            roi = getattr(owner, "canvas_roi", None)
            if roi is not None:
                roi.source_changed(source_id)
            cached = self.cache.get(key)
            if cached and not force:
                owner.run_id, owner.manifest = cached
                owner._run_generation = owner._draft_generation
                owner.show_frame(0)
                return True
            batch = self.batch_cache.get((self.current_frame_ref, key[1], self.current_rect))
            if batch and not force and sha256(source.image.tobytes()).hexdigest() == batch[3]:
                owner.run_id, index, owner.manifest, _digest = batch
                owner._run_generation = owner._draft_generation
                owner.show_frame(index)
                return True
            if not force and not self.automatic:
                owner.run_id, owner.manifest = "", None
                owner._present(None, QCoreApplication.translate(
                    "owner", "Проверка на кадрах · нажмите «Пересчитать проверку» для этого изображения."))
                return True
            template = owner._capture()
            template = replace(template, roi_rect=self.current_rect)
            if cached:
                owner.store.clear_run(cached[0])
                del self.cache[key]
            run_id = owner.store.create_run({
                "indices": [0], "recipe": template.execution_recipe().to_dict(),
                "mode": template.mode, "ui_mode": template.ui_mode,
                "roi_rect": list(template.roi_rect), "full_image": template.is_full_image,
                "pinned": True, "source_ref": source.canonical_source_ref,
                "source_key": key[0], "draft_generation": key[1],
            })
            owner.run_id = run_id
            owner.manifest = owner.store.inspect_run(run_id)
            owner._run_generation = key[1]
            owner.frame_index = 0
            owner.selected_result = None
            owner.is_running = owner.viewing = True
            owner._show_pending()
            generation = self.generation
            lifetime, store = owner._lifetime, owner.store

            def complete(result):
                owner.is_running = False
                if owner._closed.is_set():
                    return
                manifest = result.value if result.status.value == "succeeded" else store.inspect_run(run_id)
                if manifest["state"] == "running":
                    manifest = store.finish_run(run_id, "cancelled" if result.status.value in {"cancelled", "stale"} else "failed")
                if result.status.value == "succeeded":
                    self.cache[key] = (run_id, manifest)
                if self.active and generation == self.generation and key[1] == owner._draft_generation:
                    owner.run_id, owner.manifest = run_id, manifest
                    owner.show_frame(0)
                    if result.error is not None:
                        owner._present(None, result.error.message)
                elif run_id not in {value[0] for value in self.cache.values()}:
                    store.clear_run(run_id)
                owner.completed.emit(manifest)
                owner.changed.emit()
                if self.active and self.pending:
                    self.timer.start()

            job = CVPanelWorkRequest(template.owner_id, run_id,
                lambda token: lifetime.execute(lambda token: execute_pinned(template, source, store, run_id, token), token),
                lambda: run_id if self.active and generation == self.generation
                and key[1] == owner._draft_generation and not owner._closed.is_set() else "",
                force_save=False, operation="frame_trial")
            if not owner.panel.context_ports.jobs.submit(job, complete):
                owner.is_running = False
                owner.store.clear_run(run_id)
                return False
            owner.changed.emit()
            return True
        except (ValueError, RuntimeError, OSError) as exc:
            owner.is_running = False
            owner._present(None, str(exc))
            owner.changed.emit()
            return False

    def authored(self):
        self.generation += 1
        self.pending = False
        # Old recipes are never presented as current. Explicit saved runs survive.
        for run_id, _manifest in self.cache.values():
            self.owner.store.clear_run(run_id)
        self.cache.clear()
        for run_id, _index, _manifest, _digest in self.batch_cache.values():
            self.owner.store.clear_run(run_id)
        self.batch_cache.clear()
        if self.automatic:
            self.pending = True
            self.pending_batch = self.auto_scope != "current"
            self.timer.start()

    def roi_changed(self, rect):
        if not self.active or not self.current_key:
            return
        rect = tuple(float(value) for value in rect)
        if rect == self.current_rect:
            return
        self.current_rect = self.rects[self.current_key] = rect
        if self.current_frame_ref:
            self.frame_rects[self.current_frame_ref] = rect
        self.generation += 1
        self.owner.selected_result = None
        self.owner._preview_generation += 1
        self.owner._pending_preview = None
        self.owner._preview_jobs.cancel("Trial ROI changed")
        self.owner._present(None, QCoreApplication.translate(
            "self.owner", "Рамка изменена. Результат этого изображения устарел."))
        self.owner._refresh_runtime()
        if self.automatic:
            self.pending = True
            self.timer.start()

    def register_batch(self, manifest):
        for entry in manifest["frames"]:
            source = entry.get("source", {})
            ordinal = source.get("source_frame_ordinal")
            frame_ref = f"{source.get('asset_id')}@{source.get('asset_revision_id')}:{'' if ordinal is None else ordinal}"
            details = source.get("execution_recipe", {}).get("execution_settings", {}).get("frame_trial", {})
            rect = tuple(details.get("roi_rect", ()))
            self.batch_cache[(frame_ref, self.owner._draft_generation, rect)] = (
                manifest["run_id"], entry["frame_index"], manifest, details.get("raw_input_sha256", ""))

    def stop(self):
        roi = getattr(self.owner, "canvas_roi", None)
        if roi is not None:
            roi.deactivate()
        self.active = False
        self.pending = False
        self.force_pending = False
        self.pending_batch = False
        self.generation += 1
        self.timer.stop()

    def clear(self):
        for run_id, _manifest in self.cache.values():
            self.owner.store.clear_run(run_id)
        self.cache.clear()
        for run_id, _index, _manifest, _digest in self.batch_cache.values():
            self.owner.store.clear_run(run_id)
        self.batch_cache.clear()

    def saved_run_ids(self):
        return tuple(dict.fromkeys(value[0] for value in (*self.cache.values(), *self.batch_cache.values())))
