"""Connect a source-image edit draft to Canvas, Capture and the tools panel.

The Canvas source is read once when a draft starts and is never replaced by
the draft. The preview is a revision-bound Canvas overlay; the rectangle and
colour picker are a Canvas document tool. Commit asks Capture to append the
result as a new lossless frame, so the original frame and its markup stay as
they were. A change of the Canvas source closes the draft instead of letting
it be applied to other pixels.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
from typing import Callable

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from screen_selector.selector.application.canvas_object_inventory import resolve_object
from screen_selector.selector.application.canvas.interaction.document_interaction import (
    CanvasDocumentPointerEvent,
    CanvasPointerPhase,
)
from screen_selector.selector.application.image_edit_markup_transfer import (
    MarkupTransferPlan,
    apply_markup_transfer,
    plan_markup_transfer,
)
from screen_selector.selector.application.image_edit_session import (
    ImageEditOrigin,
    ImageEditSession,
)
from screen_selector.selector.domain.image_edit_markup import MarkupTransferDecision
from screen_selector.selector.application.qimage_array import (
    qimage_rgba_view,
    rgba_array_to_qimage,
)
from screen_selector.selector.domain.image_edit import (
    MAX_OUTPUT_PIXELS,
    ColorToAlpha,
    Crop,
    EditRect,
    ImageEditError,
    ImageEditOperation,
    Pad,
    trim_rect,
    border_color,
    square_padding,
)
from screen_selector.selector.domain.canvas_presentation import CanvasOverlayId
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind

logger = logging.getLogger(__name__)

IMAGE_EDIT_PREVIEW = CanvasOverlayId.IMAGE_EDIT_PREVIEW.value
_LEFT_BUTTON = 1


@dataclass(frozen=True)
class _PendingTransfer:
    """Markup move waiting for Capture to publish the derived frame."""

    plan: MarkupTransferPlan
    decision: MarkupTransferDecision
    frame_ref: str
    project_generation: int


class ImageEditCanvasTool:
    """Canvas document tool: drag a rectangle or pick a colour."""

    RECT = "rect"
    PICK = "pick"

    def __init__(self, controller: "ImageEditController") -> None:
        self._controller = controller
        self.mode = ""
        self._anchor: tuple[float, float] | None = None

    def try_begin_canvas_pointer(self, event: CanvasDocumentPointerEvent) -> bool:
        return (
            bool(self.mode)
            and event.phase in {CanvasPointerPhase.PRESS, CanvasPointerPhase.DOUBLE_CLICK}
            and int(event.button) == _LEFT_BUTTON
            and self._controller.preview_point(event.canvas_x, event.canvas_y) is not None
        )

    def handle_canvas_pointer_event(self, event: CanvasDocumentPointerEvent) -> None:
        point = self._controller.preview_point(event.canvas_x, event.canvas_y, clamp=True)
        if point is None:
            return
        if self.mode == self.PICK:
            if event.phase is CanvasPointerPhase.PRESS:
                self._controller.pick_color_at(point)
            return
        if event.phase is CanvasPointerPhase.PRESS:
            self._anchor = point
            self._controller.set_rect_from_points(point, point, final=False)
        elif event.phase is CanvasPointerPhase.MOVE and self._anchor is not None:
            self._controller.set_rect_from_points(self._anchor, point, final=False)
        elif event.phase is CanvasPointerPhase.RELEASE and self._anchor is not None:
            anchor, self._anchor = self._anchor, None
            self._controller.set_rect_from_points(anchor, point, final=True)

    def cancel_canvas_interaction(self, reason: str) -> bool:
        self._anchor = None
        if reason == "document_tool_changed" and self.mode:
            # Another Canvas tool took the pointer; our button must follow.
            self.mode = ""
            self._controller.tool_mode_changed()
        return True


class ImageEditController(QObject):
    """Owner of the transient draft; Canvas and Capture keep their state."""

    state_changed = Signal()

    def __init__(
        self,
        *,
        canvas_controller,
        capture_widget=None,
        notify: Callable[[str], None] | None = None,
        decision_requester: Callable | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._canvas = canvas_controller
        self._capture = capture_widget
        self._notify_callback = notify
        # (plan, done(outcome, decision)) -> None; opens the markup dialog.
        self._decision_requester = decision_requester
        self._decision_pending = False
        self._pending_transfer: _PendingTransfer | None = None
        self.last_transfer = None
        self.last_commit: dict | None = None
        self._session: ImageEditSession | None = None
        self._tool = ImageEditCanvasTool(self)
        self._picked_color: tuple[int, int, int] | None = None
        signal = getattr(canvas_controller, "source_image_changed", None)
        if signal is not None:
            signal.connect(self._on_source_changed)

    # -- read model for the panel ------------------------------------------------

    @property
    def active(self) -> bool:
        return self._session is not None

    @property
    def session(self) -> ImageEditSession | None:
        return self._session

    @property
    def tool_mode(self) -> str:
        return self._tool.mode

    @property
    def picked_color(self) -> tuple[int, int, int] | None:
        return self._picked_color

    def has_source(self) -> bool:
        return isinstance(getattr(self._canvas, "image_source", None), CanvasImageSource)

    def can_commit_to_timeline(self) -> bool:
        checker = getattr(self._capture, "accepts_derived_frame", None)
        return bool(callable(checker) and checker())

    def summary(self) -> dict:
        session = self._session
        if session is None:
            return {"active": False}
        width, height = session.size()
        return {
            "active": True,
            "steps": len(session.recipe),
            "pending": session.pending is not None,
            "size": (width, height),
            "rect": session.rect,
            "can_undo": session.can_undo,
            "can_redo": session.can_redo,
            "modified": session.modified or session.pending is not None,
            "decision_pending": self._decision_pending,
        }

    # -- lifecycle -----------------------------------------------------------------

    def ensure_session(self) -> bool:
        if self._session is not None:
            return True
        source = getattr(self._canvas, "image_source", None)
        if not isinstance(source, CanvasImageSource) or source.image.isNull():
            self._notify(self.tr("Нет изображения на Canvas: сделайте снимок или откройте кадр."))
            return False
        image = source.image
        if image.format() != QImage.Format.Format_RGBA8888:
            image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        pixels = np.array(qimage_rgba_view(image), copy=True)
        self._session = ImageEditSession(pixels, self._origin_for(source))
        self._publish_preview()
        self.state_changed.emit()
        return True

    def cancel(self) -> None:
        if self._session is None:
            return
        self._end_session()
        self._notify(self.tr("Правка изображения отменена; исходное изображение не изменялось."))

    def _origin_for(self, source: CanvasImageSource) -> ImageEditOrigin:
        context = source.context
        token_getter = getattr(self._canvas, "geometry_source_revision_token", None)
        return ImageEditOrigin(
            source_token=str(token_getter() if callable(token_getter) else ""),
            source_revision=int(getattr(self._canvas, "source_revision", 0)),
            project_generation=int(getattr(self._canvas, "_project_generation", 0)),
            source_ref=str(source.source_ref or ""),
            frame_ref=str(source.frame_ref or ""),
            source_image_sha256=str(context.source_image_sha256 or ""),
            width=int(source.width),
            height=int(source.height),
            capture_context=context.to_capture_context(),
        )

    def _end_session(self) -> None:
        self._session = None
        self._set_tool_mode("")
        self._clear_preview()
        self.state_changed.emit()

    def _on_source_changed(self, source: object) -> None:
        session = self._session
        if session is None:
            self._apply_pending_transfer()
            return
        same_pixels = (
            isinstance(source, CanvasImageSource)
            and int(getattr(self._canvas, "source_revision", -1)) == session.origin.source_revision
            and int(getattr(self._canvas, "_project_generation", -1))
            == session.origin.project_generation
        )
        if same_pixels:
            # Save/publication may re-identify the same pixels: keep the draft,
            # record the current identity and re-bind the preview overlay.
            session.rebind_origin(self._origin_for(source))
            self._publish_preview()
            return
        self._end_session()
        self._notify(self.tr(
            "Изображение на Canvas сменилось — черновик правки закрыт без изменений."
        ))

    # -- steps -----------------------------------------------------------------------

    def apply(self, operation: ImageEditOperation) -> bool:
        try:
            self.apply_checked(operation)
        except ImageEditError as exc:
            if str(exc) != "image_edit.no_source":
                self._report_failure(exc)
            return False
        return True

    def apply_checked(self, operation: ImageEditOperation) -> None:
        """Owner entry for agents: the draft is unchanged when this raises."""
        if not self.ensure_session():
            raise ImageEditError("image_edit.no_source")
        self._session.apply(operation)
        self._after_change()

    def set_rect(self, rect: EditRect | None) -> EditRect | None:
        """Select a rectangle in working-image coordinates (clamped)."""
        if rect is not None and not self.ensure_session():
            raise ImageEditError("image_edit.no_source")
        if self._session is None:
            return None
        selected = self._session.set_rect(rect)
        if rect is not None and selected is None:
            raise ImageEditError("The rectangle lies outside the image")
        self._after_change()
        return selected

    def rect_for_element(self, element_id: str) -> EditRect:
        """Bounds of a Canvas element in the draft's working coordinates."""
        element = self._canvas.elements_cache[resolve_object(self._canvas, "element", element_id)]
        if element.width < 1 or element.height < 1:
            raise ImageEditError("image_edit.element_unavailable")
        if not self.ensure_session():
            raise ImageEditError("image_edit.no_source")
        translation = self._session.recipe.translation()
        if translation is None:
            raise ImageEditError("image_edit.rect_mapping_unavailable")
        width, height = self._session.size()
        rect = EditRect(int(element.x1) - translation[0], int(element.y1) - translation[1],
                        int(element.width), int(element.height)).clamped(width, height)
        if rect is None:
            raise ImageEditError("The rectangle lies outside the image")
        return rect

    def draft_revision(self) -> str:
        """Changes with the shown source and with every draft step or area."""
        session = self._session
        source = getattr(self._canvas, "image_source", None)
        state = {
            "project_generation": int(getattr(self._canvas, "_project_generation", 0)),
            "source_revision": int(getattr(self._canvas, "source_revision", 0)),
            "frame_ref": str(getattr(source, "frame_ref", "") or ""),
            "decision_pending": self._decision_pending,
        }
        if session is not None:
            state.update(
                session=session.session_id,
                recipe=session.recipe.to_list(),
                pending=None if session.pending is None else session.pending.to_dict(),
                rect=None if session.rect is None else session.rect.to_dict(),
            )
        return hashlib.sha256(json.dumps(state, sort_keys=True).encode("utf-8")).hexdigest()

    def markup_plan(self) -> MarkupTransferPlan | None:
        """Markup that a commit would carry over; ``None`` without a draft."""
        session = self._session
        if session is None:
            return None
        return plan_markup_transfer(
            self._canvas,
            source_token=session.origin.source_token,
            recipe=session.recipe,
            original_size=(session.origin.width, session.origin.height),
            from_frame_ref=session.origin.frame_ref,
            from_source_sha256=session.origin.source_image_sha256,
        )

    def set_pending(self, operation: ImageEditOperation | None) -> bool:
        if operation is not None and not self.ensure_session():
            return False
        if self._session is None:
            return False
        try:
            self._session.set_pending(operation)
        except ImageEditError as exc:
            self._session.set_pending(None)
            self._report_failure(exc)
            self._after_change()
            return False
        self._after_change()
        return True

    def confirm_pending(self) -> bool:
        if self._session is None or not self._session.confirm_pending():
            return False
        self._after_change()
        return True

    def discard_pending(self) -> None:
        if self._session is not None and self._session.pending is not None:
            self._session.set_pending(None)
            self._after_change()

    def undo(self) -> bool:
        if self._session is None or not self._session.undo():
            return False
        self._after_change()
        return True

    def redo(self) -> bool:
        if self._session is None or not self._session.redo():
            return False
        self._after_change()
        return True

    def reset(self) -> bool:
        if self._session is None or not self._session.reset():
            return False
        self._after_change()
        return True

    def _after_change(self) -> None:
        self._publish_preview()
        self.state_changed.emit()

    # -- rectangle and colour --------------------------------------------------------

    def require_rect(self) -> EditRect | None:
        rect = None if self._session is None else self._session.rect
        if rect is None:
            self._notify(self.tr(
                "Сначала выделите область: кнопка «Выделить область» или «Рамка объекта»."
            ))
        return rect

    def crop_to_rect(self) -> bool:
        rect = self.require_rect()
        return rect is not None and self.apply(Crop(rect))

    def trim(self, tolerance: int = 8) -> bool:
        if not self.ensure_session():
            return False
        rect = trim_rect(self._session.working, tolerance)
        if rect is None:
            self._notify(self.tr("Однородных полей по краям не найдено."))
            return False
        return self.apply(Crop(rect))

    def pad_to_square(self) -> bool:
        if not self.ensure_session():
            return False
        width, height = self._session.size()
        if width == height:
            self._notify(self.tr("Изображение уже квадратное."))
            return False
        return self.apply(Pad(*square_padding(width, height)))

    def use_selected_object_rect(self) -> bool:
        if not self.ensure_session():
            return False
        bounds = self._selected_object_bounds()
        if bounds is None:
            self._notify(self.tr("Выберите на Canvas прямоугольную область объекта."))
            return False
        translation = self._session.recipe.translation()
        if translation is None:
            self._notify(self.tr(
                "После поворота, отражения или масштаба рамку объекта перенести "
                "нельзя — выделите область заново."
            ))
            return False
        x, y, w, h = bounds
        width, height = self._session.size()
        rect = EditRect(x - translation[0], y - translation[1], w, h).clamped(width, height)
        if rect is None:
            self._notify(self.tr("Объект находится за пределами изображения."))
            return False
        self._session.set_rect(rect)
        self._after_change()
        return True

    def _selected_object_bounds(self) -> tuple[int, int, int, int] | None:
        subject = getattr(self._canvas, "selection_subject", None)
        if subject is None:
            state = getattr(self._canvas, "_selection_state", None)
            subject = getattr(state, "active", None)
        if getattr(subject, "kind", None) != SelectionSubjectKind.ELEMENT:
            return None
        element = getattr(self._canvas, "elements_cache", {}).get(str(subject.id))
        if element is None or element.width < 1 or element.height < 1:
            return None
        return int(element.x1), int(element.y1), int(element.width), int(element.height)

    def set_rect_from_points(self, first, second, *, final: bool) -> None:
        session = self._session
        if session is None:
            return
        width, height = session.size()
        rect = EditRect.from_corners(first[0], first[1], second[0], second[1]).clamped(width, height)
        if final and rect is not None and rect.w * rect.h <= 1:
            rect = None
        session.set_rect(rect)
        self._publish_preview()
        if final:
            self.state_changed.emit()

    def clear_rect(self) -> None:
        if self._session is not None and self._session.rect is not None:
            self._session.set_rect(None)
            self._after_change()

    def guess_background_color(self) -> tuple[int, int, int] | None:
        if not self.ensure_session():
            return None
        self._picked_color = border_color(self._session.working)
        self.state_changed.emit()
        return self._picked_color

    def pick_color_at(self, point: tuple[float, float]) -> None:
        session = self._session
        if session is None:
            return
        width, height = session.size()
        x = min(max(int(point[0]), 0), width - 1)
        y = min(max(int(point[1]), 0), height - 1)
        r, g, b, _a = (int(value) for value in session.working[y, x])
        self._picked_color = (r, g, b)
        self._set_tool_mode("")
        self.state_changed.emit()

    def color_to_alpha_operation(self, tolerance: int) -> ColorToAlpha | None:
        color = self._picked_color or self.guess_background_color()
        return None if color is None else ColorToAlpha(color, tolerance)

    # -- Canvas tool and preview ---------------------------------------------------------

    def set_tool_mode(self, mode: str) -> bool:
        mode = str(mode or "")
        if mode and not self.ensure_session():
            return False
        self._set_tool_mode(mode)
        self.state_changed.emit()
        return True

    def _set_tool_mode(self, mode: str) -> None:
        setter = getattr(self._canvas, "set_document_tool_handler", None)
        current = getattr(self._canvas, "document_tool_handler", None)
        self._tool.mode = mode
        if not callable(setter):
            return
        try:
            if mode and current is not self._tool:
                setter(self._tool)
            elif not mode and current is self._tool:
                setter(None)
        except RuntimeError:
            logger.exception("Image edit tool could not take the Canvas pointer")
            self._tool.mode = ""

    def tool_mode_changed(self) -> None:
        self.state_changed.emit()

    def _display_geometry(self) -> tuple[float, float, float, float, float] | None:
        """(x, y, w, h, scale) of the previewed image in Canvas coordinates."""
        session = self._session
        if session is None:
            return None
        preview = session.preview()
        height, width = preview.shape[:2]
        frame_w, frame_h = session.origin.width, session.origin.height
        translation = session.preview_translation()
        if translation is not None:
            x, y = translation
            if x >= 0 and y >= 0 and x + width <= frame_w and y + height <= frame_h:
                return float(x), float(y), float(width), float(height), 1.0
        scale = min(1.0, frame_w / width, frame_h / height)
        shown_w, shown_h = width * scale, height * scale
        return (frame_w - shown_w) / 2.0, (frame_h - shown_h) / 2.0, shown_w, shown_h, scale

    def preview_point(
        self, canvas_x: float, canvas_y: float, *, clamp: bool = False
    ) -> tuple[float, float] | None:
        """Map a Canvas point to the draft's working-image coordinates."""
        session = self._session
        geometry = self._display_geometry()
        if session is None or geometry is None:
            return None
        if session.preview().shape[:2] != session.working.shape[:2]:
            # A pending resize/padding is shown; the rectangle belongs to the
            # confirmed pixels, so the pointer has nothing to address.
            return None
        x, y, width, height, scale = geometry
        local_x = (float(canvas_x) - x) / scale
        local_y = (float(canvas_y) - y) / scale
        work_w, work_h = session.size()
        if clamp:
            return min(max(local_x, 0.0), float(work_w)), min(max(local_y, 0.0), float(work_h))
        if not (0.0 <= local_x <= work_w and 0.0 <= local_y <= work_h):
            return None
        return local_x, local_y

    def _publish_preview(self) -> None:
        session = self._session
        geometry = self._display_geometry()
        if session is None or geometry is None:
            self._clear_preview()
            return
        x, y, width, height, scale = geometry
        rect = session.rect
        rect_payload = None
        if rect is not None and session.preview().shape[:2] == session.working.shape[:2]:
            rect_payload = (x + rect.x * scale, y + rect.y * scale, rect.w * scale, rect.h * scale)
        self._publish_overlay({
            "image": rgba_array_to_qimage(session.preview()),
            "target": (x, y, width, height),
            "frame": (session.origin.width, session.origin.height),
            "rect": rect_payload,
        })

    def _clear_preview(self) -> None:
        self._publish_overlay({})

    def _publish_overlay(self, payload: dict) -> None:
        hub = getattr(self._canvas, "projection_hub", None)
        publisher = getattr(hub, "publish_overlay", None)
        if callable(publisher):
            publisher(IMAGE_EDIT_PREVIEW, payload)
            return
        view = getattr(self._canvas, "view", None)
        setter = getattr(view, "apply_shared_overlay", None)
        if callable(setter):
            setter(IMAGE_EDIT_PREVIEW, payload)

    # -- result ----------------------------------------------------------------------------

    def result_image(self) -> QImage | None:
        if self._session is None:
            return None
        return rgba_array_to_qimage(self._session.preview())

    @property
    def decision_pending(self) -> bool:
        return self._decision_pending

    def commit_to_timeline(self) -> bool:
        """Add the result as a new frame and carry the markup over to it.

        Objects fully inside the result move with recalculated coordinates.
        When some cross the border or fall outside, the decision requester
        asks first; without a requester the safe defaults apply (clip at the
        border, keep the outside ones on the original frame).
        """
        session = self._session
        if session is None or self._decision_pending:
            return False
        if session.pending is not None:
            session.confirm_pending()
        if not self._commit_allowed(session, notify=True):
            return False
        plan = self.markup_plan()
        if not plan.needs_decision() or not callable(self._decision_requester):
            decision = MarkupTransferDecision() if plan.items else None
            return self._finish_commit(session, plan, decision)
        self._decision_pending = True
        self.state_changed.emit()

        def done(outcome: str, decision: MarkupTransferDecision | None) -> None:
            self._decision_pending = False
            if outcome == "cancel" or self._session is not session:
                self.state_changed.emit()
                return
            self._finish_commit(session, plan, decision if outcome == "transfer" else None)

        self._decision_requester(plan, done)
        return True

    def commit_blocker(self) -> str:
        """Why a commit is impossible now; empty when it is possible."""
        session = self._session
        if session is None:
            return "image_edit.no_draft"
        if self._decision_pending:
            return "image_edit.decision_pending"
        if not session.modified and session.pending is None:
            return "image_edit.no_changes"
        if not self.can_commit_to_timeline():
            return "image_edit.timeline_rejects_frames"
        return ""

    def _commit_allowed(self, session, *, notify: bool) -> bool:
        if not session.modified:
            if notify:
                self._notify(self.tr("Изменений нет — добавлять нечего."))
            return False
        if not self.can_commit_to_timeline():
            if notify:
                self._notify(self.tr(
                    "Новый кадр нельзя добавить: таймлайн подключён к файлам или видео, "
                    "идёт запись или импорт. Сохраните результат в файл."
                ))
            return False
        return True

    def commit_with_decision(self, *, transfer: bool,
                             decision: MarkupTransferDecision | None = None) -> dict:
        """Commit without the dialog: the caller already chose for the markup.

        Used by the agent route, which reviews the same plan beforehand. The
        receipt is ``last_commit``; the markup move completes when Capture
        publishes the frame and is then reported in ``last_transfer``.
        """
        blocker = self.commit_blocker()
        if blocker:
            raise ImageEditError(blocker)
        session = self._session
        if session.pending is not None:
            session.confirm_pending()
        plan = self.markup_plan()
        chosen = (decision or MarkupTransferDecision()) if transfer and plan.items else None
        self._finish_commit(session, plan, chosen)
        return dict(self.last_commit or {})

    def _finish_commit(self, session, plan, decision) -> bool:
        image = rgba_array_to_qimage(session.working)
        metadata = session.derived_capture_context()
        steps = len(session.recipe)
        # Capture will publish the new frame; that source change is ours.
        self._end_session()
        reason = ""
        try:
            accepted = bool(self._capture.add_derived_frame(image, metadata=metadata))
        except (BufferError, OSError) as exc:
            # Capture's admission guard (memory queue, disk): an expected,
            # user-facing refusal with its own translated explanation.
            logger.warning("Capture did not admit the edited image: %s", exc)
            accepted, reason = False, str(exc)
        except Exception:
            logger.exception("Capture rejected the edited image")
            accepted = False
        self.last_commit = {
            "accepted": accepted, "reason": reason, "size": [image.width(), image.height()],
            "steps": steps, "from_frame_ref": session.origin.frame_ref, "frame_ref": "",
            "markup": "none", "markup_counts": plan.counts(decision or MarkupTransferDecision()),
            "decision": None if decision is None else {
                "partial": decision.partial.value, "outside": decision.outside.value,
                "min_visible_percent": decision.min_visible_percent},
        }
        if not accepted:
            self._session = session
            self._publish_preview()
            self.state_changed.emit()
            message = self.tr("Не удалось добавить изображение на таймлайн; черновик сохранён.")
            self._notify(f"{message} {reason}".strip())
            return False
        frame_ref = ""
        getter = getattr(self._capture, "current_frame_ref", None)
        if callable(getter):
            frame_ref = str(getter() or "")
        self.last_commit["frame_ref"] = frame_ref
        if decision is not None and plan.items and frame_ref:
            self.last_commit["markup"] = "pending"
            self._pending_transfer = _PendingTransfer(
                plan, decision, frame_ref, int(getattr(self._canvas, "_project_generation", 0)),
            )
            self._notify(self.tr(
                "Изменённое изображение ({width}×{height}, шагов: {steps}) добавлено "
                "новым кадром; разметка переносится."
            ).format(width=image.width(), height=image.height(), steps=steps))
            self._apply_pending_transfer()
            return True
        self._notify(self.tr(
            "Изменённое изображение ({width}×{height}, шагов: {steps}) добавлено "
            "новым кадром. Разметка осталась на исходном кадре."
        ).format(width=image.width(), height=image.height(), steps=steps))
        return True

    def _apply_pending_transfer(self) -> None:
        pending = self._pending_transfer
        if pending is None:
            return
        canvas = self._canvas
        if int(getattr(canvas, "_project_generation", 0)) != pending.project_generation:
            self._pending_transfer = None
            self._notify(self.tr("Проект сменился — перенос разметки на новый кадр отменён."))
            return
        source = getattr(canvas, "image_source", None)
        if (
            not isinstance(source, CanvasImageSource)
            or str(source.frame_ref or "") != pending.frame_ref
            or not source.context.source_image_sha256
        ):
            return  # the derived frame is not published yet
        self._pending_transfer = None
        receipt = self.last_commit if (self.last_commit or {}).get("frame_ref") == pending.frame_ref else None
        try:
            result = apply_markup_transfer(canvas, pending.plan, pending.decision)
        except Exception:
            logger.exception("Markup transfer to the edited frame failed")
            if receipt is not None:
                receipt["markup"] = "failed"
            self._notify(self.tr(
                "Не удалось перенести разметку на новый кадр; она осталась на исходном кадре."
            ))
            return
        self.last_transfer = result
        if receipt is not None:
            receipt["markup"] = "transferred"
            receipt["transfer"] = {key: list(value) for key, value in vars(result).items()}
        self._notify(self.tr(
            "Разметка перенесена на новый кадр: {moved}. Обрезано по краю: {clipped}, "
            "сдвинуто внутрь: {fitted}, удалено: {deleted}, осталось на исходном: {kept}. "
            "Ctrl+Z вернёт разметку на исходный кадр."
        ).format(moved=result.transferred, clipped=len(result.clipped),
                 fitted=len(result.fitted), deleted=len(result.deleted),
                 kept=len(result.kept) + len(result.skipped) + len(pending.plan.excluded)))
        self.state_changed.emit()

    def save_to_file(self, path: str) -> bool:
        image = self.result_image()
        if image is None or not str(path or "").strip():
            return False
        if not image.save(str(path), "PNG"):
            self._notify(self.tr("Не удалось сохранить файл: {path}").format(path=path))
            return False
        self._notify(self.tr("Изображение сохранено: {path}").format(path=path))
        return True

    # -- messages ----------------------------------------------------------------------------

    def _report_failure(self, error: ImageEditError) -> None:
        text = str(error)
        if "outside the image" in text:
            message = self.tr("Выделенная область вне изображения.")
        elif "size limit" in text or "exceed" in text:
            message = self.tr(
                "Результат слишком большой (предел {limit} Мпикс)."
            ).format(limit=MAX_OUTPUT_PIXELS // (1024 * 1024))
        elif "empty" in text:
            message = self.tr("Результат получился бы пустым.")
        else:
            message = self.tr("Операция не применена: {reason}").format(reason=text)
        self._notify(message)

    def _notify(self, text: str) -> None:
        if callable(self._notify_callback):
            try:
                self._notify_callback(text)
            except Exception:
                logger.exception("Image edit status message failed")
