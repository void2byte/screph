"""Agent/MCP route to screen snips: read the desktop, put a part of it on the timeline.

The owner is ``ScreenSnipController`` of the Selector window, the same one the
Ctrl+Alt+S overlay drives. An agent names what the user would pick: a screen,
a window or a rectangle in native desktop pixels, and where the snip goes: a
boundary between frames (a new frame) or a frame that grows to the right. The
desktop is frozen with Screph's windows hidden, so the snip is taken after the
reviewed command returns: the command starts a job and ``capture.snip_status``
reads its outcome.

``capture.attach_image`` uses the same owner and job for a ready image: an
image file, or a cut from another image-file frame, packed into the free space
of a frame's panel (anywhere, under the frame or beside it). The frame keeps its
place, its markup is re-bound to the grown image, and no new frame appears on
the timeline.

``capture.frame_layout`` reads that panel: the frame's own image and the
attached pieces with their rectangles, origins and markup.
``capture.edit_frame_layout`` rearranges it through the same owner and job:
move or remove one piece, repack all, trim the empty margins.
"""

from __future__ import annotations

from copy import deepcopy
import time

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from ai_agent.contracts import ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from runtime.agent_hosts.general_stop import general_stop
from .platform_action_previews import PlatformActionPreviewOwner, scope_digest

ADAPTER_KEY = "screen_snip"
COMPETENCE = "capture"
INSPECT, SNIP, STATUS = "capture.inspect_screen", "capture.snip_screen", "capture.snip_status"
ATTACH = "capture.attach_image"
LAYOUT, EDIT_LAYOUT = "capture.frame_layout", "capture.edit_frame_layout"
WINDOW_LIMIT = 100
PUBLICATION_WAIT_SECONDS = 15.0  # how long a placed frame may take to appear on Canvas

_COORDINATE = {"type": "integer", "minimum": -65536, "maximum": 65536}
_SIDE = {"type": "integer", "minimum": 1, "maximum": 65536}
_RECT = {"type": "object", "additionalProperties": False, "required": ["x", "y", "w", "h"],
         "properties": {"x": _COORDINATE, "y": _COORDINATE, "w": _SIDE, "h": _SIDE},
         "description": "Native (physical) pixels of the virtual desktop, as capture.inspect_screen reports."}


def _variant(kind, properties=None, required=(), **extra):
    return {"type": "object", "additionalProperties": False, "required": ["kind", *required],
            "properties": {"kind": {"const": kind}, **(properties or {})}, **extra}


_TARGET = {"oneOf": [
    _variant("region", {"rect": _RECT}, ("rect",)),
    _variant("window", {
        "window_id": {"type": "integer", "description": "window_id from capture.inspect_screen."},
        "title": {"type": "string", "minLength": 1, "maxLength": 512,
                  "description": "Exact window title; the topmost such window is taken."}},
        oneOf=[{"required": ["window_id"]}, {"required": ["title"]}]),
    _variant("screen", {"screen": {"type": "string", "minLength": 1, "maxLength": 128,
                                   "description": "Screen name; the primary screen when omitted."}}),
]}
_PLACEMENT = {"oneOf": [
    _variant("cursor"),
    _variant("new_frame", {"frame_gap": {
        "type": "integer", "minimum": 0,
        "description": "Index the new frame gets: 0 is before the first frame; omitted is after the last."}}),
    _variant("extend_frame", {
        "frame_index": {"type": "integer", "minimum": 0,
                        "description": "Zero-based frame that takes the snip; the shown frame when omitted."},
        "side": {"enum": ["pack", "right", "bottom"],
                 "description": "pack (default): the first free place of the frame's panel; bottom: the "
                                "first free place under the frame's own image; right: to the right of it."}}),
]}
_REVISION = {"type": "string", "pattern": "^[a-f0-9]{64}$",
             "description": "revision from capture.inspect_screen."}
