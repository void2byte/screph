"""Original Screph storyboards for the compact 16-unit controls.

Each storyboard shows what the control does: a frame mark reaches the end bar,
a chevron steps one frame, interval brackets move apart. Only geometry and
timing live here; icon_sequence_motion dispatches, the controls own the pointer.
"""

from __future__ import annotations

from . import icon_artwork as art
from .compact_icon_artwork import COMPACT_GLYPHS
from .icon_sequence_timing import clamp, ease, excursion, track


COMPACT_SEQUENCES = {
    "compact-record": 900,
    "compact-record-pause": 600,
    "compact-record-resume": 600,
    "compact-record-stop": 600,
    "compact-first-frame": 640,
    "compact-last-frame": 640,
    "compact-frame-prev": 520,
    "compact-frame-next": 520,
    "compact-play": 560,
    "compact-pause": 560,
    "compact-stop": 520,
    "compact-speed": 820,
    "compact-frames-all": 860,
    "compact-eye-off": 700,
    "compact-marker-prev": 640,
    "compact-marker-next": 640,
    "compact-cursor": 820,
    "compact-hand": 820,
    "compact-frame-add": 760,
    "compact-intervals": 720,
    "compact-zoom-in": 620,
    "compact-zoom-out": 620,
    "compact-fit": 720,
    "compact-markup-crop": 780,
    "compact-settings": 900,
    "compact-clip-groups": 900,
    "compact-trash": 680,
    "compact-storage": 820,
}


def _f(value: float) -> str:
    return f"{value:.3f}"


def _group(body: str, *, x=0.0, y=0.0, angle=0.0, scale=1.0,
           cx=8.0, cy=8.0, opacity=1.0) -> str:
    return (
        f'<g opacity="{_f(opacity)}" transform="translate({_f(x)} {_f(y)}) '
        f'translate({_f(cx)} {_f(cy)}) rotate({_f(angle)}) scale({_f(scale)}) '
        f'translate({_f(-cx)} {_f(-cy)})">{body}</g>'
    )


def _draw(d: str, length: float, progress: float, **attrs) -> str:
    if progress <= 0:
        return ""
    return art.path(d, stroke_dasharray=f"{length} {length}",
                    stroke_dashoffset=_f(length * (1-clamp(progress))), **attrs)


def _fill(x: float, y: float, width: float, height: float, color: str, opacity: float) -> str:
    return (f'<rect x="{_f(x)}" y="{_f(y)}" width="{_f(width)}" height="{_f(height)}" '
            f'fill="{color}" fill-opacity="{_f(opacity)}" stroke="none"/>')


def _circle(x: float, y: float, r: float, **attrs) -> str:
    extra = " ".join(f'{key.replace("_", "-")}="{value}"' for key, value in attrs.items())
    return f'<circle cx="{_f(x)}" cy="{_f(y)}" r="{_f(r)}" {extra}/>'


