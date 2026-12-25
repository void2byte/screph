"""Original Screph SVG storyboards for file, drawing and workspace actions.

Only geometry and timing live here. Production and review controls share the
dispatcher in icon_sequence_motion; pointer handling remains with those controls.
"""

from __future__ import annotations

from math import cos, sin, pi

from . import icon_artwork as art
from .icon_sequence_timing import clamp, ease, excursion, track


ACTION_SEQUENCES = {
    "folder": 1100,
    "open_image": 1200,
    "new_file": 1100,
    "gallery": 1200,
    "add_image": 1100,
    "update_image": 1200,
    "attach": 1000,
    "rectangle": 1100,
    "ellipse": 1100,
    "polygon": 1300,
    "lasso": 1200,
    "line": 1000,
    "text": 1100,
    "panel_left": 1000,
    "panel_right": 1000,
    "layout": 1200,
    "minimap": 1300,
    "compare": 1200,
    "undo": 1050,
    "redo": 1050,
    "magnet": 1200,
}


def _f(value: float) -> str:
    return f"{value:.3f}"


def _group(body: str, *, x=0.0, y=0.0, opacity=1.0) -> str:
    return f'<g transform="translate({_f(x)} {_f(y)})" opacity="{_f(opacity)}">{body}</g>'


def _dot(x: float, y: float, r: float, color: str) -> str:
    return f'<circle cx="{_f(x)}" cy="{_f(y)}" r="{_f(r)}" fill="{color}" stroke="none"/>'


def _draw(d: str, length: float, progress: float, **attrs) -> str:
    if progress <= 0:
        return ""
    return art.path(d, stroke_dasharray=f"{length} {length}",
                    stroke_dashoffset=_f(length * (1-clamp(progress))), **attrs)


def _files(glyph: str, t: float, accent: str, clicked: bool) -> str:
    opening = excursion(t, 260, 420, 300)
    if glyph in {"folder", "open_image"}:
        back = art.path("M3 20V5h7l2 3h9v12Z")
        lift = excursion(t-100, 260, 220, 280)
        card = art.rect(7, 8, 10, 10, 1)
        card += (art.path("M9 15l2-3 4 4") if glyph == "open_image"
                 else art.path("M9 11h6M9 14h4"))
        # The document emerges behind the front flap, then settles back inside.
        card = _group(card, y=-(5 if clicked else 3)*lift, opacity=lift)
        front_y = 8 + 4*opening
        front = art.path(f"M3 20L{_f(3-1.2*opening)} {_f(front_y)}H21L19 20Z")
        return back + card + front
    if glyph == "new_file":
        fold = 5*ease(t/300)
        outline = art.path(f"M5 2H14L{_f(14+fold)} {_f(2+fold)}V22H5Z"
                           f"M14 2V{_f(2+fold)}H{_f(14+fold)}")
        mark = _draw("M8.5 14.5h7", 7, ease((t-220)/180), stroke=accent)
        mark += _draw("M12 11v7", 7, ease((t-380)/180), stroke=accent)
        if clicked:
            mark += _draw("M8 19h8", 8, ease((t-600)/200), stroke=accent)
        return outline + mark
    if glyph == "attach":
        return _group(art.GLYPHS[glyph], opacity=.15) + _draw(
            "M8 12l7-7a4 4 0 0 1 6 6L10 22a6 6 0 0 1-8-8L13 3M6 16l10-10",
            87, ease(t/720), stroke=accent if clicked else "{ink}")
    if glyph == "gallery":
        fan = excursion(t, 280, 340, 300)
        back = art.rect(3, 4, 16, 15)
        face = art.rect(5, 5, 16, 15) + art.circle(9, 9, 1) + art.path("M6 17l4-4 3 2 3-5 4 7")
        return _group(back, x=-fan, y=2*fan) + _group(face, x=fan, y=-2*fan) + _group(
            art.path("M7 18h7", stroke=accent), y=-2*fan, opacity=fan if clicked else 0)
    if glyph == "add_image":
        slide = ease(t/400)
        image = art.rect(3, 3, 15, 15) + art.path("M4 15l5-5 5 5")
        plus = _draw("M18 14v8", 8, ease((t-200)/300), stroke=accent)
        plus += _draw("M14 18h8", 8, ease((t-520)/320), stroke=accent)
        return _group(image, x=-3*(1-slide), opacity=.3+.7*slide) + plus
    if glyph == "update_image":
        scan = track(t, (4, 20, 4), 980)
        sun_x = 8 + 5*excursion(t, 400, 180, 300)
        return (art.rect(3, 4, 18, 16) + art.circle(sun_x, 9, 1.2)
                + art.path("M4 18l5-5 4 3 4-6 4 6")
                + art.path(f"M{_f(scan)} 5V19", stroke=accent, opacity="0.8")
                + art.path("M15 1h7v7M22 1l-6 6", stroke=accent))
    raise KeyError(glyph)


