"""Agent route to the Selector source-image edit draft.

The draft owner is ``ImageEditController`` of the Selector window; this
adapter only translates finite JSON into its operations. Every change is
bound to the inspected draft revision and a one-use preview. Committing a
frame is reviewed with the markup plan it would apply, so the agent route
never needs the interactive markup dialog. Applied actions are shown on the
same Image block buttons and Canvas the user works with.
"""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from .platform_action_previews import PlatformActionPreviewOwner

ADAPTER_KEY = "image_edit"
COMPETENCE = "canvas"

_INT = {"type": "integer"}
_RECT = {"type": "object", "additionalProperties": False, "required": ["x", "y", "w", "h"],
         "properties": {"x": {"type": "integer", "minimum": -32768, "maximum": 32768},
                        "y": {"type": "integer", "minimum": -32768, "maximum": 32768},
                        "w": {"type": "integer", "minimum": 1, "maximum": 32768},
                        "h": {"type": "integer", "minimum": 1, "maximum": 32768}}}
_CHANNEL = {"type": "integer", "minimum": 0, "maximum": 255}
_RGB = {"type": "array", "minItems": 3, "maxItems": 3, "items": _CHANNEL}
_RGBA = {"type": "array", "minItems": 4, "maxItems": 4, "items": _CHANNEL}
_REVISION = {"type": "string", "pattern": "^[a-f0-9]{64}$",
             "description": "revision from image_edit.inspect in this turn."}


def _op(kind, properties=None, required=()):
    return {"type": "object", "additionalProperties": False,
            "required": ["kind", *required],
            "properties": {"kind": {"const": kind}, **(properties or {})}}


# Rectangles are in the pixels of the current draft. Area operations use the
# selected area (image_edit.select_area) when ``rect`` is omitted.
OPERATION_SCHEMAS = (
    _op("crop", {"rect": _RECT}),
    _op("trim", {"tolerance": {"type": "integer", "minimum": 0, "maximum": 255}}),
    _op("rotate", {"quarter_turns": {"type": "integer", "minimum": 1, "maximum": 3,
                                     "description": "Clockwise quarter turns: 1 = right, 3 = left."}},
        ("quarter_turns",)),
    _op("flip", {"axis": {"enum": ["horizontal", "vertical"]}}, ("axis",)),
    _op("resize", {"percent": {"type": "number", "minimum": 1, "maximum": 800},
                   "interpolation": {"enum": ["nearest", "smooth"]}}, ("percent",)),
    _op("pad", {"left": {"type": "integer", "minimum": 0, "maximum": 32768},
                "top": {"type": "integer", "minimum": 0, "maximum": 32768},
                "right": {"type": "integer", "minimum": 0, "maximum": 32768},
                "bottom": {"type": "integer", "minimum": 0, "maximum": 32768},
                "color": _RGBA}, ("left", "top", "right", "bottom")),
    _op("pad_square"),
    _op("opacity", {"percent": {"type": "integer", "minimum": 0, "maximum": 100}}, ("percent",)),
    _op("color_to_alpha", {"color": _RGB, "tolerance": {"type": "integer", "minimum": 0, "maximum": 255}},
        ("color",)),
    _op("region_alpha", {"rect": _RECT, "keep": {"enum": ["inside", "outside"]}}, ("keep",)),
    _op("flatten", {"color": _RGB}),
    _op("brightness_contrast", {"brightness": {"type": "integer", "minimum": -100, "maximum": 100},
                                "contrast": {"type": "integer", "minimum": -100, "maximum": 100}}),
    _op("gamma", {"gamma": {"type": "number", "minimum": 0.1, "maximum": 5.0}}, ("gamma",)),
    _op("auto_contrast", {"clip_percent": {"type": "number", "minimum": 0, "maximum": 10}}),
    _op("equalize", {"adaptive": {"type": "boolean"},
                     "clip_limit": {"type": "number", "minimum": 0.5, "maximum": 40}}),
    _op("grayscale"),
    _op("invert"),
    _op("threshold", {"level": {"type": "integer", "minimum": 0, "maximum": 255}}),
    _op("pixelate", {"rect": _RECT, "block": {"type": "integer", "minimum": 2, "maximum": 256}}),
    _op("fill_rect", {"rect": _RECT, "color": _RGBA}),
)
_AREA_KINDS = frozenset({"crop", "region_alpha", "pixelate", "fill_rect"})

