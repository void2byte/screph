"""Show a submitted CV job and its own journal entry. Never retain a worker or its pixels."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import logging

from PySide6.QtCore import QObject, QTimer, Signal, Slot
from shiboken6 import isValid

from ai_agent.adapters.cv_result_regions import published_boxes
from ai_agent.chat.frame_read import AgentPlace, AgentRegion

from .history_frames import frame_placement

logger = logging.getLogger(__name__)


def _method(panel, mode, ui_mode):
    from screen_selector.cv.panel.constants import find_algo_mode_index

    single = ui_mode == "single_method"
    box = panel.single_method_box if single else panel.mode_box
    key = mode if single else ui_mode
    index = find_algo_mode_index(box, key)
    return box.itemText(index) if index >= 0 else key


def _with_findings(place, outputs, request, frame, canvas):
    # A missing detection output is different from a search with zero matches.
    if "detections" not in outputs and "elements" not in outputs:
        return place
    kind = "detection" if outputs.get("detections") or "elements" not in outputs else "element"
    place = replace(place, found=outputs[kind + "s"])
    if not place.found or place.target is None:
        return place
    try:
        boxes = published_boxes(request, frame, canvas, kind)
    except (AttributeError, LookupError, TypeError, ValueError, OverflowError):
        logger.debug("agent.places.unmapped_cv_geometry", exc_info=True)
        return place
    if len(boxes) != place.found:
        return place
    source = canvas.image_source
    regions = tuple(AgentRegion(f"{kind}-{index}", label, "rect", ((x1, y1), (x2, y2)), "found")
                    for index, (label, (x1, y1, x2, y2)) in enumerate(boxes))
    return replace(place, source_size=(source.width, source.height), regions=regions)


class AgentCVRuns(QObject):
    finished = Signal(object)
    editor_changed = Signal()

    def __init__(self, places, window):
        super().__init__(places)
        self._places = places
        self._window = window
        self._jobs = None
        self._connections = []
        self._refresh = QTimer(self)
        self._refresh.setSingleShot(True)
        self._refresh.setInterval(150)
        self._refresh.timeout.connect(self.editor_changed)

    def clear(self) -> None:
        self._refresh.stop()
        for connection in self._connections:
            QObject.disconnect(connection)
        self._connections.clear()
        self._jobs = None

    @Slot()
    def _schedule(self):
        self._refresh.start()

    def start(self, panel, run_id: str, turn) -> None:
        from ai_agent.adapters.cv_run_comparison import submitted_inputs

        if not run_id or panel is not getattr(self._window, "cv_panel_widget", None):
            return
        jobs = panel.context_ports.jobs
        request = jobs.active_request
        if request is None or request.run_id != run_id or request.initiator != "agent":
            return
        if self._jobs is not jobs:
            self.clear()
            self._connections.append(jobs.completed.connect(self._completed))
            for signal in (panel.automatic_compute.revision_changed, panel.roi_source_router.input_changed,
                           panel.mode_box.currentIndexChanged, panel.single_method_box.currentIndexChanged,
                           panel.pipeline_editor.changed, panel.method_params_editor.params_changed,
                           panel.apply_to_full_image_chk.toggled):
                self._connections.append(signal.connect(self._schedule))
            self._jobs = jobs
        token = request.roi_input_token()
        frame = token.get("capture_timeline_placement")
        target = frame_placement(frame) if frame else None
        focus_rect = None
        if token.get("presentation_kind") == "source" and token.get("mapping_ref") == "identity":
            focus_rect = tuple(request.roi_rect)
        try:
            inputs = submitted_inputs(panel, request)
        except (AttributeError, LookupError, TypeError, ValueError, RuntimeError):
            logger.exception("agent.places.cv_comparison_unavailable")
            inputs = None
        turn.publish(AgentPlace(kind="cv.run_current", target=target, focus_rect=focus_rect,
                                method=_method(panel, request.mode, request.ui_mode),
                                operation_id=run_id, run_id=run_id, cv_inputs=inputs,
                                reason="" if target else self.tr("Кадра этого запуска на таймлайне нет.")))

    def editor(self):
        from ai_agent.adapters.cv_run_comparison import editor_settings

        panel = getattr(self._window, "cv_panel_widget", None)
        if (self._jobs is None or not isValid(self._jobs) or panel is None or not isValid(panel)
                or self._jobs is not panel.context_ports.jobs):
            return None
        try:
            return editor_settings(panel)
        except (AttributeError, LookupError, RuntimeError, TypeError, ValueError):
            logger.debug("agent.places.cv_editor_unavailable", exc_info=True)
            return None

    def comparison(self, place: AgentPlace) -> tuple[dict | None, str]:
        row, reason = self.details(place)
        if row is None:
            return None, reason
        editor = self.editor()
        if editor is None or place.cv_inputs is None:
            return None, self.tr("Сейчас настройки редактора CV недоступны для сравнения.")
        if place.cv_inputs.subject != editor.inputs.subject:
            return None, self.tr("В редакторе CV выбран другой элемент.")
        same_recipe, same_source = editor.matches(place.cv_inputs)
        method = _method(self._window.cv_panel_widget, editor.mode, editor.ui_mode)
        return {"recipe": editor.recipe, "mode": editor.mode, "ui_mode": editor.ui_mode,
                "method": method, "same_recipe": same_recipe, "same_source": same_source}, ""

    def details(self, place: AgentPlace) -> tuple[dict | None, str]:
        panel = getattr(self._window, "cv_panel_widget", None)
        # A pinned frame outlives the caption. The journal checks the project and run id.
        if (place.kind == "cv.run_current" and place.run_id and self._places.can_display(place.agent_key)
                and self._jobs is not None
                and panel is not None and isValid(panel) and isValid(self._jobs)
                and self._jobs is panel.context_ports.jobs):
            try:
                row = self._jobs.runs.read(self._window, place.run_id)
            except ValueError:
                row = None
            if row is None:
                return None, self.tr("Параметры этого запуска больше не хранятся.")
            if row["initiator"] == "agent" and row["owner_id"] == panel.execution_context.owner_id:
                return row, ""
        return None, self.tr("Запуск больше недоступен в журнале этой панели CV.")

    @Slot(object, object, object)
    def _completed(self, request, result, publication):
        run_id = request.run_id
        place = next((p for p in self._places.places() if p.run_id == run_id and p.phase == "running"), None)
        if place is None:
            return
        row, reason = self.details(place)
        outcome = row["outcome"] if row else "unknown"
        now = datetime.now(timezone.utc)
        if outcome in {"success", "empty"} and row["published"]:
            done = replace(place, phase="done", finished_at=now)
            done = _with_findings(done, row["outputs"], request, result.value.frame,
                                  self._window.canvas_controller)
            if "mask_pixels" in row["outputs"]:
                try:
                    done = self._places._pixels.mask(done, request, result.value.frame, self._window.canvas_controller)
                except (TypeError, ValueError, LookupError, AttributeError, RuntimeError, MemoryError):
                    logger.exception("agent.places.mask_unavailable")
            self._schedule()
        elif outcome in {"stale", "superseded"}:
            done = replace(place, phase="done", stale=True, finished_at=now)
        else:
            phase = {"cancelled": "cancelled", "unknown": "unknown"}.get(outcome, "failed")
            done = replace(place, phase=phase, finished_at=now, reason=reason or self.tr(
                "Панель CV не опубликовала результат этого запуска."))
        self.finished.emit(done)

    def open(self, place: AgentPlace) -> tuple[bool, str]:
        """Only navigate to a matching current publication. Never restore settings or start a job."""
        from screen_selector.cv.panel.current_publication import validated_current_publication

        row, reason = self.details(place)
        if row is None:
            return False, reason
        panel = self._window.cv_panel_widget
        try:
            worker, *_ = validated_current_publication(panel)
            if worker.request.run_id != place.run_id:
                raise ValueError("different_run")
        except (RuntimeError, ValueError, LookupError):
            return False, self.tr("В панели CV сейчас нет результата этого запуска.")
        try:
            self._window.capture_bridge.show_cv_panel()
        except RuntimeError:
            return False, self.tr("Панель CV недоступна.")
        return True, ""