def _transport(glyph: str, t: float, accent: str, clicked: bool) -> str:
    mark = accent if clicked else "{ink}"
    if glyph in {"compact-first-frame", "compact-last-frame"}:
        # The frame mark backs off, reaches the end bar, and the bar answers.
        side = -1 if glyph == "compact-first-frame" else 1
        travel = side * track(t, (0, -2.4, 1.7, 0), 620, times=(0, .28, .64, 1))
        contact = excursion(t-330, 90, 110, 190)
        bar_x = 3.5 if side < 0 else 12.5
        triangle = "M12.5 3.2 6 8l6.5 4.8z" if side < 0 else "m3.5 3.2 6.5 4.8-6.5 4.8z"
        return (art.path(f"M{bar_x} 3v10") + art.path(f"M{bar_x} 3v10", stroke=accent,
                                                     opacity=_f(contact))
                + _group(art.path(triangle, stroke=mark), x=travel))
    if glyph in {"compact-frame-prev", "compact-frame-next"}:
        # One hop of one frame; the place it left stays visible for a moment.
        side = -1 if glyph == "compact-frame-prev" else 1
        chevron = "m10 3.5-4.5 4.5 4.5 4.5" if side < 0 else "m6 3.5 4.5 4.5-4.5 4.5"
        hop = side * track(t, (0, 2.6, 0), 480, times=(0, .42, 1))
        trace = excursion(t-60, 120, 100, 220)
        return (_group(art.path(chevron), x=-side*2.4, opacity=.32*trace)
                + _group(art.path(chevron, stroke=mark), x=hop))
    if glyph == "compact-play":
        return _group(art.path("m5 2.5 8 5.5-8 5.5z", stroke=mark),
                      x=track(t, (0, -1, 2, 0), 500, times=(0, .2, .5, 1)))
    if glyph == "compact-pause":
        return (_group(art.path("M5 3v10", stroke_width="2", stroke=mark),
                       y=track(t, (0, 1.4, 0, 0), 500, times=(0, .25, .55, 1)))
                + _group(art.path("M11 3v10", stroke_width="2", stroke=mark),
                         y=track(t, (0, 0, 1.4, 0), 500, times=(0, .25, .55, 1))))
    if glyph == "compact-stop":
        squeeze = excursion(t, 150, 90, 220)
        return _group(f'<rect x="3.5" y="3.5" width="9" height="9" rx=".5" stroke="{mark}"/>',
                      scale=1-.22*squeeze)
    if glyph == "compact-speed":
        # The needle falls to slow, sweeps past the mark and settles.
        swing = track(t, (0, -96, 20, 0), 760, times=(0, .36, .76, 1))
        return (art.path("M2 11.500a6 6 0 1 1 12 0")
                + _group(art.path("M8 11.500l3.200-4.300", stroke=mark), angle=swing, cx=8, cy=11.5)
                + _circle(8, 11.5, 1, fill="{ink}", stroke="none"))
    ring = 6 if glyph != "compact-record" else 5
    body = _circle(8, 8, ring)
    if glyph == "compact-record":
        # A recording signal: the dot beats and a ring leaves it.
        wave = clamp((t-80)/620)
        beat = excursion(t, 150, 110, 260) + excursion(t-470, 130, 80, 220)
        body += _circle(8, 8, 5 + 2.3*wave, stroke=accent, opacity=_f(.9*(1-wave)) if wave else "0")
        return body + _circle(8, 8, 2 + .9*clamp(beat), fill=mark, stroke="none")
    if glyph == "compact-record-stop":
        squeeze = excursion(t, 160, 100, 240)
        return body + _group(f'<rect x="5.5" y="5.5" width="5" height="5" rx=".5" stroke="{mark}"/>',
                             scale=1-.3*squeeze)
    if glyph == "compact-record-pause":
        return (body
                + _group(art.path("M6.5 5.5v5", stroke=mark),
                         y=track(t, (0, .9, 0, 0), 540, times=(0, .25, .55, 1)))
                + _group(art.path("M9.5 5.5v5", stroke=mark),
                         y=track(t, (0, 0, .9, 0), 540, times=(0, .25, .55, 1))))
    if glyph == "compact-record-resume":
        return body + _group(art.path("m6.5 5 4 3-4 3z", stroke=mark),
                             x=track(t, (0, -.6, 1.2, 0), 540, times=(0, .2, .5, 1)))
    raise KeyError(glyph)