# Operation kind → Image block button that performs it for the user.
_BUTTONS = {
    "crop": "crop", "trim": "trim", "flip:horizontal": "flip_h", "flip:vertical": "flip_v",
    "rotate:1": "rotate_right", "rotate:2": "rotate_right", "rotate:3": "rotate_left",
    "resize": "resize", "pad": "pad", "pad_square": "pad", "opacity": "opacity",
    "color_to_alpha": "color_alpha", "region_alpha:inside": "alpha_outside",
    "region_alpha:outside": "alpha_inside", "flatten": "flatten",
    "brightness_contrast": "brightness", "gamma": "gamma", "auto_contrast": "auto_contrast",
    "equalize": "equalize", "grayscale": "grayscale", "invert": "invert",
    "threshold": "threshold", "pixelate": "pixelate", "fill_rect": "fill",
}

_MARKUP = {"type": "object", "additionalProperties": False,
           "oneOf": [{"required": ["transfer"]}, {"required": ["ask_user"]}],
           "properties": {
               "transfer": {"type": "boolean", "description":
                            "Move the original frame's markup to the new frame (recalculated coordinates)."},
               "ask_user": {"const": True, "description":
                            "Open the markup dialog «Разметка на изменённом кадре» when objects cross "
                            "the border or fall outside; the frame is added after its answer. Answer it "
                            "with the dialog tools (radio fields, then a button) or leave it to the user."},
               "partial": {"enum": ["clip", "fit", "keep", "delete"], "description":
                           "Objects crossing the border; clip keeps the visible part and marks it truncated."},
               "outside": {"enum": ["keep", "fit", "delete"], "description":
                           "Objects outside the new frame; keep leaves them on the original frame."},
               "min_visible_percent": {"type": "integer", "minimum": 0, "maximum": 100}}}

SCHEMAS = {
    "image_edit.inspect": {"type": "object", "additionalProperties": False, "properties": {
        "markup": {"type": "object", "additionalProperties": False, "properties": {
            "partial": _MARKUP["properties"]["partial"],
            "outside": _MARKUP["properties"]["outside"],
            "min_visible_percent": _MARKUP["properties"]["min_visible_percent"]}}}},
    "image_edit.apply_operation": {"type": "object", "additionalProperties": False,
        "required": ["expected_revision", "operation"],
        "properties": {"expected_revision": _REVISION, "operation": {"oneOf": list(OPERATION_SCHEMAS)}}},
    "image_edit.select_area": {"type": "object", "additionalProperties": False,
        "required": ["expected_revision"],
        "properties": {"expected_revision": _REVISION, "rect": _RECT,
                       "element_id": {"type": "string", "minLength": 1, "maxLength": 128},
                       "clear": {"const": True}},
        "oneOf": [{"required": ["rect"]}, {"required": ["element_id"]}, {"required": ["clear"]}]},
    "image_edit.history": {"type": "object", "additionalProperties": False,
        "required": ["expected_revision", "step"],
        "properties": {"expected_revision": _REVISION, "step": {"enum": ["undo", "redo", "reset"]}}},
    "image_edit.cancel": {"type": "object", "additionalProperties": False,
        "required": ["expected_revision"], "properties": {"expected_revision": _REVISION}},
    "image_edit.commit_frame": {"type": "object", "additionalProperties": False,
        "required": ["expected_revision", "markup"],
        "properties": {"expected_revision": _REVISION, "markup": _MARKUP}},
}