def _drawing(glyph: str, t: float, accent: str, clicked: bool) -> str:
    progress = ease((t-60)/720, "in_out")
    color = accent if clicked else "{ink}"
    if glyph == "text":
        return (_draw("M4 6V3h16v3", 22, ease(t/240))
                + _draw("M12 3v18", 18, ease((t-180)/340))
                + _draw("M8 21h8", 8, ease((t-460)/180))
                + art.path(f"M{_f(5+14*progress)} 9v7", stroke=accent,
                           opacity=_f(excursion(t-200, 180, 300, 200))))
    if glyph == "ellipse":
        angle = -pi/2 + 2*pi*progress
        shape = '<ellipse cx="12" cy="12" rx="9" ry="7" opacity="0.15"/>'
        shape += _draw("M12 5a9 7 0 1 1 0 14a9 7 0 1 1 0-14", 50.5, progress, stroke=color)
        return shape + _dot(12+9*cos(angle), 12+7*sin(angle), 1.3, accent)
    if glyph == "lasso":
        contour = "M17 16c7-2 6-12-5-12C0 4 0 14 9 17c5 2 11 1 10 4-1 2-5 1-4-2l1-3"
        return art.path(contour, opacity="0.15") + _draw(contour, 66, progress, stroke=color)
    points = {
        "rectangle": ((3, 5), (21, 5), (21, 19), (3, 19), (3, 5)),
        "polygon": ((4, 6), (15, 3), (21, 13), (13, 21), (2, 14), (4, 6)),
        "line": ((4, 20), (20, 4)),
    }[glyph]
    guide = "M" + "L".join(f"{x} {y}" for x, y in points)
    body = art.path(guide, opacity="0.16")
    for index, ((x, y), (ex, ey)) in enumerate(zip(points, points[1:])):
        step = clamp(progress*(len(points)-1)-index)
        if step:
            body += art.path(f"M{x} {y}L{_f(x+(ex-x)*step)} {_f(y+(ey-y)*step)}", stroke=color)
            body += _dot(x+(ex-x)*step, y+(ey-y)*step, 1.25, accent)
        body += _dot(x, y, 1.1, accent)
    return body


def _workspace(glyph: str, t: float, accent: str, clicked: bool) -> str:
    amount = excursion(t, 300, 330, 340)
    if glyph in {"panel_left", "panel_right"}:
        left = glyph == "panel_left"
        width = 6 + (5 if clicked else 3)*amount
        split = 3+width if left else 21-width
        dot_x = 3+width/2 if left else 21-width/2
        body = art.rect(3, 3, 18, 18) + art.path(f"M{_f(split)} 3V21")
        for index, y in enumerate((8, 12, 16)):
            length = 2.5*excursion(t-index*80, 220, 260, 260)
            body += art.path(f"M{_f(dot_x-length/2)} {y}h{_f(max(.01, length))}", stroke=accent)
        return body
    if glyph == "layout":
        split = track(t, (12, 8, 16, 12), 1080)
        horizontal = track(t, (12, 16, 8, 12), 1080, delay=80)
        return (art.rect(3, 3, 18, 18) + art.path(f"M{_f(split)} 3V21M{_f(split)} {_f(horizontal)}H21")
                + art.path(f"M5 6H{_f(split-2)}", stroke=accent, opacity=_f(amount)))
    if glyph == "minimap":
        x = track(t, (12, 4, 5, 12), 1120)
        y = track(t, (5, 6, 12, 5), 1120)
        return art.IMAGE + _group(art.rect(0, 0, 8, 7), x=x, y=y)
    if glyph == "compare":
        split = track(t, (12, 6, 18, 12), 1080)
        return (art.rect(3, 4, 18, 16)
                + f'<rect x="3" y="4" width="{_f(split-3)}" height="16" fill="{accent}" fill-opacity="0.18" stroke="none"/>'
                + art.path(f"M{_f(split)} 2V22", stroke=accent)
                + art.path("M7 9l-2 3 2 3M17 9l2 3-2 3"))
    raise KeyError(glyph)


def action_sequence_body(glyph: str, elapsed: float, accent: str, *, clicked: bool) -> str:
    """A bounded multi-stage action with a soft return to the static artwork."""
    duration = ACTION_SEQUENCES[glyph]
    # Click commits the action faster; hover lets the user inspect each stage.
    t = elapsed * (1.22 if clicked else 1.0)
    if glyph in {"folder", "open_image", "new_file", "gallery", "add_image", "update_image", "attach"}:
        body = _files(glyph, t, accent, clicked)
    elif glyph in {"rectangle", "ellipse", "polygon", "lasso", "line", "text"}:
        body = _drawing(glyph, t, accent, clicked)
    elif glyph in {"panel_left", "panel_right", "layout", "minimap", "compare"}:
        body = _workspace(glyph, t, accent, clicked)
    elif glyph in {"undo", "redo"}:
        reverse = glyph == "undo"
        curve = "M3 9h10a7 7 0 0 1 7 7v4" if reverse else "M21 9H11a7 7 0 0 0-7 7v4"
        tip = "M8 4L3 9l5 5" if reverse else "M16 4l5 5-5 5"
        draw = ease(t/600)
        body = art.path(curve, opacity="0.15") + _draw(curve, 30, draw, stroke=accent)
        body += _group(art.path(tip), x=(-2 if reverse else 2)*excursion(t-200, 180, 140, 260))
    elif glyph == "magnet":
        body = art.GLYPHS[glyph]
        for index, x in enumerate((10, 14)):
            pull = ease((t-100-index*120)/500)
            y = 4 + 8*pull
            body += _group(art.rect(0, 0, 1.8, 1.8, .4), x=x-.9, y=y,
                           opacity=1-ease((t-700)/300))
        body += art.path("M10 8h4", stroke=accent, opacity=_f(excursion(t-250, 250, 200, 250)))
    else:
        raise KeyError(glyph)
    blend = ease(elapsed/90) * (1-ease((elapsed-duration+180)/180))
    return _group(art.GLYPHS[glyph], opacity=1-blend) + _group(body, opacity=blend)
