"""Physical calls shared by the host and the window owner. No application steps or OS imports."""

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
import re

from runtime.host_capture.protocol import number

from .drag import DRAG, check_area, project_area
from .protocol import Refused, require

CLICK, ESCAPE, FOCUS = "gui.click", "gui.escape", "window.focus"
RIGHT_CLICK, CTRL_CLICK, DOUBLE_CLICK = "gui.right_click", "gui.ctrl_click", "gui.double_click"
MOVE, SCROLL = "gui.move", "gui.scroll"
KEY, HOTKEY, TEXT = "gui.key", "gui.hotkey", "gui.text"
# One generic call of the input library. The node maps it onto the physical actions above,
# so every guard, pause, STOP, journal and receipt rule stays the same.
LIBRARY_INPUT = "library.input"
# Internal action of library.input; never an assigned operation.
CLIPBOARD = "library.set_clipboard_text"
CLICKS = (CLICK, RIGHT_CLICK, CTRL_CLICK, DOUBLE_CLICK)
POINTER = (*CLICKS, MOVE, SCROLL)
KEYBOARD = (KEY, HOTKEY, TEXT, ESCAPE)
RESOURCE_ACTIONS = (*POINTER, DRAG, KEY, HOTKEY, TEXT, FOCUS, LIBRARY_INPUT)
MOTION_FIELDS = ("straightness", "min_curvature", "max_curvature", "distance_jitter", "candidate_count",
                 "duration_factor")
LIBRARY_METHODS = ("click_area", "move_to_area", "drag_from_to", "scroll", "press_key", "press_hotkey",
                   "type_text", "set_clipboard_text")
# Pacing options passed to the library as they are. Callbacks, release tracking and warnings stay Runtime's.
LIBRARY_OPTIONS = {
    "click_area": ("pause_before", "pause_after", "interval"),
    "move_to_area": ("pause_after",),
    "drag_from_to": (),
    "scroll": (),
}


def interrupted_approach(operation, phase, release):
    """Motion towards the target was possible, but the first press/scroll was never entered."""
    return operation in (*CLICKS, DRAG, SCROLL) and phase == "moving" and release == "not_held"


def check_ticks(ticks):
    """Signed vertical notches. Positive is down, negative is up."""
    require(number(ticks, -(2**63)) and ticks != 0, "window.invalid_scroll")


def check_duration_ms(duration):
    require(number(duration), "window.invalid_drag_duration")


def check_key(action, key, modifiers):
    require(type(key) is str and re.fullmatch(
        r"[A-Z0-9]|F(?:[1-9]|1[0-2])|ENTER|TAB|SPACE|UP|DOWN|LEFT|RIGHT|HOME|END|DELETE|BACKSPACE",
        key), "window.invalid_key")
    require(type(modifiers) is tuple and bool(modifiers) == (action == HOTKEY)
            and all(k in ("ALT", "CTRL", "SHIFT") for k in modifiers)
            and len(set(modifiers)) == len(modifiers), "window.invalid_key")


def check_text(text):
    require(type(text) is str and text and text.isprintable(), "window.invalid_text")


def check_motion(motion):
    """The arguments of screph_input straightened_motion(), with the same limits."""
    from screph_input.input_devices.motion import MAX_STRAIGHTNESS, valid_duration_factor

    def real(value):
        return type(value) in (int, float) and isfinite(value)

    require(type(motion) is dict and set(motion) <= set(MOTION_FIELDS) and "straightness" in motion
            and real(motion["straightness"]) and 0 <= motion["straightness"] <= MAX_STRAIGHTNESS
            and real(low := motion.get("min_curvature", 0.0)) and low >= 0
            and (motion.get("max_curvature") is None or real(motion["max_curvature"])
                 and motion["max_curvature"] >= low)
            and real(jitter := motion.get("distance_jitter", 0.05)) and 0 <= jitter < 1
            and valid_duration_factor(motion.get("duration_factor", 1.0))
            and type(count := motion.get("candidate_count", 1)) is int and count >= 1, "window.invalid_motion")
    return tuple(sorted(motion.items()))