def image_edit_specs() -> tuple[ActionSpec, ...]:
    common = ("The draft edits the pixels shown on Canvas without changing the source, project "
              "or timeline until image_edit.commit_frame. Read image_edit.inspect in this turn and "
              "pass its revision. ")
    rows = (
        ("image_edit.inspect", QCoreApplication.translate("AgentImageEdit", "Прочитать правку изображения"), ActionRiskLevel.READ_ONLY, False,
         "Read the Canvas source, the edit draft (steps, size, selected area, undo/redo), the "
         "operation catalogue, commit availability and the markup plan a commit would apply. "
         "Optional markup choices preview the plan for those choices. No state changes."),
        ("image_edit.apply_operation", QCoreApplication.translate("AgentImageEdit", "Изменить изображение"), ActionRiskLevel.LOW, False,
         common + "Apply one step to the draft: crop, trim, rotate, flip, resize, pad, pad_square, "
         "opacity, color_to_alpha, region_alpha, flatten, brightness_contrast, gamma, auto_contrast, "
         "equalize, grayscale, invert, threshold, pixelate, fill_rect. Rectangles are in pixels of "
         "the current draft; area operations without rect use the selected area. The first step "
         "starts the draft from the shown Canvas image."),
        ("image_edit.select_area", QCoreApplication.translate("AgentImageEdit", "Выделить область изображения"), ActionRiskLevel.LOW, False,
         common + "Select a rectangle in draft pixels, the bounds of a Canvas element (element_id: its id or key), "
         "or clear the selection. The area is used by crop, region_alpha, pixelate and fill_rect."),
        ("image_edit.history", QCoreApplication.translate("AgentImageEdit", "Шаг истории правки изображения"), ActionRiskLevel.LOW, False,
         common + "Undo, redo or reset draft steps. This is the draft's own history, not project Undo."),
        ("image_edit.cancel", QCoreApplication.translate("AgentImageEdit", "Отменить правку изображения"), ActionRiskLevel.LOW, False,
         common + "Close the draft without any change to the image, project or timeline."),
        ("image_edit.commit_frame", QCoreApplication.translate("AgentImageEdit", "Добавить изменённое изображение кадром"), ActionRiskLevel.MEDIUM, True,
         common + "Append the result as a new lossless timeline frame and show it; the original frame "
         "stays. With markup.transfer the original frame's markup moves to the new frame with "
         "recalculated coordinates in one project-history entry; objects on the border and outside "
         "follow markup.partial/outside (defaults clip/keep, min_visible_percent 10). The preview "
         "lists every affected object. The move completes when the frame is published: read "
         "image_edit.inspect last_commit.markup until it is transferred or failed. File/video "
         "timelines, recording and import reject the frame."),
    )
    return tuple(ActionSpec(kind=kind, competence=COMPETENCE, adapter_key=ADAPTER_KEY, title=title,
                            summary=summary, risk_level=risk, permission_required=permission,
                            input_schema=deepcopy(SCHEMAS[kind]))
                 for kind, title, risk, permission, summary in rows)


class ImageEditError(ValueError):
    def __init__(self, code: str, message: str = "", details=None):
        super().__init__(code)
        self.code, self.message, self.details = code, message or code, dict(details or {})