def _frames(glyph: str, t: float, accent: str, clicked: bool) -> str:
    mark = accent if clicked else "{ink}"
    if glyph == "compact-frames-all":
        # Every cell of the strip lights up in turn: no frame stays hidden.
        body = ""
        for index, (x, width) in enumerate(((1.5, 4.3), (5.8, 4.4), (10.2, 4.3))):
            body += _fill(x, 4, width, 8, accent, .6*excursion(t-index*130, 150, 200, 240))
        return (body + '<rect x="1.500" y="4" width="13" height="8" rx=".5"/>'
                + art.path("M5.800 4v8M10.200 4v8"))
    if glyph == "compact-eye-off":
        eye = ("M6.700 3.700A6.600 6.600 0 0 1 8 3.500C12.500 3.500 15 8 15 8a11.500 11.500 0 0 1"
               "-2.100 2.600M10.600 12a6.300 6.300 0 0 1-2.600.500C3.500 12.500 1 8 1 8a11.400 11.400"
               " 0 0 1 3.100-3.300")
        return art.path(eye) + _draw("M2 2l12 12", 17, ease(t/640, "out"), stroke=mark)
    if glyph in {"compact-marker-prev", "compact-marker-next"}:
        # The chevron points the way, then the marker takes the step.
        side = -1 if glyph == "compact-marker-prev" else 1
        chevron = "m5 4.5-3.500 3.500 3.500 3.500" if side < 0 else "m11 4.500 3.500 3.500-3.500 3.500"
        diamond = "M11 4.500 14.500 8 11 11.500 7.500 8z" if side < 0 else "M5 4.500 8.500 8 5 11.500 1.500 8z"
        nudge = side * track(t, (0, 1.1, 0), 300)
        hop = side * track(t, (0, 2, 0), 420, delay=160, times=(0, .45, 1))
        glow = excursion(t-220, 120, 140, 200)
        return (_group(art.path(chevron), x=nudge)
                + _group(art.path(diamond, stroke=mark, fill=accent, fill_opacity=_f(.55*glow)), x=hop))
    if glyph == "compact-cursor":
        # The pointer drags along the strip and leaves a selected interval.
        drag = track(t, (0, -1.6, 2.2, 0), 760, times=(0, .22, .7, 1))
        return (_draw("M2 15h12", 12, ease((t-150)/420), stroke=accent)
                + _group(art.path("m3 1.5 9 8-5 .5-2.5 4zM7.5 10l2 4", stroke=mark), x=drag))
    if glyph == "compact-hand":
        pan = track(t, (0, -1.7, 1.7, 0), 760, times=(0, .3, .7, 1))
        hand = ("M4.5 8.5V4a1 1 0 0 1 2 0v3-4.5a1 1 0 0 1 2 0V7 3.5a1 1 0 0 1 2 0V7 5a1 1 0 0 1"
                " 2 0v5c0 2.5-1.5 4.5-4 4.5h-1c-1.5 0-2.5-.8-3.5-2L2 9.5a1.2 1.2 0 0 1 1.5-1.7z")
        return _group(art.path(hand, stroke=mark), x=pan, scale=.94 if clicked else 1)
    if glyph == "compact-frame-add":
        frame = "M7 13H2V2.5h12V7M2 5h12M5 2.5V5M11 2.5V5M2 10.5h4"
        return (art.path(frame) + _draw("M11 8v6", 6, ease((t-80)/220), stroke=accent)
                + _draw("M8 11h6", 6, ease((t-260)/220), stroke=accent))
    if glyph == "compact-intervals":
        # The brackets move apart and the interval between them grows.
        spread = 1.3*excursion(t, 220, 170, 260)
        return (_group(art.path("M5 3H3v10h2"), x=-spread)
                + _group(art.path("M11 3h2v10h-2"), x=spread)
                + f'<rect x="{_f(6-spread)}" y="6.200" width="{_f(4+2*spread)}" height="3.600" '
                  f'rx=".4" fill="{mark}" stroke="none"/>')
    raise KeyError(glyph)


