"""Semantic SVG storyboards for the settings-window navigation icons.

These sequences keep the 24x24 icon box fixed and animate the illustrated
operation itself.  They intentionally avoid moving, rotating, or scaling the
complete icon as a single object.
"""

from __future__ import annotations

from math import hypot

from ui_common import icon_artwork as art
from ui_common.icon_sequence_timing import clamp, ease, excursion, track


NAVIGATION_SEQUENCES: dict[str, int] = {
    "account": 1050,
    "support": 1250,
    "monitor": 1300,
    "llm_settings": 600,
    "ai_agent": 1200,
    "detect": 1250,
    "selector": 1150,
    "code": 1200,
    "mic": 600,
    "book": 1350,
    "hotkeys": 1050,
}


def _f(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


def _ease_in_out(value: float) -> float:
    """Evaluate cubic-bezier(.42, 0, .58, 1) by its time coordinate."""

    target = clamp(value)
    low, high = 0.0, 1.0
    for _ in range(16):
        parameter = (low + high) / 2.0
        inverse = 1.0 - parameter
        x = (
            3.0 * inverse * inverse * parameter * .42
            + 3.0 * inverse * parameter * parameter * .58
            + parameter ** 3
        )
        if x < target:
            low = parameter
        else:
            high = parameter
    parameter = (low + high) / 2.0
    inverse = 1.0 - parameter
    return 3.0 * inverse * parameter * parameter + parameter ** 3


def _at(values, progress: float):
    times = (0.0, 0.2, 0.45, 0.7, 1.0)
    progress = clamp(progress)
    for index in range(4):
        if progress <= times[index + 1]:
            local = _ease_in_out(
                (progress - times[index]) / (times[index + 1] - times[index])
            )
            left, right = values[index], values[index + 1]
            if isinstance(left, tuple):
                return tuple(a + (b - a) * local for a, b in zip(left, right))
            return left + (right - left) * local
    return values[-1]


def _draw(d: str, length: float, progress: float, **attributes: object) -> str:
    progress = clamp(progress)
    attributes.setdefault("stroke_dasharray", f"{_f(length)} {_f(length)}")
    attributes.setdefault("stroke_dashoffset", _f(length * (1.0 - progress)))
    return art.path(d, **attributes)


def _circle(
    x: float,
    y: float,
    radius: float,
    *,
    fill: str = "none",
    opacity: float = 1.0,
    stroke: str | None = None,
) -> str:
    stroke_attr = "" if stroke is None else f' stroke="{stroke}"'
    return (
        f'<circle cx="{_f(x)}" cy="{_f(y)}" r="{_f(max(0.0, radius))}" '
        f'fill="{fill}" opacity="{_f(clamp(opacity))}"{stroke_attr}/>'
    )


def _rect(
    x: float,
    y: float,
    width: float,
    height: float,
    radius: float = 1.5,
    *,
    opacity: float = 1.0,
    stroke: str | None = None,
    fill: str = "none",
) -> str:
    stroke_attr = "" if stroke is None else f' stroke="{stroke}"'
    return (
        f'<rect x="{_f(x)}" y="{_f(y)}" width="{_f(max(0.0, width))}" '
        f'height="{_f(max(0.0, height))}" rx="{_f(radius)}" fill="{fill}" '
        f'opacity="{_f(clamp(opacity))}"{stroke_attr}/>'
    )


def _account(t: float, clicked: bool) -> str:
    shoulders = ease((t - 80) / 360, "out")
    face = ease((t - 280) / 220, "out") * (1.0 - ease((t - 820) / 180, "in"))
    badge = ease((t - 430) / 220, "out") * (1.0 - ease((t - 900) / 150, "in"))
    blink = excursion(t, 470, 95, 485)
    eye_height = max(0.04, 0.9 * (1.0 - blink))
    body = art.circle(12, 7, 4)
    body += _draw("M4 21v-2a8 8 0 0 1 16 0v2", 27, shoulders)
    body += art.path(
        f"M{_f(10.35)} 7h.01M{_f(13.65)} 7h.01",
        stroke="{accent}",
        stroke_width=_f(eye_height * 2.0),
        opacity=_f(face),
    )
    badge_radius = (1.35 if clicked else 1.1) * badge
    body += _circle(18.2, 5.0, badge_radius, fill="{accent}", opacity=badge)
    if clicked:
        body += _draw("M17.5 5l.5.6 1.1-1.4", 2.2, badge, stroke="{ink}", stroke_width="1.1")
    return body


def _support(t: float, clicked: bool) -> str:
    crown = ease(t / 330, "out")
    cups = ease((t - 180) / 260, "out")
    boom = ease((t - 390) / 300, "out")
    signal = excursion(t, 660, 220, 260)
    body = _draw("M4 13v-1a8 8 0 0 1 16 0v1", 30, crown)
    body += _rect(3, 12, 4, 7, 2, opacity=cups)
    body += _rect(17, 12, 4, 7, 2, opacity=cups)
    body += _draw("M17 19c0 2-2 3-5 3h-1", 10, boom)
    body += _circle(10, 22, 0.85 + 0.25 * signal, fill="{accent}", opacity=boom)
    wave_reach = 1.0 + (1.5 if clicked else 1.0) * signal
    body += art.path(
        f"M{_f(8.7-wave_reach)} {_f(20.7-wave_reach*.45)}"
        f"Q{_f(7.1-wave_reach)} 22 {_f(8.7-wave_reach)} {_f(23.3+wave_reach*.15)}",
        stroke="{accent}",
        opacity=_f(signal),
    )
    return body


def _monitor(t: float, clicked: bool) -> str:
    window_open = ease((t - 80) / 260, "out")
    minimize = ease((t - 410) / 430, "in_out")
    settle = 1.0 - ease((t - 980) / 230, "in")
    amount = minimize * settle
    card_x = track(amount, (6.0, 14.7), 1.0)
    card_y = track(amount, (6.0, 13.2), 1.0)
    card_w = track(amount, (12.0, 2.3), 1.0)
    card_h = track(amount, (6.5, 1.6), 1.0)
    tray_flash = excursion(t, 760, 180, 290)
    body = art.rect(3, 3, 18, 14, 2) + art.path("M12 17v4M8 21h8")
    body += _rect(card_x, card_y, card_w, card_h, 1.0, opacity=window_open * settle, stroke="{accent}")
    body += art.path(
        f"M{_f(card_x+2)} {_f(card_y+2)}H{_f(card_x+max(2.1, card_w-2))}",
        stroke="{accent}",
        opacity=_f(window_open * (1.0 - amount)),
    )
    body += _circle(18.1, 14.1, (1.0 + (0.45 if clicked else 0.25) * tray_flash) * amount,
                    fill="{accent}", opacity=amount)
    return body


def _llm_settings(t: float, clicked: bool) -> str:
    progress = clamp(t / (760.0 if clicked else 600.0))
    inputs = _at((1, 0, .5, 1, 1) if clicked else (1, .25, .65, 1, 1), progress)
    output = _at((1, 0, 0, 1, 1) if clicked else (1, 0, .6, 1, 1), progress)
    fill = _at((0, .3, 1, .4, 0) if clicked else (0, .2, .8, .3, 0), progress)
    centers = _at(
        ((17, 19, 16), (17, 19, 16), (19, 16, 18), (16, 18, 19), (17, 19, 16))
        if clicked else
        ((17, 19, 16), (17, 19, 16), (19, 19, 16), (18, 16.5, 17.5), (17, 19, 16)),
        progress,
    )
    diagonal = hypot(5, 5)
    body = _draw("M4 7L9 12", diagonal, inputs) + _draw(
        "M4 17L9 12", diagonal, inputs
    )
    body += art.path("M4 7V17") + _draw("M9 12H13", 4, output)
    body += _circle(4, 7, 1.4) + _circle(4, 17, 1.4)
    body += _circle(9, 12, 1.6, fill="{ink}", opacity=fill, stroke="none")
    body += _circle(9, 12, 1.6)
    body += art.path("M14 7H21M14 12H21M14 17H21")
    body += "".join(_circle(x, y, 1.5) for x, y in zip(centers, (7, 12, 17)))
    return body


def _ai_agent(t: float, clicked: bool) -> str:
    wake = ease(t / 250, "out")
    blink = excursion(t, 300, 90, 650)
    talk = excursion(t, 470, 330, 250)
    spark = ease((t - 520) / 260, "out") * (1.0 - ease((t - 970) / 170, "in"))
    eye_height = max(0.05, 1.0 - 0.92 * blink)
    body = art.rect(4, 7, 16, 12, 3) + _draw("M12 7V4M9 4h6", 9, wake)
    body += art.path("M8 12h.01M16 12h.01", stroke_width=_f(2.0 * eye_height))
    mouth_width = 2.0 + 2.0 * talk
    body += art.path(
        f"M{_f(12-mouth_width)} 16Q12 {_f(16+(1.5 if clicked else 0.9)*talk)} {_f(12+mouth_width)} 16",
        stroke="{accent}" if talk > 0.05 else "{ink}",
    )
    body += _draw("M20 2v4M18 4h4", 8, spark, stroke="{accent}")
    return body


def _detect(t: float, clicked: bool) -> str:
    corners = ease(t / 260, "out")
    scan = track(t, (8.0, 16.0, 8.0), 720, delay=180, times=(0.0, 0.58, 1.0))
    box = ease((t - 420) / 300, "out") * (1.0 - ease((t - 980) / 180, "in"))
    lock = excursion(t, 650, 180, 350)
    body = _draw("M3 8V3h5M16 3h5v5M3 16v5h5M16 21h5v-5", 40, corners)
    body += art.path(f"M5 {_f(scan)}H19", stroke="{accent}", opacity=_f(0.3 + 0.7 * box))
    inset = 1.4 * (1.0 - box)
    body += _rect(8 + inset, 8 + inset, 8 - 2 * inset, 8 - 2 * inset, 1.2,
                  opacity=box, stroke="{accent}" if box > 0.05 else None)
    body += _circle(12, 12, (0.75 + (0.5 if clicked else 0.25) * lock) * box,
                    fill="{accent}", opacity=box)
    return body


def _selector(t: float, clicked: bool) -> str:
    corners = ease(t / 260, "out")
    vertical = ease((t - 210) / 260, "out")
    horizontal = ease((t - 350) / 260, "out")
    select = excursion(t, 600, 170, 300)
    body = _draw("M3 8V3h5M16 3h5v5M3 16v5h5M16 21h5v-5", 40, corners)
    body += _draw("M12 7v10", 10, vertical, stroke="{accent}" if vertical < 1 else "{ink}")
    body += _draw("M7 12h10", 10, horizontal, stroke="{accent}" if horizontal < 1 else "{ink}")
    radius = (2.3 if clicked else 1.6) * select
    body += _circle(12, 12, radius, fill="none", opacity=select, stroke="{accent}")
    body += _circle(12, 12, 0.7 * select, fill="{accent}", opacity=select)
    return body


def _code(t: float, clicked: bool) -> str:
    left = ease((t - 120) / 280, "out")
    right = ease((t - 330) / 280, "out")
    caret = excursion(t, 570, 220, 330)
    line = ease((t - 590) / 310, "out") * (1.0 - ease((t - 1030) / 130, "in"))
    body = art.rect(2, 3, 20, 18, 2) + art.path("M2 7h20")
    body += _draw("M9 11l-3 3 3 3", 9, left)
    body += _draw("M15 11l3 3-3 3", 9, right)
    body += art.path(
        f"M12 {_f(11.5-caret*.5)}V{_f(16.5+caret*.5)}",
        stroke="{accent}",
        opacity=_f(caret),
        stroke_width="1.5" if clicked else "1.2",
    )
    body += _draw("M7 19h10", 10, line, stroke="{accent}", opacity=_f(line))
    return body


def _mic(t: float, clicked: bool) -> str:
    """Adapt pqoqubbw/icons Mic + AudioLines into one finite 24 px cycle."""

    progress = clamp(t / (760.0 if clicked else 600.0))
    dy = _at(
        (0, -1.8, 0, -1.2, 0) if clicked else (0, -1.2, 0, -.8, 0),
        progress,
    )
    outer = _at(
        (6.05, 1.65, 6.05, 1.65, 6.05)
        if clicked else (4.95, 1.35, 4.95, 1.35, 4.95),
        progress,
    )
    inner = _at(
        (2.38, 3.74, 2.38, 3.74, 2.38)
        if clicked else (2.1, 3.3, 2.1, 3.3, 2.1),
        progress,
    )
    alpha = _at((0, .85, 1, .85, 0), progress)
    body = _rect(9, 3 + dy, 6, 11, 3)
    body += art.path("M6 10v1a6 6 0 0 0 12 0v-1M12 17v4M9 21h6")
    for x in (4, 20):
        body += art.path(
            f"M{x} {_f(7-outer/2)}V{_f(7+outer/2)}", opacity=_f(alpha)
        )
    for x in (6.5, 17.5):
        body += art.path(
            f"M{x} {_f(6-inner/2)}V{_f(6+inner/2)}", opacity=_f(alpha)
        )
    return body


def _book(t: float, clicked: bool) -> str:
    open_progress = ease(t / 300, "out")
    flip = track(t, (0.0, 1.0, 0.0), 780, delay=270, times=(0.0, 0.55, 1.0))
    ink_progress = ease((t - 470) / 360, "out") * (1.0 - ease((t - 1120) / 160, "in"))
    body = _draw(
        "M12 5C9 3 5 3 2 4v16c3-1 7-1 10 1M12 5C15 3 19 3 22 4v16c-3-1-7-1-10 1M12 5v16",
        88,
        open_progress,
    )
    page_travel = 8.5 if clicked else 7.0
    page_x = 12.0 - page_travel * flip
    body += art.path(
        f"M12 5C{_f(16-page_travel*flip)} 4 {_f(19-(page_travel+3)*flip)} 4 "
        f"{_f(21-(page_travel+7)*flip)} 5V19"
        f"C{_f(18-(page_travel+1)*flip)} 18 {_f(15-(page_travel-2)*flip)} 19 {_f(page_x)} 21",
        stroke="{accent}",
        opacity=_f(0.25 + 0.75 * flip),
    )
    body += _draw("M15 9h4M15 12h3M15 15h4", 12, ink_progress,
                  stroke="{ink}", opacity=_f(ink_progress))
    return body


def _hotkeys(t: float, clicked: bool) -> str:
    """Press individual keycaps on hover, a complete chord on click."""
    body = art.rect(2, 5, 20, 14, 2) + art.path("M7 16h10")
    for index, x in enumerate((4, 10, 16)):
        delay = 100 if clicked else 80 + index * 180
        press = track(t, (0.0, 1.0, 1.0, 0.0), 480, delay=delay,
                      times=(0.0, .25, .55, 1.0))
        y = 8 + (1.1 if clicked else .8) * press
        body += _rect(x, y, 4, 4, .7)
        body += _rect(x, y, 4, 4, .7, fill="{ink}", opacity=.35 * press)
    return body


def navigation_sequence_body(glyph: str, elapsed_ms: float, *, clicked: bool = False) -> str:
    """Return the animated SVG body for a main-navigation glyph."""

    if glyph not in NAVIGATION_SEQUENCES:
        raise KeyError(glyph)
    implementations = {
        "account": _account,
        "support": _support,
        "monitor": _monitor,
        "llm_settings": _llm_settings,
        "ai_agent": _ai_agent,
        "detect": _detect,
        "selector": _selector,
        "code": _code,
        "mic": _mic,
        "book": _book,
        "hotkeys": _hotkeys,
    }
    return implementations[glyph](max(0.0, float(elapsed_ms)), clicked)


__all__ = ["NAVIGATION_SEQUENCES", "navigation_sequence_body"]
