from pathlib import Path
from collections.abc import Mapping
import logging

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QPixmap

from .capture_preview import CapturePreviewPreparer
from screen_selector.selector.ui.canvas.widgets.frame_loading_overlay import (
    CanvasFrameLoadingOverlay,
)
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource

from screen_selector.cv.action_consumer.exports import (
    ActionCvExportValidationError,
    ActionCvProjectGraphImporter,
)

ACTION_CV_LLM_SETTINGS_TARGET = "capture_action_cv_llm"
ACTION_CV_LLM_SETTINGS_PAGE = "action_cv_llm"


class CaptureBridge:
    def __init__(self, main_window):
        self.mw = main_window
        self._preview_preparer = None
        self._publishing_preview = False
        self._frame_loading_overlay = None
        self._loading_frame = None

    def _is_recording(self):
        widget = getattr(self.mw, "screen_capture_widget", None)
        getter = getattr(widget, "is_recording", None)
        return bool(getter()) if callable(getter) else False

    def on_timeline_selection_changed(self) -> None:
        self.mw.canvas_controller.set_selected_image_ranges(
            self.mw.screen_capture_widget.get_selected_timeline_source_ranges()
        )

    def _invalidate_preview(self, *_args):
        if self._publishing_preview:
            return
        if self._preview_preparer is not None:
            self._preview_preparer.invalidate()
        self._set_loading_frame(None)

    def pending_frame_publication(self):
        """The timeline frame whose pixels are still on their way to Canvas, or None.

        Selecting a frame is synchronous, its publication on Canvas is not. A
        frame whose loading failed stays pending until another one is selected.
        """
        return self._loading_frame

    def _set_loading_frame(self, frame_index):
        self._loading_frame = frame_index
        if self._frame_loading_overlay is None and frame_index is not None:
            parent = getattr(self.mw, "canvas_workspace", None)
            if parent is None:
                parent = self.mw.canvas_controller.primary_view
            self._frame_loading_overlay = CanvasFrameLoadingOverlay(parent)
        if self._frame_loading_overlay is not None:
            self._frame_loading_overlay.set_loading_frame(frame_index)

    def _ensure_preview_preparer(self):
        if self._preview_preparer is None:
            self._preview_preparer = CapturePreviewPreparer(self.mw.canvas_controller)
            self._preview_preparer.ready.connect(self._publish_prepared_preview)
            self._preview_preparer.failed.connect(self._preview_failed)
            self.mw.canvas_controller.source_image_changed.connect(self._invalidate_preview)
            self.mw.screen_capture_widget.controller.model.frame_manager.frames_cleared.connect(
                self._invalidate_preview
            )
            self.mw.screen_capture_widget.controller.model.frame_manager.storage_frame_ready.connect(
                self._on_stored_frame_ready
            )
            state_signal = getattr(
                self.mw.screen_capture_widget.controller.model,
                "external_frame_state_changed", None,
            )
            if state_signal is not None:
                state_signal.connect(self._on_frame_load_state_changed)
            QCoreApplication.instance().aboutToQuit.connect(self._preview_preparer.close)

    def _prepare_timeline_preview(self, source, *, selected_frame=None):
        self._ensure_preview_preparer()
        widget = self.mw.screen_capture_widget
        manager = widget.controller.model.frame_manager
        index = manager.current_frame if selected_frame is None else int(selected_frame)
        placement = manager.timeline_mapping_service().resolve_placement(index)
        ref = placement.source_frame_ref
        source_ref = f"{ref.asset_id}@{ref.asset_revision_id}"
        ordinal = ref.source_frame_ordinal
        metadata = dict(widget.get_current_frame_metadata())
        metadata["preview_timeline_context"] = {
            "timeline_id": manager.timeline_id,
            "timeline_revision": manager.timeline_revision,
            "frame_index": index,
            "source_ref": source_ref,
            "frame_ref": f"{source_ref}:{'' if ordinal is None else int(ordinal)}",
        }
        metadata["capture_timeline_placement"] = placement.to_dict()
        metadata["preview_is_selection"] = selected_frame is not None
        image = source.toImage() if isinstance(source, QPixmap) else source
        self._preview_preparer.submit(image, metadata)

    def _preview_failed(self, error):
        logging.getLogger(__name__).error("Canvas frame preview failed: %s", error)
        if self._loading_frame is not None:
            self._frame_loading_overlay.set_error(self._loading_frame, str(error))

    def _on_frame_load_state_changed(self, payload):
        if (
            isinstance(payload, Mapping)
            and payload.get("frame_index") == self._loading_frame
            and payload.get("state") == "failed"
        ):
            self._preview_failed(payload.get("error") or QCoreApplication.translate(
                "CaptureBridge", "Не удалось загрузить выбранный кадр"
            ))

    def _on_stored_frame_ready(self, frame_index):
        if frame_index == self._loading_frame:
            self.on_screen_frame_selected(frame_index)

    def _publish_prepared_preview(self, prepared):
        timeline_context = prepared.metadata["preview_timeline_context"]
        is_selection = prepared.metadata.get("preview_is_selection", False)
        if is_selection:
            manager = self.mw.screen_capture_widget.controller.model.frame_manager
            if (
                manager.timeline_id != timeline_context["timeline_id"]
                or manager.timeline_revision != timeline_context["timeline_revision"]
                or manager.current_frame != timeline_context["frame_index"]
            ):
                # A newer timeline can be loading the same numeric frame index.
                # Only its own completion/invalidation may remove that cover.
                return
        try:
            self._publish_preview_source(prepared, timeline_context)
            if is_selection:
                self._apply_action_cv_overlay_for_frame(timeline_context["frame_index"])
        except Exception as exc:
            logging.getLogger(__name__).exception("Canvas frame publication failed")
            self._preview_failed(str(exc))
        else:
            if is_selection:
                self._set_loading_frame(None)

    def _publish_preview_source(self, prepared, timeline_context):
        canvas = self.mw.canvas_controller
        data_manager = canvas.data_manager
        context = data_manager.build_capture_context(
            base_image=prepared.image,
            prepared_image_digest=prepared.digest,
            capture_metadata=prepared.metadata,
        )
        # The preview binding is transient Canvas state, not saved capture settings.
        source_context = {**context, "preview_timeline_context": timeline_context}
        source = CanvasImageSource.from_qimage(
            prepared.image, context=CanvasImageContext.from_capture_context(source_context),
            source_ref=timeline_context["source_ref"],
            frame_ref=timeline_context["frame_ref"],
        )
        self._publishing_preview = True
        try:
            # Publish pixels and context together, never the previous image with
            # the new image's identity (which also used to redraw Canvas twice).
            data_manager.set_current_capture_context(context, sync_canvas=False)
            canvas.set_image_source(source)
        finally:
            self._publishing_preview = False

    def _ensure_capture_ui(self, *, show: bool = False):
        ensure = getattr(self.mw, "ensure_capture_ui", None)
        if callable(ensure):
            return ensure(show=show)
        return getattr(self.mw, "capture_dock", None)

    def on_screen_frame_captured(self, pixmap: QPixmap):
        if self.mw.canvas_controller:
            if self._is_recording():
                self._prepare_timeline_preview(pixmap)
            else:
                self._publish_canvas_frame(pixmap)

    def _publish_canvas_frame(
        self,
        pixmap: QPixmap,
        *,
        timeline_placement: dict | None = None,
    ) -> None:
        self._invalidate_preview()
        canvas = self.mw.canvas_controller
        data_manager = canvas.data_manager
        capture_metadata = (
            {"capture_timeline_placement": dict(timeline_placement)}
            if isinstance(timeline_placement, dict)
            else None
        )
        widget = getattr(self.mw, "screen_capture_widget", None)
        controller = getattr(getattr(widget, "controller", None), "source_controller", None)
        provenance_getter = getattr(controller, "calibration_provenance_for_preview", None)
        if callable(provenance_getter):
            provenance = provenance_getter(pixmap)
            if provenance:
                capture_metadata = {**dict(capture_metadata or {}), **provenance}
        data_manager.set_current_capture_context(
            data_manager.build_capture_context(
                base_image=pixmap.toImage(),
                capture_metadata=capture_metadata,
            )
        )
        canvas.set_base_image(pixmap)

    def _timeline_placement_for_frame(self, frame_number: int) -> dict | None:
        widget = getattr(self.mw, "screen_capture_widget", None)
        manager = getattr(getattr(widget, "controller", None), "model", None)
        frame_manager = getattr(manager, "frame_manager", None)
        mapping_getter = getattr(frame_manager, "timeline_mapping_service", None)
        if not callable(mapping_getter):
            return None
        try:
            placement = mapping_getter().resolve_placement(int(frame_number))
            payload = placement.to_dict()
        except (AttributeError, LookupError, TypeError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def on_screen_frame_selected(self, frame_number: int):
        # Live acquisition sends these same pixels through frame_captured.
        # Fetching them here decodes storage and publishes the source twice.
        if self._is_recording():
            return
        self._invalidate_preview()
        widget = self.mw.screen_capture_widget
        canvas_controller = getattr(self.mw, "canvas_controller", None)
        if widget and canvas_controller:
            self._ensure_preview_preparer()
            self._set_loading_frame(int(frame_number))
            manager = widget.controller.model.frame_manager
            if not manager.has_external_source():
                stored = manager.get_frame_storage_state(frame_number)
                if stored["state"] == "pending":
                    return
                if stored["state"] == "failed":
                    self._preview_failed(stored["error"])
                    return
                source = manager.get_captured_preview_source(frame_number)
                if source is not None:
                    self._prepare_timeline_preview(source, selected_frame=frame_number)
                return
            pixmap = widget.get_frame(frame_number)
            if pixmap and not pixmap.isNull():
                self._prepare_timeline_preview(pixmap, selected_frame=frame_number)
            else:
                manager = widget.controller.model.frame_manager
                state_getter = getattr(widget.controller.model, "get_external_frame_state", None)
                state = state_getter(frame_number) if callable(state_getter) else {}
                if not manager.has_video_external_source() or state.get("state") == "failed":
                    self._preview_failed(state.get("error") or QCoreApplication.translate(
                        "CaptureBridge", "Не удалось загрузить выбранный кадр"
                    ))

    def on_frame_bound_current_frame_changed(self, frame_number: int) -> None:
        controller = getattr(
            self.mw, "frame_bound_series_capture_controller", None
        )
        if controller is not None:
            controller.on_current_frame_changed(int(frame_number))

    def on_frame_bound_area_selected(self, element_id) -> None:
        controller = getattr(
            self.mw, "frame_bound_series_capture_controller", None
        )
        if controller is None:
            return
        area_id = str(element_id or "")
        elements = getattr(
            getattr(self.mw, "canvas_controller", None),
            "elements_cache",
            {},
        )
        element = elements.get(area_id) if isinstance(elements, dict) else None
        from screen_selector.selector.domain.image_capture_frame import (
            is_image_capture_frame,
        )

        controller.set_active_area(
            area_id if is_image_capture_frame(element) else None
        )

    def open_frame_in_cv(self, frame_number: int) -> bool:
        panel = getattr(self.mw, "cv_panel_widget", None)
        if panel is None:
            raise RuntimeError("CV panel is unavailable.")
        widget = getattr(self.mw, "screen_capture_widget", None)
        if widget is None:
            raise RuntimeError("Screen capture widget is unavailable.")
        getter = getattr(widget, "get_frame", None)
        if not callable(getter):
            raise RuntimeError("Screen capture widget does not provide get_frame().")
        pixmap = getter(int(frame_number))
        if pixmap is None or not isinstance(pixmap, QPixmap) or pixmap.isNull():
            raise RuntimeError(f"Capture frame {int(frame_number)} is unavailable.")
        canvas_controller = getattr(self.mw, "canvas_controller", None)
        if canvas_controller is None:
            raise RuntimeError("Canvas controller is unavailable.")
        setter = getattr(canvas_controller, "set_base_image", None)
        if not callable(setter):
            raise RuntimeError("Canvas controller does not provide set_base_image().")
        self._publish_canvas_frame(
            pixmap,
            timeline_placement=self._timeline_placement_for_frame(frame_number),
        )
        self._apply_action_cv_overlay_for_frame(int(frame_number))
        self.show_cv_panel()
        return True

    def on_timeline_track_item_clicked(self, track_id: str, payload: object) -> None:
        item = dict(payload or {}) if isinstance(payload, dict) else {}
        if str(item.get("kind") or "") == "frame_bound_series_capture":
            frame_index = int(item.get("frame_index") or 0)
            widget = getattr(self.mw, "screen_capture_widget", None)
            if widget is not None:
                widget.go_to_frame(frame_index)
            area_id = str(item.get("area_id") or "").strip()
            if area_id:
                self.mw.canvas_controller.select_element_on_canvas(area_id)
            return
        del track_id
        if str(item.get("kind") or "") != "action_cv":
            return
        action_id = str(item.get("action_id") or "").strip()
        if not action_id:
            return
        self._apply_action_cv_overlay_payload(item)

        panel = getattr(self.mw, "action_cv_review_widget", None)
        if panel is None:
            return

        session_dir = self._action_cv_recording_dir()
        if session_dir:
            panel.set_recording_dir(session_dir)
        panel.set_action_payload(item)
        self._show_action_cv_review_window(panel)

    def _show_action_cv_review_window(self, panel) -> None:
        if getattr(self.mw, "action_cv_review_dock", None) is None:
            self._ensure_capture_ui(show=False)
        review_dock = getattr(self.mw, "action_cv_review_dock", None)
        if review_dock is not None:
            try:
                review_dock.setVisible(True)
                review_dock.raise_()
                activator = getattr(review_dock, "activateWindow", None)
                if callable(activator):
                    activator()
            except Exception:
                pass
            return

        # Compatibility path for tests or older shells that still host the review
        # panel as a tab in the capture dock.
        tabs = getattr(self.mw, "capture_tabs", None)
        if tabs is not None:
            index = tabs.indexOf(panel)
            if index >= 0:
                tabs.setCurrentIndex(index)

        dock = getattr(self.mw, "capture_dock", None)
        if dock is not None:
            dock.setVisible(True)
            dock.raise_()

    def show_cv_panel(self) -> None:
        self._ensure_capture_ui(show=False)
        tabs = getattr(self.mw, "capture_tabs", None)
        roi_page = getattr(self.mw, "cv_panel_scroll", None)
        if tabs is None or roi_page is None:
            raise RuntimeError("CV workspace tab is unavailable.")
        index = int(tabs.indexOf(roi_page))
        if index < 0:
            raise RuntimeError("CV workspace tab is not registered.")
        tabs.setCurrentIndex(index)
        dock = getattr(self.mw, "capture_dock", None)
        if dock is not None:
            dock.setVisible(True)
            raiser = getattr(dock, "raise_", None)
            if callable(raiser):
                raiser()
            activator = getattr(dock, "activateWindow", None)
            if callable(activator):
                activator()

    def on_action_cv_review_status_changed(self, payload: object) -> None:
        widget = getattr(self.mw, "screen_capture_widget", None)
        setter = getattr(widget, "set_action_cv_status_projection", None)
        if not callable(setter):
            return
        setter(payload)

    def on_action_cv_project_import_requested(self, payload: object) -> None:
        item = dict(payload or {}) if isinstance(payload, dict) else {}
        recording_dir = str(item.get("recording_dir") or self._action_cv_recording_dir())
        if not recording_dir:
            return
        canvas_controller = getattr(self.mw, "canvas_controller", None)
        if canvas_controller is None:
            return
        panel = getattr(self.mw, "action_cv_review_widget", None)
        setter = getattr(panel, "set_project_import_result", None)
        patch_path_raw = str(item.get("patch_path") or "").strip()
        patch_path = Path(patch_path_raw) if patch_path_raw else None
        try:
            result = ActionCvProjectGraphImporter.for_recording(
                recording_dir
            ).import_into_canvas_controller(
                canvas_controller,
                patch_path=patch_path,
            )
        except ActionCvExportValidationError as exc:
            if callable(setter):
                setter(
                    {
                        "success": False,
                        "error": str(exc),
                        "error_code": "stale_or_invalid_action_cv_export",
                    }
                )
            return
        except Exception as exc:
            if callable(setter):
                setter(
                    {
                        "success": False,
                        "error": str(exc),
                        "error_code": "action_cv_import_failed",
                    }
                )
            return
        if callable(setter):
            setter({"success": True, **result.to_dict()})

    def on_action_cv_retry_requested(self, payload: object) -> None:
        item = dict(payload or {}) if isinstance(payload, dict) else {}
        recording_dir = str(item.get("recording_dir") or self._action_cv_recording_dir())
        action_id = str(item.get("action_id") or "").strip()
        action_ids = _string_list(item.get("action_ids"))
        if not action_ids and action_id:
            action_ids = [action_id]
        widget = getattr(self.mw, "screen_capture_widget", None)
        retry = getattr(widget, "retry_action_cv_consumer", None)
        started = bool(
            retry(recording_dir, action_ids=action_ids)
            if callable(retry)
            else False
        )
        self._set_action_cv_consumer_command_result(
            {
                "command": "retry",
                "started": started,
                "action_id": action_ids[0] if len(action_ids) == 1 else "",
                "action_ids": action_ids,
                "scope": str(item.get("scope") or ""),
            }
        )

    def on_action_cv_cancel_requested(self, payload: object) -> None:
        del payload
        widget = getattr(self.mw, "screen_capture_widget", None)
        cancel = getattr(widget, "cancel_action_cv_consumer", None)
        cancelled = bool(cancel() if callable(cancel) else False)
        self._set_action_cv_consumer_command_result(
            {
                "command": "cancel",
                "cancelled": cancelled,
            }
        )

    def on_action_cv_review_settings_requested(self, payload: object) -> bool:
        item = dict(payload or {}) if isinstance(payload, dict) else {}
        target = str(item.get("target") or ACTION_CV_LLM_SETTINGS_TARGET)
        if target != ACTION_CV_LLM_SETTINGS_TARGET:
            return False

        widget = getattr(self.mw, "screen_capture_widget", None)
        opener = getattr(widget, "show_advanced_settings", None)
        if callable(opener):
            opener(initial_page=ACTION_CV_LLM_SETTINGS_PAGE)
            return True

        controller = getattr(widget, "controller", None)
        controller_opener = getattr(controller, "show_advanced_settings", None)
        if callable(controller_opener):
            controller_opener(initial_page=ACTION_CV_LLM_SETTINGS_PAGE)
            return True

        view = getattr(controller, "view", None)
        model = getattr(controller, "model", None)
        capture_settings = getattr(model, "capture_settings", None)
        view_opener = getattr(view, "show_advanced_settings", None)
        if callable(view_opener) and capture_settings is not None:
            view_opener(capture_settings, initial_page=ACTION_CV_LLM_SETTINGS_PAGE)
            return True

        return False

    def _set_action_cv_consumer_command_result(self, payload: dict) -> None:
        panel = getattr(self.mw, "action_cv_review_widget", None)
        setter = getattr(panel, "set_consumer_command_result", None)
        if callable(setter):
            setter(payload)

    def _apply_action_cv_overlay_for_frame(self, frame_number: int) -> None:
        widget = getattr(self.mw, "screen_capture_widget", None)
        getter = getattr(widget, "get_action_cv_overlay_for_frame", None)
        overlay = {}
        if callable(getter):
            try:
                overlay = dict(getter(int(frame_number)) or {})
            except Exception:
                overlay = {}
        self._apply_action_cv_overlay_payload(overlay)

    def _apply_action_cv_overlay_payload(self, payload: dict) -> None:
        controller = getattr(self.mw, "canvas_controller", None)
        hub = getattr(controller, "projection_hub", None)
        publisher = getattr(hub, "publish_named_overlay", None)
        bbox = payload.get("primary_candidate_bbox") if isinstance(payload, dict) else None
        if isinstance(payload, dict) and (
            not payload.get(
                "candidate_on_target_frame", payload.get("candidate_on_current_phase", True)
            )
            or not self._action_cv_overlay_matches_published_frame(payload)
        ):
            bbox = None
        normalized = payload if isinstance(bbox, dict) and bbox else {}
        if callable(publisher):
            publisher(
                "action_cv",
                normalized,
                scope="canonical",
                source_revision=int(getattr(controller, "source_revision", 0)),
                context_revision=int(getattr(controller, "context_revision", 0)),
            )
            return
        view = getattr(self.mw, "canvas_view", None)
        if view is None:
            return
        setter = getattr(view, "set_action_cv_candidate_overlay", None)
        clearer = getattr(view, "clear_action_cv_candidate_overlay", None)
        if isinstance(bbox, dict) and bbox and callable(setter):
            setter(payload)
        elif callable(clearer):
            clearer()

    def _action_cv_overlay_matches_published_frame(self, payload: dict) -> bool:
        try:
            frame_index = int(payload["frame_index"])
        except (KeyError, TypeError, ValueError):
            return False
        expected = self._timeline_placement_for_frame(frame_index)
        canvas = getattr(self.mw, "canvas_controller", None)
        source = getattr(canvas, "image_source", None)
        context = getattr(source, "context", None)
        metadata = getattr(context, "metadata", None)
        actual = metadata.get("capture_timeline_placement") if isinstance(metadata, Mapping) else None
        if not expected or not isinstance(actual, Mapping):
            return False
        return all(actual.get(key) == expected[key] for key in (
            "timeline_id", "timeline_revision", "clip_id",
            "timeline_frame_index", "source_frame_ref",
        ))

    def _action_cv_recording_dir(self) -> str:
        widget = getattr(self.mw, "screen_capture_widget", None)
        getter = getattr(widget, "get_action_cv_recording_dir", None)
        if not callable(getter):
            return ""
        try:
            return str(getter() or "")
        except Exception:
            return ""

def _string_list(value: object) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        return [
            text
            for text in (str(item or "").strip() for item in value)
            if text
        ]
    text = str(value or "").strip()
    return [text] if text else []