def _view(glyph: str, t: float, accent: str, clicked: bool) -> str:
    mark = accent if clicked else "{ink}"
    amount = excursion(t, 230, 150, 260)
    if glyph in {"compact-zoom-in", "compact-zoom-out"}:
        grow = glyph == "compact-zoom-in"
        sign = "M6.5 4v5M4 6.5h5" if grow else "M4 6.5h5"
        lens = _circle(6.5, 6.5, 4.5) + art.path(sign, stroke=accent)
        return (_group(lens, scale=1+(.16 if grow else -.16)*amount, cx=6.5, cy=6.5)
                + art.path("M10 10l4 4", stroke=mark))
    if glyph == "compact-fit":
        # The corners close in on the content they frame.
        return (_group(art.path("M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4", stroke=mark),
                       scale=1-.2*amount)
                + art.path("M5.5 5.5h5v5h-5z"))
    if glyph == "compact-markup-crop":
        marks = _group(art.path("M4 1.5v10.5h10.5M1.5 4h10.5v10.5", stroke=mark), scale=1-.15*amount)
        return marks + (f'<rect x="6.4" y="6.4" width="3.2" height="3.2" stroke="{accent}" '
                        f'fill="{accent}" fill-opacity="{_f(.5*amount)}"/>')
    if glyph == "compact-settings":
        # Each knob slides along its own line and returns.
        body = ""
        for index, (y, start, target) in enumerate(((4, 6.5, 10), (8, 10.5, 6), (12, 5.5, 9.5))):
            x = start + (target-start)*excursion(t-index*90, 240, 160, 280)
            body += art.path(f"M2 {y}H{_f(max(2.01, x-1.5))}M{_f(min(13.99, x+1.5))} {y}H14")
            body += _circle(x, y, 1.5, stroke=mark)
        return body
    if glyph == "compact-clip-groups":
        # The section opens downwards: connector first, then its clips.
        body = '<rect x="5.500" y="1.500" width="5" height="3.500" rx=".5"/>'
        body += _draw("M8 5v3M3.500 11V8h9v3", 18, ease((t-60)/330), stroke=mark)
        for index, x in enumerate((1.5, 10.5)):
            shown = ease((t-360-index*130)/240, "out")
            body += _group(f'<rect x="{_f(x)}" y="11" width="4" height="3.500" rx=".5"/>',
                           y=-1.2*(1-shown), opacity=shown)
        return body
    if glyph == "compact-trash":
        lift = excursion(t, 220, 170, 250)
        lid = _group(art.path("M2 4h12M6 4V2h4v2", stroke=mark), y=-.9*lift, angle=-11*lift, cx=2, cy=4)
        return lid + art.path("M3.5 4l.8 10h7.4l.8-10M6.5 6.5v5M9.5 6.5v5")
    if glyph == "compact-storage":
        # The top layer lifts off the stack; the level below shows through.
        lift = excursion(t, 240, 170, 280)
        top = _group('<ellipse cx="8" cy="4" rx="5.500" ry="2"/>', y=-1.5*lift)
        return (top + art.path("M2.500 4v8c0 1.100 2.500 2 5.500 2s5.500-.900 5.500-2V4")
                + art.path("M2.500 8c0 1.100 2.500 2 5.500 2s5.500-.900 5.500-2",
                           stroke=accent if lift > .05 else "{ink}"))
    raise KeyError(glyph)


_TRANSPORT = {
    "compact-record", "compact-record-pause", "compact-record-resume", "compact-record-stop",
    "compact-first-frame", "compact-last-frame", "compact-frame-prev", "compact-frame-next",
    "compact-play", "compact-pause", "compact-stop", "compact-speed",
}
_FRAMES = {
    "compact-frames-all", "compact-eye-off", "compact-marker-prev", "compact-marker-next",
    "compact-cursor", "compact-hand", "compact-frame-add", "compact-intervals",
}


def compact_sequence_body(glyph: str, elapsed: float, accent: str, *, clicked: bool) -> str:
    """One frame of a finite storyboard that fades back into the static artwork."""
    duration = COMPACT_SEQUENCES[glyph]
    # A click commits the action faster and in the accent ink; hover explains it.
    t = elapsed * (1.2 if clicked else 1.0)
    if glyph in _TRANSPORT:
        body = _transport(glyph, t, accent, clicked)
    elif glyph in _FRAMES:
        body = _frames(glyph, t, accent, clicked)
    else:
        body = _view(glyph, t, accent, clicked)
    blend = ease(elapsed/80) * (1-ease((elapsed-duration+160)/160))
    moving = f'<g transform="scale(1.5)" stroke-width="1.2">{body}</g>'
    return (f'<g opacity="{_f(1-blend)}">{COMPACT_GLYPHS[glyph]}</g>'
            f'<g opacity="{_f(blend)}">{moving}</g>')