_FRAME_RECT = {"type": "object", "additionalProperties": False, "required": ["x", "y", "w", "h"],
               "properties": {"x": {"type": "integer", "minimum": 0}, "y": {"type": "integer", "minimum": 0},
                              "w": _SIDE, "h": _SIDE},
               "description": "Pixels of that frame's image; the whole frame when omitted."}
_IMAGE = {"oneOf": [
    _variant("file", {"path": {"type": "string", "minLength": 3, "maxLength": 4096,
                               "description": "Absolute path of a PNG/JPEG/BMP/WebP image file."}}, ("path",)),
    _variant("frame", {"frame_index": {"type": "integer", "minimum": 0,
                                       "description": "Zero-based image-file frame to cut from."},
                       "rect": _FRAME_RECT}, ("frame_index",)),
]}
_ATTACH_PLACEMENT = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "frame_index": {"type": "integer", "minimum": 0,
                        "description": "Zero-based image-file frame that grows; the shown frame when omitted."},
        "side": {"enum": ["pack", "right", "bottom"],
                 "description": "pack (default): the first free place of the frame's panel, which grows "
                                "downwards only when nothing fits; bottom: the first free place under the "
                                "frame's own image (the panel grows downwards); right: the first free place "
                                "to the right of it (the panel grows to the right)."},
    },
}
_FRAME_INDEX = {"type": "integer", "minimum": 0,
                "description": "Zero-based image-file frame; the shown frame when omitted."}
_PIECE_ID = {"type": "string", "pattern": "^p[0-9]{1,6}$", "description": "Piece ID from capture.frame_layout."}
_PIXEL = {"type": "integer", "minimum": 0, "maximum": 32768}
_LAYOUT_EDIT = {"oneOf": [
    _variant("move", {"piece_id": _PIECE_ID, "x": _PIXEL, "y": _PIXEL}, ("piece_id", "x", "y")),
    _variant("remove", {"piece_id": _PIECE_ID}, ("piece_id",)),
    _variant("repack"),
    _variant("trim"),
]}
_JOB = {"type": "string", "pattern": "^snip-[0-9]{1,9}$"}

SCHEMAS = {
    INSPECT: {"type": "object", "additionalProperties": False, "properties": {}},
    SNIP: {"type": "object", "additionalProperties": False, "required": ["expected_revision", "target"],
           "properties": {"expected_revision": _REVISION, "target": _TARGET, "placement": _PLACEMENT}},
    STATUS: {"type": "object", "additionalProperties": False, "required": ["job_id"],
             "properties": {"job_id": _JOB}},
    ATTACH: {"type": "object", "additionalProperties": False, "required": ["expected_revision", "image"],
             "properties": {"expected_revision": _REVISION, "image": _IMAGE, "placement": _ATTACH_PLACEMENT}},
    LAYOUT: {"type": "object", "additionalProperties": False, "properties": {"frame_index": _FRAME_INDEX}},
    EDIT_LAYOUT: {"type": "object", "additionalProperties": False, "required": ["expected_revision", "edit"],
                  "properties": {"expected_revision": {**_REVISION, "description":
                                                       "revision from capture.frame_layout or capture.inspect_screen."},
                                 "frame_index": _FRAME_INDEX, "edit": _LAYOUT_EDIT}},
}