class ImageEditAgentAdapter(PlatformActionPreviewOwner):
    key = ADAPTER_KEY
    competence = COMPETENCE

    def __init__(self, main_window):
        self.main_window = main_window
        self._init_action_previews()

    # -- owner access ----------------------------------------------------------------

    def _controller(self):
        controller = getattr(self.main_window, "image_edit_controller", None)
        if controller is None:
            raise ImageEditError("agent.image_edit.unavailable", "The Selector image editor is unavailable.")
        return controller

    def action_is_available(self, spec) -> bool:
        return getattr(self.main_window, "image_edit_controller", None) is not None

    def _block(self):
        panel = getattr(self.main_window, "tools_panel", None)
        return getattr(panel, "image_edit_group", None)

    # -- preview owner hooks -----------------------------------------------------------

    def _preview_scope(self, request, spec):
        return {"kind": spec.kind, "revision": self._controller().draft_revision(),
                "payload": dict(request.input_payload)}

    def _preview_action(self, request, spec):
        try:
            if spec.kind == "image_edit.inspect":
                return self._applied(spec, self.inspect(dict(request.input_payload)),
                                     QCoreApplication.translate("AgentImageEdit", "Правка изображения прочитана."))
            payload = dict(request.input_payload)
            self._require_revision(payload)
            preview = self._describe_change(spec.kind, payload)
            return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence=self.competence,
                                preview_payload=preview, requires_confirmation=spec.permission_required,
                                message=preview["summary"])
        except ImageEditError as exc:
            return self._failed(spec, exc)

    def _apply_action(self, request, spec):
        try:
            payload = dict(request.input_payload)
            if spec.kind == "image_edit.inspect":
                return self._applied(spec, self.inspect(payload),
                                     QCoreApplication.translate("AgentImageEdit", "Правка изображения прочитана."))
            self._require_revision(payload)
            output, message = self._execute(spec.kind, payload)
            output["revision"] = self._controller().draft_revision()
            return self._applied(spec, output, message)
        except ImageEditError as exc:
            return self._failed(spec, exc)

    # -- read ------------------------------------------------------------------------------

    def inspect(self, payload) -> dict:
        from screen_selector.selector.domain.image_source import CanvasImageSource

        controller = self._controller()
        canvas = getattr(self.main_window, "canvas_controller", None)
        source = getattr(canvas, "image_source", None)
        session = controller.session
        output = {
            "revision": controller.draft_revision(),
            "source": {"available": isinstance(source, CanvasImageSource),
                       "frame_ref": str(getattr(source, "frame_ref", "") or ""),
                       "size": [int(source.width), int(source.height)] if isinstance(source, CanvasImageSource) else None},
            "draft": {"active": session is not None},
            "operations": [schema["properties"]["kind"]["const"] for schema in OPERATION_SCHEMAS],
            "coordinates": "Rectangles use pixels of the current draft (initially the Canvas image).",
            "commit": {"blocker": controller.commit_blocker()},
            "last_commit": deepcopy(controller.last_commit),
            "decision_dialog_open": bool(controller.decision_pending),
        }
        if session is not None:
            width, height = session.size()
            translation = session.recipe.translation()
            output["draft"].update(
                steps=session.recipe.to_list(), size=[width, height],
                selected_area=None if session.rect is None else session.rect.to_dict(),
                pending=None if session.pending is None else session.pending.to_dict(),
                can_undo=session.can_undo, can_redo=session.can_redo,
                screen_translation=None if translation is None else list(translation))
            output["commit"]["markup_plan"] = self._plan_payload(payload.get("markup") or {})
        return output

    def _decision(self, markup):
        from screen_selector.selector.domain.image_edit_markup import (
            MarkupTransferDecision, Resolution,
        )
        try:
            return MarkupTransferDecision(
                partial=Resolution(markup.get("partial", "clip")),
                outside=Resolution(markup.get("outside", "keep")),
                min_visible_percent=int(markup.get("min_visible_percent", 10)))
        except ValueError as exc:
            raise ImageEditError("agent.image_edit.markup_choice_invalid", str(exc)) from exc

    def _plan_payload(self, markup) -> dict:
        from screen_selector.selector.domain.image_edit_markup import Placement
        plan = self._controller().markup_plan()
        if plan is None:
            return {}
        decision = self._decision(markup)
        rows = []
        for item in plan.items:
            placement = item.placement_for(decision)
            resolution = decision.resolution_for(placement)
            rows.append({"subject": {"kind": item.subject.kind.value, "id": item.subject.id},
                         "name": item.name, "placement": placement.value,
                         "visible_percent": round(item.visible * 100, 1),
                         "action": "move" if placement is Placement.INSIDE else resolution.value,
                         "bounds_after": list(item.mapped.bounds.as_tuple())})
        return {"result_size": list(plan.result_size), "counts": plan.counts(decision),
                "decision": {"partial": decision.partial.value, "outside": decision.outside.value,
                             "min_visible_percent": decision.min_visible_percent},
                "objects": rows[:200], "objects_truncated": len(rows) > 200,
                "excluded": [{"subject": {"kind": item.subject.kind.value, "id": item.subject.id},
                              "name": item.name, "reason": item.reason} for item in plan.excluded[:100]]}

    # -- changes ---------------------------------------------------------------------------

    def _require_revision(self, payload):
        current = self._controller().draft_revision()
        if payload.get("expected_revision") != current:
            raise ImageEditError("agent.image_edit.revision_stale",
                                 "The draft or the Canvas image changed; read image_edit.inspect again.",
                                 {"current_revision": current})
        if self._controller().decision_pending:
            raise ImageEditError("agent.image_edit.decision_dialog_open",
                                 "The markup dialog is open; answer it through the dialog tools first.")

    def _working_pixels(self):
        """Pixels the next step receives, without starting a draft."""
        controller = self._controller()
        if controller.session is not None:
            return controller.session.working
        from PySide6.QtGui import QImage
        from screen_selector.selector.application.qimage_array import qimage_rgba_view
        from screen_selector.selector.domain.image_source import CanvasImageSource
        source = getattr(getattr(self.main_window, "canvas_controller", None), "image_source", None)
        if not isinstance(source, CanvasImageSource):
            raise ImageEditError("agent.image_edit.no_source", "There is no image on Canvas.")
        image = source.image
        if image.format() != QImage.Format.Format_RGBA8888:
            image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        return qimage_rgba_view(image)

    def _operation(self, spec):
        from screen_selector.selector.domain.image_edit import (
            Crop, ImageEditError as DomainError, Pad, operation_from_dict, square_padding, trim_rect,
        )
        controller = self._controller()
        spec = dict(spec)
        kind = spec["kind"]
        try:
            if kind in _AREA_KINDS and "rect" not in spec:
                session = controller.session
                if session is None or session.rect is None:
                    raise ImageEditError("agent.image_edit.area_required",
                                         "Pass rect or select an area with image_edit.select_area first.")
                spec["rect"] = session.rect.to_dict()
            if kind in {"trim", "pad_square"}:
                working = self._working_pixels()
                if kind == "trim":
                    rect = trim_rect(working, int(spec.get("tolerance", 8)))
                    if rect is None:
                        raise ImageEditError("agent.image_edit.nothing_to_trim", "No uniform border was found.")
                    return Crop(rect)
                height, width = working.shape[:2]
                if width == height:
                    raise ImageEditError("agent.image_edit.already_square", "The image is already square.")
                return Pad(*square_padding(width, height))
            return operation_from_dict(spec)
        except DomainError as exc:
            raise ImageEditError("agent.image_edit.operation_invalid", str(exc)) from exc

    def _describe_change(self, kind, payload) -> dict:
        controller = self._controller()
        if kind == "image_edit.apply_operation":
            operation = self._operation(payload["operation"])
            base = self._working_pixels()
            from screen_selector.selector.domain.image_edit import ImageEditError as DomainError
            try:
                # Validate on the very pixels the step will receive.
                after = operation.apply(base)
            except DomainError as exc:
                raise ImageEditError("agent.image_edit.operation_invalid", str(exc)) from exc
            return {"summary": QCoreApplication.translate("AgentImageEdit", "Шаг правки изображения: {kind}").format(kind=operation.kind),
                    "operation": operation.to_dict(),
                    "draft_size_before": [int(base.shape[1]), int(base.shape[0])],
                    "draft_size_after": [int(after.shape[1]), int(after.shape[0])]}
        if kind == "image_edit.select_area":
            return {"summary": QCoreApplication.translate("AgentImageEdit", "Выделить область изображения"), "request": deepcopy(payload)}
        if kind == "image_edit.history":
            return {"summary": QCoreApplication.translate("AgentImageEdit", "Правка изображения: {step}").format(step=payload["step"])}
        if kind == "image_edit.cancel":
            return {"summary": QCoreApplication.translate("AgentImageEdit", "Закрыть черновик правки без изменений")}
        if kind == "image_edit.commit_frame":
            blocker = controller.commit_blocker()
            if blocker:
                raise ImageEditError(blocker, "The draft cannot be committed now.")
            markup = payload["markup"]
            plan = self._plan_payload(markup) if markup.get("transfer") or markup.get("ask_user") else {}
            session = controller.session
            return {"summary": QCoreApplication.translate("AgentImageEdit", "Добавить изменённое изображение новым кадром"),
                    "result_size": list(session.size()), "steps": session.recipe.to_list(),
                    "from_frame_ref": session.origin.frame_ref,
                    "markup_transfer": bool(markup.get("transfer")),
                    "markup_decision_by_dialog": bool(markup.get("ask_user")), "markup_plan": plan}
        raise ImageEditError("agent.unsupported_action", kind)

    def _execute(self, kind, payload):
        from screen_selector.selector.application.canvas_object_inventory import ElementCommandError
        from screen_selector.selector.domain.image_edit import EditRect, ImageEditError as DomainError
        controller = self._controller()
        try:
            if kind == "image_edit.apply_operation":
                operation = self._operation(payload["operation"])
                controller.apply_checked(operation)
                width, height = controller.session.size()
                return ({"operation": operation.to_dict(), "steps": len(controller.session.recipe),
                         "size": [width, height]},
                        QCoreApplication.translate("AgentImageEdit", "Шаг «{kind}» применён к черновику ({width}×{height}).").format(
                            kind=operation.kind, width=width, height=height))
            if kind == "image_edit.select_area":
                if payload.get("clear"):
                    controller.clear_rect()
                    return {"selected_area": None}, QCoreApplication.translate("AgentImageEdit", "Выделение области снято.")
                rect = (controller.rect_for_element(payload["element_id"]) if "element_id" in payload
                        else EditRect.from_dict(payload["rect"]))
                selected = controller.set_rect(rect)
                return ({"selected_area": selected.to_dict()},
                        QCoreApplication.translate("AgentImageEdit", "Выделена область {w}×{h}.").format(w=selected.w, h=selected.h))
            if kind == "image_edit.history":
                step = payload["step"]
                if not getattr(controller, step)():
                    raise ImageEditError("agent.image_edit.history_unavailable", "Nothing to " + step + ".")
                return {"step": step}, QCoreApplication.translate("AgentImageEdit", "Черновик: {step} выполнено.").format(step=step)
            if kind == "image_edit.cancel":
                if not controller.active:
                    raise ImageEditError("agent.image_edit.no_draft", "There is no active draft.")
                controller.cancel()
                return {"cancelled": True}, QCoreApplication.translate("AgentImageEdit", "Правка изображения отменена.")
            if kind == "image_edit.commit_frame" and payload["markup"].get("ask_user"):
                previous = controller.last_commit
                if not controller.commit_to_timeline():
                    raise ImageEditError(controller.commit_blocker() or "agent.image_edit.frame_rejected",
                                         "The draft could not be committed.")
                if controller.decision_pending:
                    return ({"decision_dialog": "open", "dialog_object_name": "imageEditMarkupDialog"},
                            QCoreApplication.translate("AgentImageEdit", "Открыт диалог разметки; кадр будет добавлен после ответа."))
                receipt = controller.last_commit if controller.last_commit is not previous else {}
                return ({"decision_dialog": "not_needed", "receipt": deepcopy(receipt)},
                        QCoreApplication.translate("AgentImageEdit", "Изображение добавлено новым кадром; решение по разметке не требовалось."))
            if kind == "image_edit.commit_frame":
                markup = payload["markup"]
                receipt = controller.commit_with_decision(
                    transfer=bool(markup.get("transfer")), decision=self._decision(markup))
                if not receipt.get("accepted"):
                    raise ImageEditError("agent.image_edit.frame_rejected",
                                         receipt.get("reason") or "Capture did not accept the frame.",
                                         {"receipt": receipt})
                return ({"receipt": receipt},
                        QCoreApplication.translate("AgentImageEdit", "Изображение {w}×{h} добавлено новым кадром; разметка: {markup}.").format(
                            w=receipt["size"][0], h=receipt["size"][1], markup=receipt["markup"]))
        except DomainError as exc:
            code = str(exc) if str(exc).startswith("image_edit.") else "agent.image_edit.operation_invalid"
            raise ImageEditError(code, str(exc)) from exc
        except ElementCommandError as exc:
            from .selector_commands import element_command_error_message
            raise ImageEditError(f"agent.canvas.{exc.code}", element_command_error_message(exc),
                                 {"reason": str(exc)}) from exc
        raise ImageEditError("agent.unsupported_action", kind)

    # -- results ---------------------------------------------------------------------------

    def _applied(self, spec, output, message):
        return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=self.competence,
                            output_payload=output, message=message)

    def _failed(self, spec, exc: ImageEditError):
        return ActionResult.failed(kind=spec.kind, competence=self.competence, code=exc.code,
                                   message=exc.message, details=exc.details)

    # -- presentation ----------------------------------------------------------------------

    def operation_title(self, request):
        operation = request.input_payload["operation"]
        if operation["kind"] == "rotate" and operation.get("quarter_turns") == 2:
            return QCoreApplication.translate("AgentImageEdit", "Поворот на 180°")
        block = self._block()
        button = block._buttons.get(self._button_key(request)) if block is not None else None
        if button is not None:
            return button.accessibleName().removesuffix("…")
        return QCoreApplication.translate("AgentImageEdit", "Правка изображения")

    def presentation_steps(self, request, result):
        """Show the applied step on the block button that does it, then on Canvas."""
        if result.status != ActionStatus.APPLIED or request.kind == "image_edit.inspect":
            return None
        from ui_common.action_presentation import ActionPresentationStep
        block = self._block()
        canvas_view = getattr(getattr(self.main_window, "canvas_controller", None), "view", None)
        if block is None:
            return None
        key = self._button_key(request)
        target = None
        if key in block._buttons:
            target = block._buttons[key]
        elif key in {"undo", "redo", "reset"}:
            target = getattr(block, f"{key}_button")
        elif key == "cancel":
            target = block.toggle
        elif key == "commit" and block.commit_button.isVisible():
            target = block.commit_button
        steps = []
        message = str(result.message or request.kind)

        def reveal_block():
            if block.expanded:
                return None
            block.set_expanded(True)
            return lambda: block.set_expanded(False)

        if target is not None:
            steps.append(ActionPresentationStep(target.window(), lambda: target, message,
                                                reveal=reveal_block))
        if canvas_view is not None and request.kind != "image_edit.cancel":
            steps.append(ActionPresentationStep(canvas_view.window(), lambda: canvas_view, message))
        return steps or None

    @staticmethod
    def _button_key(request):
        payload = dict(request.input_payload)
        if request.kind == "image_edit.select_area":
            return "select"
        if request.kind == "image_edit.history":
            return payload.get("step", "")
        if request.kind == "image_edit.cancel":
            return "cancel"
        if request.kind == "image_edit.commit_frame":
            return "commit"
        operation = payload.get("operation") or {}
        kind = operation.get("kind", "")
        for suffix in (operation.get("axis"), operation.get("quarter_turns"), operation.get("keep")):
            if suffix is not None and f"{kind}:{suffix}" in _BUTTONS:
                return _BUTTONS[f"{kind}:{suffix}"]
        return _BUTTONS.get(kind, "")