def _option(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def check_avoid(avoid, binding):
    """Keep the original shapes. Bound scanline work before expanding a wire specification."""
    if avoid is None:
        return ()
    from screph_input.input_devices.mouse_operations import parse_avoid_areas

    try:
        for spec in avoid if isinstance(avoid, Sequence) else (avoid,):
            if not isinstance(spec, dict):
                continue
            if spec.get("shape") == "circle":
                require(2 * spec["radius"] + 1 <= min(binding.width, binding.height),
                        "execution.outside_source")
            elif spec.get("shape") == "polygon":
                for ring in (spec["points"], *spec.get("holes", ())):
                    for x, y in ring:
                        require(0 <= x <= binding.width and 0 <= y <= binding.height, "execution.outside_source")
        areas = parse_avoid_areas(avoid)
    except (KeyError, TypeError, ValueError, OverflowError):
        raise Refused("execution.invalid_area") from None
    for area in areas:
        check_area(list(area.bounds), binding)
    return areas


def avoid_fields(areas):
    """Transport only canonical frame coordinates, never a raster or device positions."""
    return {"avoid": [area.to_spec() for area in areas]} if areas else {}


def _library(fields, binding):
    """Translate one library call into a physical action. Areas are in frame pixels."""
    require(type(fields) is dict and set(fields) == {"method", "args", "kwargs"}
            and fields["method"] in LIBRARY_METHODS and type(fields["args"]) is list
            and type(fields["kwargs"]) is dict, "window.invalid_library_call")
    method, args, kwargs = fields["method"], list(fields["args"]), dict(fields["kwargs"])
    motion = check_motion(kwargs.pop("motion")) if kwargs.get("motion") is not None else ()
    kwargs.pop("motion", None)
    require(not motion or method in LIBRARY_OPTIONS, "window.invalid_motion")
    options = {k: kwargs.pop(k) for k in LIBRARY_OPTIONS.get(method, ()) if k in kwargs}
    require(all(_option(v) for v in options.values()), "window.invalid_library_call")
    options = tuple(sorted(options.items()))
    if method == "click_area":
        require(len(args) == 1 and set(kwargs) <= {"button", "clicks", "modifiers", "move"}, "window.invalid_click")
        button, clicks = kwargs.get("button", "left"), kwargs.get("clicks", 1)
        modifiers = kwargs.get("modifiers", [])
        require(type(modifiers) is list, "window.invalid_click")
        action = {("left", 1, ()): CLICK, ("right", 1, ()): RIGHT_CLICK, ("left", 2, ()): DOUBLE_CLICK,
                  ("left", 1, ("CTRL",)): CTRL_CLICK}.get((button, clicks, tuple(modifiers)))
        require(action is not None, "window.invalid_click")
        fields = {"area": args[0], **({"move": kwargs["move"]} if "move" in kwargs else {})}
    elif method == "move_to_area":
        require(len(args) == 1 and set(kwargs) <= {"avoid"}, "window.invalid_click")
        action, fields = MOVE, {"area": args[0], **kwargs}
    elif method == "drag_from_to":
        require(len(args) == 2 and set(kwargs) == {"duration"} and _option(kwargs["duration"]),
                "execution.invalid_drag")
        action = DRAG
        fields = {"start": args[0], "end": args[1], "duration_ms": round(kwargs["duration"] * 1000)}
    elif method == "scroll":
        require(len(args) == 1 and set(kwargs) == {"area"}, "window.invalid_scroll")
        action, fields = SCROLL, {"area": kwargs["area"], "ticks": args[0]}
    elif method == "press_key":
        require(len(args) == 1 and not kwargs and not motion and not options, "window.invalid_key")
        action, fields = KEY, {"key": args[0]}
    elif method == "press_hotkey":
        require(2 <= len(args) <= 4 and not kwargs and not motion and not options, "window.invalid_key")
        action, fields = HOTKEY, {"key": args[-1], "modifiers": args[:-1]}
    elif method == "type_text":
        require(len(args) == 1 and not kwargs and not motion and not options, "window.invalid_text")
        action, fields = TEXT, {"text": args[0], "layout": None}
    else:
        require(len(args) == 1 and not kwargs and not motion and not options
                and type(args[0]) is str and len(args[0]) <= 65_536 and "\0" not in args[0],
                "window.invalid_clipboard")
        return WindowAction(CLIPBOARD, text=args[0])
    request = WindowAction.parse(action, fields, binding)
    return WindowAction(**{**{name: getattr(request, name) for name in WindowAction.__slots__},
                           "motion": motion, "options": options})


@dataclass(frozen=True, slots=True, repr=False)
class WindowAction:
    """Validated parameters for a single call. Literal text and keys never go into the journal."""

    action: str
    rectangles: tuple = ()
    move: bool = True
    duration_ms: int | None = None
    key: str | None = None
    modifiers: tuple = ()
    text: str | None = None
    layout: int | None = None
    ticks: int | None = None
    # straightened_motion() arguments and library pacing options, as sorted (name, value) pairs.
    motion: tuple = ()
    options: tuple = ()
    avoid: tuple = ()

    @classmethod
    def parse(cls, action, fields, binding):
        require(action in RESOURCE_ACTIONS and type(fields) is dict, "window.operation_denied")
        if action == LIBRARY_INPUT:
            return _library(fields, binding)
        if action in (*CLICKS, MOVE, DRAG, SCROLL) and "motion" in fields:
            # Optional straightened_motion() profile. Without it the library default applies.
            motion = () if fields["motion"] is None else check_motion(fields["motion"])
            request = cls.parse(action, {k: v for k, v in fields.items() if k != "motion"}, binding)
            return cls(**{**{name: getattr(request, name) for name in cls.__slots__}, "motion": motion})
        if action == FOCUS:
            require(not fields, "window.invalid_focus_arguments")
            return cls(action)
        if action == DRAG:
            require(set(fields) == {"start", "end", "duration_ms"}, "execution.invalid_drag")
            check_duration_ms(fields["duration_ms"])
            rects = tuple(check_area(fields[name], binding) for name in ("start", "end"))
            return cls(action, rects, duration_ms=fields["duration_ms"])
        if action in POINTER:
            if action == MOVE:
                require(set(fields) in ({"area"}, {"area", "avoid"}), "window.invalid_click")
                rect = check_area(fields["area"], binding)
                return cls(action, (rect,), avoid=check_avoid(fields.get("avoid"), binding))
            if action == SCROLL:
                require(set(fields) == {"area", "ticks"}, "window.invalid_scroll")
                check_ticks(fields["ticks"])
            else:
                require(set(fields) == {"area"} or
                        (action in CLICKS and set(fields) == {"area", "move"}), "window.invalid_click")
            rect = check_area(fields["area"], binding)
            move = fields.get("move", True)
            require(type(move) is bool and (move or rect[2:] == (1, 1)), "window.invalid_stationary_point")
            return cls(action, (rect,), move=move, ticks=fields.get("ticks"))
        if action == TEXT:
            require(set(fields) == {"text", "layout"}, "window.invalid_text")
            check_text(fields["text"])
            layout = fields["layout"]
            require(layout is None or number(layout, 1, 2**64 - 1), "window.invalid_layout")
            return cls(action, text=fields["text"], layout=layout)
        require(set(fields) == ({"key", "modifiers"} if action == HOTKEY else {"key"})
                and type(fields.get("modifiers", [])) is list, "window.invalid_key")
        key, mods = fields["key"], tuple(fields.get("modifiers", ()))
        if not (action == KEY and key == "ESC"):
            check_key(action, key, mods)
        return cls(action, key=key, modifiers=mods)

    def points(self, binding):
        return tuple(project_area(list(rect), binding) for rect in self.rectangles)