def screen_snip_specs() -> tuple[ActionSpec, ...]:
    # Titles are marked where they are written, so the extractor sees their context.
    rows = (
        (INSPECT, QT_TRANSLATE_NOOP("AgentScreenSnip", "Прочитать экран для снимка"),
         ActionRiskLevel.READ_ONLY, False,
         "Read what a screen snip can take and where it would go: the virtual desktop, its screens "
         "and visible top-level windows (topmost first, Screph's own windows excluded) in native "
         "pixels, the timeline (kind, frame count, shown frame, insertion cursor) and the default "
         "placement the user's Ctrl+Alt+S would use. Returns revision for capture.snip_screen and the "
         "latest snip job. Takes no picture and changes nothing."),
        (SNIP, QT_TRANSLATE_NOOP("AgentScreenSnip", "Сделать снимок экрана на таймлайн"),
         ActionRiskLevel.MEDIUM, True,
         "Take a snip of the screen and add it to the Capture timeline in native pixels (no "
         "rescaling, whatever the display scaling is). target: a screen, a window (window_id or "
         "exact title) or a region rect in native desktop pixels; parts outside the desktop are cut "
         "off. placement: new_frame puts the snip as a new frame at boundary frame_gap; extend_frame "
         "attaches it to frame frame_index as a piece of its panel, packed into free space (side pack, "
         "default), under the frame (bottom) or beside it (right): that frame's pixels and markup keep "
         "their coordinates and the markup is re-bound to the new image (object IDs kept); cursor "
         "(default) follows the timeline cursor like the user's hotkey. Screph hides its windows "
         "while the desktop is frozen. Returns job_id with state pending: read capture.snip_status "
         "until it is completed, failed or cancelled; completed carries the receipt with frame_index "
         "and frame_ref. A new frame is one project-history step; an extended frame is two (image, "
         "then markup). A recorded series only takes a new frame at its end; extend_frame needs a "
         "frame made of a single image file and unlocked markup. Read capture.inspect_screen first "
         "and pass its revision."),
        (ATTACH, QT_TRANSLATE_NOOP("AgentScreenSnip", "Добавить изображение в сборный кадр"),
         ActionRiskLevel.MEDIUM, True,
         "Attach a ready image to an existing image-file frame of the Capture timeline, without a new "
         "frame. image: a file (absolute path) or a cut of another image-file frame (frame_index and "
         "rect in that frame's pixels; the whole frame without rect). The image becomes a piece of the "
         "frame's panel: placement.side pack (default) puts it into the first free place between the "
         "pieces already there, 12 px apart, and the panel grows downwards only when nothing fits; "
         "bottom limits the place to the area under the frame's own image, right to the area to its "
         "right (the panel then grows to the right); a piece never stacks at an edge while a free cell "
         "fits it. placement.frame_index is the frame that grows "
         "(the shown frame when omitted). The frame's own pixels keep their coordinates and are never "
         "covered, the panel background is a uniform dark fill with a thin line around every piece, "
         "the piece keeps its own image file, the frame keeps its clip "
         "and place on the timeline, and its markup is re-bound to the grown image (object IDs and CV "
         "bindings kept). Two project-history steps (image, then markup). Refused for a recorded "
         "series, a video or folder clip, locked markup, or a frame over 32768 px per side or 64 MP. "
         "Read capture.inspect_screen first and pass its revision. Returns job_id with state pending: "
         "read capture.snip_status until it is completed (receipt with frame_ref, attached_at, "
         "frame_size, piece and markup) or failed. Rearrange pieces later with "
         "capture.edit_frame_layout."),
        (LAYOUT, QT_TRANSLATE_NOOP("AgentScreenSnip", "Прочитать раскладку сборного кадра"),
         ActionRiskLevel.READ_ONLY, False,
         "Read the panel of an image-file frame: size, base (the frame's own image, always at 0,0) and "
         "pieces, the images attached to it, each with id, rect in the frame's pixels, origin (snip, "
         "attached file or the source frame and rect of a cut), its own image file and markup (IDs of "
         "the elements and features whose centre is inside it). Also free_fraction (empty share of the "
         "panel), repacked_size (the size capture.edit_frame_layout repack would give), "
         "markup_outside_pieces and recorded: false means the frame was grown before layouts were "
         "recorded and its pieces are recovered from the image's transparency (touching pieces of "
         "equal size come as one; check before moving). Returns revision for "
         "capture.edit_frame_layout. Changes nothing."),
        (EDIT_LAYOUT, QT_TRANSLATE_NOOP("AgentScreenSnip", "Изменить раскладку сборного кадра"),
         ActionRiskLevel.MEDIUM, True,
         "Rearrange the images attached to an image-file frame. edit.kind move puts piece piece_id "
         "with its top-left corner at x, y (frame pixels; it may not overlap the base or another "
         "piece, the panel grows to hold it); remove takes a piece without markup out of the panel "
         "(its image file stays); repack packs every piece anew under the frame's own image, tallest "
         "first, 12 px apart, and trims the panel; trim cuts the empty right and bottom margins. The "
         "frame's own image never moves. Markup whose centre is inside a moved piece moves with it "
         "(elements, features, feature points; object IDs kept, CV bindings re-bound and their results "
         "marked stale); all other markup keeps its pixels. The frame gets one new image revision and "
         "keeps its clip; two project-history steps (image, then markup). The preview lists the new "
         "frame size, every moved piece with its markup and markup that would fall outside the frame. "
         "Refused for locked markup or a frame that is not a single image file. Read "
         "capture.frame_layout first and pass its revision. Returns job_id with state pending: read "
         "capture.snip_status until it is completed (receipt with frame_ref, frame_size, "
         "moved_pieces, layout and markup) or failed."),
        (STATUS, QT_TRANSLATE_NOOP("AgentScreenSnip", "Состояние снимка экрана"),
         ActionRiskLevel.READ_ONLY, False,
         "Read the snip or attach job started by capture.snip_screen or capture.attach_image. pending "
         "is not completion. completed "
         "returns the receipt: placement, frame_index, frame_ref, size, file, markup (none, "
         "transferred, partial or failed) and whether Canvas shows the frame; failed returns "
         "error_code and error. Only the latest job is kept."),
    )
    return tuple(ActionSpec(kind=kind, competence=COMPETENCE, adapter_key=ADAPTER_KEY,
                            title=QCoreApplication.translate("AgentScreenSnip", title),
                            summary=summary, risk_level=risk, permission_required=permission,
                            input_schema=deepcopy(SCHEMAS[kind]))
                 for kind, title, risk, permission, summary in rows)


class ScreenSnipError(ValueError):
    def __init__(self, code: str, message: str, details=None) -> None:
        super().__init__(message)
        self.code, self.message, self.details = code, message, dict(details or {})


def _owner_code(code: str) -> str:
    """``snip.frame_markup_locked`` and ``target_window_missing`` as agent codes."""
    return "agent.capture.snip_" + str(code).removeprefix("snip.")


def _admit() -> None:
    """Asked right before the change: the person may have stopped all agents since the order."""
    from screen_selector.capture.application.screen_snip import SnipTargetError
    if general_stop().active():
        raise SnipTargetError("agents_stopped", "The person has stopped all agents: nothing was changed.")


class ScreenSnipAgentAdapter(PlatformActionPreviewOwner):
    key = ADAPTER_KEY
    competence = COMPETENCE

    def __init__(self, main_window) -> None:
        self.main_window = main_window
        self._init_action_previews()

    # -- owner access ----------------------------------------------------------------------

    def _controller(self):
        controller = getattr(self.main_window, "screen_snip_controller", None)
        if controller is None:
            raise ScreenSnipError("agent.capture.snip_unavailable",
                                  "Screen snips are unavailable in this window.")
        return controller

    def action_is_available(self, spec) -> bool:
        return getattr(self.main_window, "screen_snip_controller", None) is not None

    def _timeline(self) -> dict:
        from screen_selector.selector.application.snip_placement import SnipPlacementError
        try:
            return self._controller().placement.timeline_state()
        except SnipPlacementError as error:
            raise ScreenSnipError(_owner_code(error.code), str(error)) from error

    def _revision(self) -> str:
        controller = self._controller()
        return scope_digest({"timeline": self._timeline(), "snip_id": controller.snip_id,
                             "active": bool(controller.active)})

    # -- preview owner hooks ---------------------------------------------------------------

    def _preview_scope(self, request, spec):
        return {"kind": spec.kind, "revision": self._revision(), "payload": dict(request.input_payload)}

    def _preview_action(self, request, spec):
        try:
            if spec.kind not in (SNIP, ATTACH, EDIT_LAYOUT):
                return self._read(spec, dict(request.input_payload))
            payload = dict(request.input_payload)
            plan = (self._attach_plan(payload) if spec.kind == ATTACH
                    else self._layout_plan(payload) if spec.kind == EDIT_LAYOUT else self._plan(payload))
            return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence=self.competence,
                                preview_payload=plan["preview"], requires_confirmation=True,
                                message=plan["preview"]["summary"])
        except ScreenSnipError as error:
            return self._blocked(spec, error)

    def _apply_action(self, request, spec):
        try:
            if spec.kind == ATTACH:
                return self._attach(spec, dict(request.input_payload))
            if spec.kind == EDIT_LAYOUT:
                return self._edit_layout(spec, dict(request.input_payload))
            if spec.kind != SNIP:
                return self._read(spec, dict(request.input_payload))
            payload = dict(request.input_payload)
            plan = self._plan(payload)
            controller, target = self._controller(), dict(payload["target"])
            if not controller.capture_target(lambda frozen: frozen.select_target(target), admit=_admit,
                                             destination=plan["destination"], exact=plan["exact"]):
                raise ScreenSnipError("agent.capture.snip_not_started",
                                      controller.last_error or "The snip did not start.")
            return self._applied(spec, {
                "job_id": f"snip-{controller.snip_id}", "state": "pending",
                "next": "Read capture.snip_status with this job_id until the state is terminal."},
                QCoreApplication.translate("AgentScreenSnip", "Снимок экрана запущен."))
        except ScreenSnipError as error:
            return self._blocked(spec, error)

    def _read(self, spec, payload):
        if spec.kind == INSPECT:
            return self._applied(spec, self.inspect(), QCoreApplication.translate(
                "AgentScreenSnip", "Экран и таймлайн прочитаны."))
        if spec.kind == LAYOUT:
            return self._applied(spec, self.frame_layout(payload.get("frame_index")), QCoreApplication.translate(
                "AgentScreenSnip", "Раскладка сборного кадра прочитана."))
        return self._applied(spec, self.status(str(payload.get("job_id") or "")), QCoreApplication.translate(
            "AgentScreenSnip", "Состояние снимка прочитано."))

    # -- read ------------------------------------------------------------------------------

    def _layout(self):
        try:
            return self._controller().desktop_layout()
        except ScreenSnipError:
            raise
        except Exception as error:
            raise ScreenSnipError("agent.capture.snip_desktop_unavailable", str(error)) from error

    def inspect(self) -> dict:
        controller = self._controller()
        placement = controller.placement
        timeline = self._timeline()
        desktop = self._layout().describe()
        windows = desktop.pop("windows")
        default = placement.destination_from_cursor()
        resolved, note = placement.resolve(default)
        recorded = timeline["kind"] == "recorded"
        return {
            "revision": self._revision(),
            "coordinates": "Native (physical) pixels of the virtual desktop; a snip keeps this scale.",
            **desktop,
            "windows": windows[:WINDOW_LIMIT], "windows_truncated": len(windows) > WINDOW_LIMIT,
            "window_targets_supported": bool(windows),
            "timeline": {key: timeline[key] for key in ("kind", "frame_count", "current_frame", "cursor")},
            "placements": {"new_frame": "end only" if recorded else "any boundary between clips",
                           "extend_frame": "unsupported" if recorded or not timeline["frame_count"]
                           else "single image-file frames"},
            "default_placement": {**resolved.to_dict(), "description": placement.describe(default),
                                  "note": note},
            "snip": {"active": bool(controller.active),
                     "last": None if controller.last_result is None else self._job(controller.last_result)},
        }

    def _job(self, result: dict) -> dict:
        """A finished job; a placed frame counts as done once Canvas shows it."""
        job = {"job_id": f"snip-{result['snip_id']}", "state": result["state"]}
        if result["state"] == "failed":
            job.update(error_code=_owner_code(result.get("error_code", "capture_failed")),
                       error=str(result.get("error") or ""))
        receipt = result.get("receipt")
        if receipt is None:
            return job
        job["receipt"] = deepcopy(receipt)
        timeline = self._timeline()
        source = getattr(getattr(self.main_window, "canvas_controller", None), "image_source", None)
        shown = (source is not None and str(getattr(source, "frame_ref", "") or "") == receipt.get("frame_ref")
                 and bool(source.context.source_image_sha256))
        job["shown_on_canvas"] = bool(shown)
        publishing = time.monotonic() - float(result.get("finished_at", 0.0)) < PUBLICATION_WAIT_SECONDS
        if not shown and publishing and timeline["current_frame"] == receipt.get("frame_index"):
            job["state"] = "pending"  # the frame is placed and is being published on Canvas
        return job

    def status(self, job_id: str) -> dict:
        controller = self._controller()
        digits = job_id.rpartition("-")[2]
        number = int(digits) if digits.isdigit() else 0
        if not 1 <= number <= controller.snip_id:
            raise ScreenSnipError("agent.capture.snip_job_unknown", "There is no such snip job.",
                                  {"job_id": job_id})
        result = controller.last_result
        if result is not None and result["snip_id"] == number:
            return self._job(result)
        if number == controller.snip_id and controller.active:
            return {"job_id": job_id, "state": "pending"}
        raise ScreenSnipError("agent.capture.snip_job_unknown",
                              "Only the latest snip job is kept; this one was replaced.", {"job_id": job_id})

    def cancel_owned_snip(self, job_id: str) -> None:
        """Stop this exact job if it is still the running one."""
        controller = self._controller()
        if job_id == f"snip-{controller.snip_id}" and controller.active:
            controller.cancel()

    # -- change ----------------------------------------------------------------------------

    def _plan(self, payload) -> dict:
        from screen_selector.capture.application.screen_snip import SnipTargetError, rect_dict
        from screen_selector.selector.application.snip_placement import (
            EXTEND_FRAME, NEW_FRAME, PACK, SnipDestination, SnipPlacementError,
        )
        controller = self._controller()
        current = self._revision()
        if payload.get("expected_revision") != current:
            raise ScreenSnipError("agent.capture.snip_revision_stale",
                                  "The timeline changed; read capture.inspect_screen again.",
                                  {"current_revision": current})
        if controller.active:
            raise ScreenSnipError("agent.capture.snip_busy", "Another screen snip is in progress.")
        target = dict(payload.get("target") or {})
        try:
            selection = self._layout().select_target(target)
        except SnipTargetError as error:
            raise ScreenSnipError(_owner_code(error.code), str(error), {"target": target}) from error
        timeline = self._timeline()
        wanted = dict(payload.get("placement") or {"kind": "cursor"})
        exact = wanted.get("kind") != "cursor"
        if wanted.get("kind") == NEW_FRAME:
            destination = SnipDestination(NEW_FRAME, int(wanted.get("frame_gap", timeline["frame_count"])))
        elif wanted.get("kind") == EXTEND_FRAME:
            if not timeline["frame_count"]:
                raise ScreenSnipError("agent.capture.snip_frame_out_of_range",
                                      "The timeline has no frame to extend.")
            destination = SnipDestination(EXTEND_FRAME, frame_index=int(
                wanted.get("frame_index", timeline["current_frame"])), side=str(wanted.get("side") or PACK))
        else:
            destination = controller.placement.destination_from_cursor()
        size = (selection.rect.width, selection.rect.height)
        try:
            check = controller.placement.check(destination, size, exact=exact)
        except SnipPlacementError as error:
            raise ScreenSnipError(_owner_code(error.code), str(error),
                                  {"placement": destination.to_dict()}) from error
        requested = target.get("rect")
        described = {"kind": selection.mode, "rect": rect_dict(selection.rect), "size": list(size),
                     "clipped_to_desktop": bool(
                         (requested is not None and requested != rect_dict(selection.rect))
                         or (selection.window is not None and selection.window.rect != selection.rect))}
        if selection.window is not None:
            described["window"] = {"window_id": selection.window.native_id, "title": selection.window.title,
                                   "process_id": selection.window.process_id}
        if selection.screen_name:
            described["screen"] = selection.screen_name
        summary = QCoreApplication.translate("AgentScreenSnip", "Снимок {width}×{height}. {where}").format(
            width=size[0], height=size[1], where=check["description"]).strip()
        return {"destination": controller.placement.resolve(destination)[0], "exact": exact,
                "preview": {"target": described, "placement": check, "summary": summary,
                            "result": "A pending job; capture.snip_status reports the placed frame."}}

    def _attach_image(self, image: dict):
        from screen_selector.selector.application.snip_placement import SnipPlacementError
        placement = self._controller().placement
        try:
            if image.get("kind") == "file":
                return placement.load_image_file(str(image.get("path") or ""))
            rect = image.get("rect")
            return placement.frame_cut(int(image["frame_index"]), None if rect is None else (
                int(rect["x"]), int(rect["y"]), int(rect["w"]), int(rect["h"])))
        except SnipPlacementError as error:
            raise ScreenSnipError(_owner_code(error.code), str(error), {"image": image}) from error

    def _attach_plan(self, payload) -> dict:
        from screen_selector.selector.application.snip_placement import (
            BOTTOM, EXTEND_FRAME, PACK, RIGHT, SnipDestination, SnipPlacementError,
        )
        controller = self._controller()
        current = self._revision()
        if payload.get("expected_revision") != current:
            raise ScreenSnipError("agent.capture.snip_revision_stale",
                                  "The timeline changed; read capture.inspect_screen again.",
                                  {"current_revision": current})
        if controller.active:
            raise ScreenSnipError("agent.capture.snip_busy", "Another screen snip or attach is in progress.")
        timeline = self._timeline()
        if not timeline["frame_count"]:
            raise ScreenSnipError("agent.capture.snip_frame_out_of_range", "The timeline has no frame to extend.")
        wanted = dict(payload.get("placement") or {})
        destination = SnipDestination(EXTEND_FRAME, frame_index=int(
            wanted.get("frame_index", timeline["current_frame"])), side=str(wanted.get("side") or PACK))
        image, context = self._attach_image(dict(payload["image"]))
        size = (image.width(), image.height())
        try:
            check = controller.placement.check(destination, size, exact=True)
        except SnipPlacementError as error:
            raise ScreenSnipError(_owner_code(error.code), str(error),
                                  {"placement": destination.to_dict()}) from error
        where = {
            BOTTOM: QCoreApplication.translate("AgentScreenSnip", "снизу"),
            RIGHT: QCoreApplication.translate("AgentScreenSnip", "справа"),
            PACK: QCoreApplication.translate("AgentScreenSnip", "в ({x}, {y})").format(**check["attached_at"]),
        }[destination.side]
        summary = QCoreApplication.translate(
            "AgentScreenSnip", "Изображение {width}×{height} будет добавлено к кадру {number} {where}.").format(
                width=size[0], height=size[1], number=destination.frame_index + 1, where=where)
        described = {key: value for key, value in context.items() if key != "capture_provenance"}
        described.update(kind=payload["image"]["kind"], size=list(size))
        return {"destination": destination, "image": image, "context": context,
                "preview": {"image": described, "placement": check, "summary": summary,
                            "result": "A pending job; capture.snip_status reports the grown frame."}}

    def _attach(self, spec, payload):
        plan = self._attach_plan(payload)
        controller = self._controller()
        if not controller.attach_image(plan["image"], plan["context"], plan["destination"], exact=True,
                                       admit=_admit):
            raise ScreenSnipError("agent.capture.snip_not_started",
                                  controller.last_error or "The image was not attached.")
        return self._applied(spec, {
            "job_id": f"snip-{controller.snip_id}", "state": "pending",
            "next": "Read capture.snip_status with this job_id until the state is terminal."},
            QCoreApplication.translate("AgentScreenSnip", "Добавление изображения к кадру запущено."))

    # -- the frame's panel -----------------------------------------------------------------

    def _frame_index(self, wanted) -> int:
        timeline = self._timeline()
        if not timeline["frame_count"]:
            raise ScreenSnipError("agent.capture.snip_frame_out_of_range", "The timeline has no frames.")
        return int(timeline["current_frame"] if wanted is None else wanted)

    def frame_layout(self, frame_index=None) -> dict:
        from screen_selector.selector.application.snip_placement import SnipPlacementError
        index = self._frame_index(frame_index)
        try:
            layout = self._controller().placement.frame_layout(index)
        except SnipPlacementError as error:
            raise ScreenSnipError(_owner_code(error.code), str(error), {"frame_index": index}) from error
        return {"revision": self._revision(), **layout,
                "coordinates": "Pixels of the frame's image; base is the frame's own image and never moves."}

    def _layout_plan(self, payload) -> dict:
        from screen_selector.selector.application.snip_placement import SnipPlacementError
        controller = self._controller()
        current = self._revision()
        if payload.get("expected_revision") != current:
            raise ScreenSnipError("agent.capture.snip_revision_stale",
                                  "The timeline changed; read capture.frame_layout again.",
                                  {"current_revision": current})
        if controller.active:
            raise ScreenSnipError("agent.capture.snip_busy", "Another screen snip or frame edit is in progress.")
        index, edit = self._frame_index(payload.get("frame_index")), dict(payload["edit"])
        try:
            check = controller.placement.check_layout_edit(index, edit)
        except SnipPlacementError as error:
            raise ScreenSnipError(_owner_code(error.code), str(error), {"frame_index": index, "edit": edit}) from error
        summary = QCoreApplication.translate(
            "AgentScreenSnip",
            "Раскладка сборного кадра {number}: {before_w}×{before_h} → {width}×{height}, вырезок перемещено: {moved}, "
            "удалено: {removed}.").format(
                number=index + 1, before_w=check["frame_size_before"][0], before_h=check["frame_size_before"][1],
                width=check["frame_size"][0], height=check["frame_size"][1],
                moved=len(check["moved_pieces"]), removed=len(check["removed_pieces"]))
        return {"frame_index": index, "edit": edit,
                "preview": {"edit": edit, "layout_edit": check, "summary": summary,
                            "result": "A pending job; capture.snip_status reports the rearranged frame."}}

    def _edit_layout(self, spec, payload):
        plan = self._layout_plan(payload)
        controller = self._controller()
        if not controller.edit_frame_layout(plan["frame_index"], plan["edit"], admit=_admit):
            raise ScreenSnipError("agent.capture.snip_not_started",
                                  controller.last_error or "The frame layout was not changed.")
        return self._applied(spec, {
            "job_id": f"snip-{controller.snip_id}", "state": "pending",
            "next": "Read capture.snip_status with this job_id until the state is terminal."},
            QCoreApplication.translate("AgentScreenSnip", "Изменение раскладки сборного кадра запущено."))

    # -- results ---------------------------------------------------------------------------

    def _applied(self, spec, output, message):
        return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=self.competence,
                            output_payload=output, message=message)

    def _blocked(self, spec, error: ScreenSnipError):
        return ActionResult.blocked(kind=spec.kind, competence=self.competence, code=error.code,
                                    message=error.message, details=error.details)
