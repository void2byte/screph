"""Finite SVG sequences shared by production controls and the review tool.

Animation tracks: pqoqubbw/icons (MIT), itshover/itshover (Apache-2.0).
Modified to animate existing Screph SVG geometry in Qt without React.
See third_party_notices/icon_motion for pinned sources, licenses and modifications.
Original Screph action storyboards live in icon_action_sequences.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import hypot

from ui_common import icon_artwork as art
from ui_common.compact_icon_sequences import COMPACT_SEQUENCES, compact_sequence_body
from ui_common.icon_action_sequences import ACTION_SEQUENCES, action_sequence_body
from ui_common.icon_navigation_sequences import (
    NAVIGATION_SEQUENCES,
    navigation_sequence_body,
)
from ui_common.icon_sequence_timing import clamp, ease, excursion, spring, track
from ui_common.icon_structural_motion import STRUCTURAL_MOTION, structural_svg_bytes


@dataclass(frozen=True, slots=True)
class SequenceSpec:
    duration_ms: int
    repository: str = ""
    source_file: str = ""
    click_duration_ms: int | None = None

    def duration_for(self, clicked: bool) -> int:
        if clicked and self.click_duration_ms is not None:
            return self.click_duration_ms
        return self.duration_ms

    @property
    def source_label(self) -> str:
        if not self.repository:
            return "Screph"
        return f"{self.repository} · {self.source_file.removeprefix('icons/')}"


def _lucide(file: str, duration: int) -> SequenceSpec:
    return SequenceSpec(duration, "pqoqubbw/icons", f"icons/{file}.tsx")


def _hover(file: str, duration: int) -> SequenceSpec:
    return SequenceSpec(duration, "itshover/itshover", f"icons/{file}-icon.tsx")


SOURCED_SEQUENCES = {
    "training": _hover("brain-circuit", 1800),
    "dependencies": _lucide("workflow", 1050),
    "hierarchy": _lucide("workflow", 1050),
    "eye": _lucide("eye", 400),
    "vision": _lucide("eye", 400),
    "keyboard": _lucide("keyboard", 1450),
    "copy": _lucide("copy", 1150),
    "sliders": _lucide("sliders-horizontal", 1250),
    "bell": _lucide("bell", 500),
    "question": _lucide("circle-help", 500),
    "check": _lucide("check", 400),
    "voice_settings": _lucide("audio-lines", 1600),
    "log": _lucide("scan-text", 750),
    "grid": _lucide("layout-grid", 1100),
    "play": _lucide("play", 500),
    "pause": _lucide("pause", 500),
    "timer": _lucide("timer", 1000),
    "wait": _lucide("hourglass", 1000),
    "edit": _lucide("pen-tool", 1100),
    "trash": _hover("trash", 650),
    "settings": _hover("gear", 1100),
    "lock": _hover("lock", 700),
    "unlock": _hover("lock", 700),
    "send": _hover("send", 600),
    "export": _hover("download", 1400),
    "save": _hover("save", 500),
    "volume": _hover("volume-2", 900),
    "broadcast": _hover("wifi", 1050),
    "fit": _hover("focus", 700),
    "magnifier": _hover("magnifier", 1000),
    "link": _hover("link", 700),
    "unlink": _hover("unlink", 800),
    "refresh": _hover("refresh", 800),
}


def sequence_spec(glyph: str) -> SequenceSpec | None:
    if glyph in ACTION_SEQUENCES:
        return SequenceSpec(ACTION_SEQUENCES[glyph])
    if glyph in COMPACT_SEQUENCES:
        return SequenceSpec(COMPACT_SEQUENCES[glyph])
    if glyph in NAVIGATION_SEQUENCES:
        if glyph == "mic":
            return SequenceSpec(
                NAVIGATION_SEQUENCES[glyph],
                "pqoqubbw/icons",
                "icons/mic.tsx + icons/audio-lines.tsx",
                760,
            )
        if glyph == "llm_settings":
            return SequenceSpec(NAVIGATION_SEQUENCES[glyph], click_duration_ms=760)
        return SequenceSpec(NAVIGATION_SEQUENCES[glyph])
    if glyph in SOURCED_SEQUENCES:
        spec = SOURCED_SEQUENCES[glyph]
        try:
            _parts(glyph, 1.0, "#202020", "#1877d2", False)
        except (NameError, KeyError):
            return SequenceSpec(spec.duration_ms)
        return spec
    if glyph in STRUCTURAL_MOTION:
        return SequenceSpec(850)
    return None


def _f(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


def _group(body: str, *, x=0.0, y=0.0, angle=0.0, sx=1.0, sy=None,
           cx=12, cy=12, opacity=1.0) -> str:
    sy = sx if sy is None else sy
    return (
        f'<g opacity="{_f(opacity)}" transform="translate({_f(x)} {_f(y)}) '
        f'translate({_f(cx)} {_f(cy)}) rotate({_f(angle)}) scale({_f(sx)} {_f(sy)}) '
        f'translate({_f(-cx)} {_f(-cy)})">{body}</g>'
    )


def _draw(d: str, length: float, progress: float, **attributes) -> str:
    p = clamp(progress)
    if p <= 0:
        return ""
    return art.path(d, stroke_dasharray=f"{_f(length)} {_f(length)}",
                    stroke_dashoffset=_f(length*(1-p)), **attributes)


def _pulse(t: float, duration: float, delay=0.0) -> float:
    return track(t, (0, 1, 0), duration, delay=delay)



def _training(t: float, ink: str, accent: str) -> str:
    edges = ((5, 6.5, 10.2, 5.3), (5, 7.5, 10.2, 16.7),
             (5, 16.5, 10.2, 7.3), (5, 17.5, 10.2, 18.7),
             (13.8, 5.8, 19.2, 10.8), (13.8, 18.2, 19.2, 13.2))
    body = ""
    for index, (x, y, end_x, end_y) in enumerate(edges):
        d = f"M{x} {y}L{end_x} {end_y}"
        length = hypot(end_x-x, end_y-y)
        body += art.path(d, opacity="0.2")
        body += _draw(d, length, ease(t/600, "out"))
        phase = clamp((t-(100 if index < 4 else 420))/550)
        if 0 < phase < 1:
            body += art.circle(x+(end_x-x)*phase, y+(end_y-y)*phase, .8).replace(
                "/>", f' fill="{accent}" stroke="none"/>'
            )
    for index, (x, y) in enumerate(((3, 7), (3, 17), (12, 5), (12, 19), (21, 12))):
        pulse = _pulse(t, 800, 200+index*150)
        node = art.circle(x, y, 1.65*(1+.5*pulse))
        body += node.replace("/>", f' fill="{accent if pulse > .25 else ink}" '
                             f'opacity="{_f(.5+.5*pulse)}" stroke="none"/>')
    return body


def _workflow(glyph: str, t: float) -> str:
    if glyph == "dependencies":
        parts = ((art.rect(7, 3, 10, 8, 2)+art.path("M10 7h4"), 36, 0),
                 (art.path("M12 11v3M5 14h14M5 14v3M19 14v3"), 24, 300),
                 (art.rect(2, 17, 6, 4, 1), 20, 430),
                 (art.rect(16, 17, 6, 4, 1), 20, 540))
    else:
        parts = ((art.rect(9, 2, 6, 6), 24, 0),
                 (art.path("M12 8v5M5 16v-3h14v3"), 24, 300),
                 (art.rect(2, 16, 6, 6), 24, 430),
                 (art.rect(16, 16, 6, 6), 24, 540))
    result = ""
    for part, length, delay in parts:
        p = ease((t-delay)/300, "out")
        result += (f'<g opacity="{_f(p)}" stroke-dasharray="{length} {length}" '
                   f'stroke-dashoffset="{_f(length*(1-p))}">{part}</g>')
    return result


def _grid(t: float) -> str:
    split = excursion(t, 150, 750, 200)
    travel = track(t, (0, 12, 12, 0), 800, delay=150, times=(0, .4, .6, 1))
    corners = {(0, 0): (travel, 0), (2, 0): (0, travel),
               (2, 2): (-travel, 0), (0, 2): (0, -travel)}
    result = ""
    for row in range(3):
        for column in range(3):
            dx, dy = corners.get((column, row), (0, 0))
            inset = .75*split
            tile = art.rect(3+column*6+inset, 3+row*6+inset, 6-2*inset, 6-2*inset, .6)
            result += _group(tile, x=dx, y=dy,
                             opacity=1 if (column, row) in corners else 1-split)
    return result


def _parts(glyph: str, t: float, ink: str, accent: str, clicked: bool) -> str:
    body = art.GLYPHS[glyph]
    if glyph == "training":
        return _training(t, ink, accent)
    if glyph in {"dependencies", "hierarchy"}:
        return _workflow(glyph, t)
    if glyph == "grid":
        return _grid(t)
    if glyph in {"eye", "vision"}:
        blink = _pulse(t, 400)
        eye = _group(art.path("M2 12s3-7 10-7 10 7 10 7-3 7-10 7S2 12 2 12Z"),
                     sx=1, sy=1-.9*blink, opacity=1-.7*blink)
        pupil = _group(art.circle(12, 12, 3), sx=1-.7*blink, opacity=1-.7*blink)
        frame = art.path("M3 5V2h3M18 2h3v3M3 19v3h3M18 22h3v-3") if glyph == "vision" else ""
        return frame + eye + pupil
    if glyph == "keyboard":
        keys = ""
        for index, (x, y) in enumerate((x, y) for y in (9, 12) for x in (6, 10, 14, 18)):
            # Source random delays become a deterministic 90ms stagger.
            keys += art.path(f"M{x} {y}h.01", opacity=_f(1-.8*_pulse(t, 700, index*90)))
        return art.rect(2, 5, 20, 14, 2) + keys + art.path("M7 16h10")
    if glyph == "mic":
        y = track(t, (0, -1.8, 0, -1.2, 0), 600)
        return _group(art.rect(9, 3, 6, 11, 3), y=y) + art.path("M6 10v1a6 6 0 0 0 12 0v-1M12 17v4M9 21h6")
    if glyph in {"copy", "sliders"}:
        stiffness, damping, mass = (160, 17, 1) if glyph == "copy" else (100, 12, .4)
        amount = spring(t, stiffness, damping, mass) * (1-ease((t-750)/350))
        if glyph == "copy":
            return _group(art.rect(8, 8, 13, 13), x=-3*amount, y=-3*amount) + _group(
                art.path("M16 4V3H3v13h1"), x=3*amount, y=3*amount)
        result = ""
        for x, target, y in ((12, 7, 6), (16, 18, 12), (8, 5.5, 18)):
            position = x + (target-x)*amount
            result += art.path(f"M3 {y}H{_f(position-2)}M{_f(position+2)} {y}H21")
            result += art.circle(position, y, 2)
        return result
    if glyph in {"bell", "question"}:
        angle = track(t, (0, -10, 10, -10, 0), 500)
        if glyph == "bell":
            return _group(body, angle=angle, cy=5)
        return art.circle(12, 12, 9) + _group(
            art.path("M9 8a3 3 0 0 1 6 0c0 3-3 2-3 5M12 17h.01"), angle=angle)
    if glyph == "check":
        p = ease(t/400, "out")
        return _group(_draw("M4 12l5 5L20 6", 22.628, p), sx=.5+.5*p, opacity=clamp(t/100))
    if glyph == "voice_settings":
        result = ""
        for x, full, short, period in ((3, 14, 3, 1500), (8, 8, 18, 1000),
                                      (13, 18, 5, 800), (18, 8, 16, 1500), (22, 14, 3, 1200)):
            height = track(t % period, (full, short, full), period)
            result += art.path(f"M{x} {_f(12-height/2)}v{_f(height)}")
        return result
    if glyph == "log":
        lines = "".join(_draw(f"M8 {y}h{length}", length, ease((t-index*100)/300, "out"))
                        for index, (y, length) in enumerate(((7, 8), (12, 8), (17, 5))))
        return art.rect(4, 3, 16, 18) + lines
    if glyph == "play":
        return _group(body, x=track(t, (0, -1, 2, 0), 500, times=(0, .2, .5, 1)),
                      angle=track(t, (0, -10, 0, 0), 500, times=(0, .2, .5, 1)))
    if glyph == "pause":
        return _group(art.path("M7 4v16", stroke_width="4"),
                      y=track(t, (0, 2, 0, 0), 500, times=(0, .2, .5, 1))) + _group(
            art.path("M17 4v16", stroke_width="4"),
            y=track(t, (0, 0, 2, 0), 500, times=(0, .2, .5, 1)))
    if glyph == "timer":
        angle = 300*ease((t-100)/600, "material")
        return art.circle(12, 14, 8) + art.path("M19 6l2-2") + _group(
            art.path("M9 2h6M12 2v4"), y=_pulse(t, 300)) + _group(
            art.path("M12 10v5l3 2"), angle=angle, cy=14)
    if glyph == "wait":
        return _group(body, angle=180*spring(t, 100, 15, 1))
    if glyph == "edit":
        pen = _group(body, angle=track(t, (0, 0, 8, -3, 8, 0), 1000),
                     y=track(t, (0, 1.2, 0, -1, 0), 1000))
        return pen + _draw("M4 22h13", 13, clamp(t/800), stroke=accent,
                           opacity=_f(excursion(t, 200, 600, 250)))
    if glyph == "trash":
        amount = excursion(t, 220, 180, 250)
        shake = track(t, (0, -1.2, 1.2, -.6, 0), 250) if clicked else 0
        return _group(body, x=shake, y=-.8*amount, angle=-9*amount, cy=7)
    if glyph == "settings":
        rotation = track(t, (0, 360, 360), 1100, times=(0, .82, 1), curve="in_out")
        return _group(body, angle=rotation, sx=1+.035*_pulse(t, 600))
    if glyph in {"lock", "unlock"}:
        amount = excursion(t, 280, 160, 220)
        direction = -1 if glyph == "lock" else 1
        return _group(body, x=direction*1.2*amount, y=-1.1*amount, angle=direction*8*amount, cy=8)
    if glyph == "send":
        outward = ease(t/250, "in")
        incoming = ease((t-300)/250, "out")
        if t < 300:
            return _group(body, x=13*outward, y=-13*outward, opacity=1-outward)
        return _group(body, x=-13*(1-incoming), y=13*(1-incoming), opacity=incoming)
    if glyph == "book":
        detail = ""
        for index, y in enumerate((8, 11, 14)):
            p = ease((t-(100+index*180))/300, "out")
            detail += _draw(f"M7 {y}h10", 10, p, stroke=accent, opacity=_f(clamp(p)))
        return body + detail
    if glyph == "save":
        lift = track(t, (0, -1, 0), 500, curve="in_out")
        return _group(body, y=lift) + art.path("M8 17h8", stroke=accent, opacity=_f(.15+.65*_pulse(t, 400)))
    if glyph == "export":
        travel = track(t, (0, 7, 7, -7, 0), 1000, times=(0, .30, .40, .52, 1), curve="in_out")
        fade = track(t, (1, 0, 0, 0, 1), 1000, times=(0, .30, .40, .52, 1))
        return _group(body, y=travel+track(t, (0, 1.2, 0), 300, delay=1000), opacity=fade)
    if glyph == "volume":
        speaker = art.path("M3 9h4l6-5v16l-6-5H3Z")
        near = ease((t-80)/260, "out") * (1-ease((t-610)/250, "in"))
        far = ease((t-220)/320, "out") * (1-ease((t-660)/240, "in"))
        return (
            speaker
            + _draw("M17 8a6 6 0 0 1 0 8", 13, near, stroke=accent,
                    opacity=_f(.25+.75*near))
            + _draw("M20 5a10 10 0 0 1 0 14", 22, far, stroke=accent,
                    opacity=_f(.2+.8*far))
        )
    if glyph == "broadcast":
        dot_pulse = _pulse(t, 560, 40)
        inner = ease((t-90)/300, "out") * (1-ease((t-760)/230, "in"))
        outer = ease((t-250)/360, "out") * (1-ease((t-790)/230, "in"))
        dot = art.circle(12, 18, 1.5*(1+.28*dot_pulse)).replace(
            "/>", f' fill="{accent}" opacity="{_f(.72+.28*dot_pulse)}" stroke="none"/>'
        )
        return (
            dot
            + _draw("M6 14a7 7 0 0 1 12 0", 17, inner, stroke=accent,
                    opacity=_f(.2+.8*inner))
            + _draw("M2 10a12 12 0 0 1 20 0", 27, outer, stroke=accent,
                    opacity=_f(.16+.84*outer))
        )
    if glyph == "code":
        amount = excursion(t, 300, 170, 280)
        return _group(body, sx=1+.12*amount, opacity=1-.12*amount)
    if glyph == "magnifier":
        return _group(body, x=track(t, (0, 1, 0, -1, 0), 1000, curve="in_out"), y=track(t, (0, -1, -2, -1, 0), 1000, curve="in_out"), angle=track(t, (0, -5, 5, -5, 0), 1000, curve="in_out"))
    if glyph == "refresh":
        return _group(body, angle=track(t, (0, 180, 0), 800, curve="in_out"))
    if glyph == "link":
        amount = excursion(t, 250, 180, 270)
        return _group(body, x=1.2*amount, y=-1.2*amount, sx=1+.035*amount, opacity=.75+.25*(1-amount))
    if glyph == "unlink":
        amount = excursion(t, 300, 160, 340)
        return _group(body, x=2.2*amount, y=-2.2*amount, sx=1+.04*amount, opacity=1-.20*amount) + art.path("M7 17l-2 2M17 7l2-2", stroke=accent, opacity=_f(.8*amount))
    if glyph in {"detect", "selector", "fit"}:
        amount = excursion(t, 250, 180, 270)
        return _group(body, sx=1-.12*amount, sy=1-.12*amount)
    raise KeyError(glyph)










def sequence_svg_bytes(glyph: str, ink: str, accent: str, size: int = 24, elapsed_ms: float = 0.0, *, clicked: bool = False) -> bytes:
    """Render one deterministic frame of a finite semantic icon animation."""
    spec = sequence_spec(glyph)
    if spec is None:
        raise KeyError(glyph)
    t = max(0.0, float(elapsed_ms))
    frame_accent = ink if glyph in NAVIGATION_SEQUENCES else accent
    duration = spec.duration_for(clicked)
    if t <= 0.0 or t >= duration:
        return art.svg_bytes(glyph, ink, frame_accent, size)
    if (
        glyph not in SOURCED_SEQUENCES
        and glyph not in ACTION_SEQUENCES
        and glyph not in COMPACT_SEQUENCES
        and glyph not in NAVIGATION_SEQUENCES
    ):
        phase = excursion(t, spec.duration_ms*.38, spec.duration_ms*.24, spec.duration_ms*.38)
        return structural_svg_bytes(glyph, ink, accent, size, hover=phase, press=phase if clicked else 0.0)
    if glyph in ACTION_SEQUENCES:
        body = action_sequence_body(glyph, t, accent, clicked=clicked)
    elif glyph in COMPACT_SEQUENCES:
        body = compact_sequence_body(glyph, t, accent, clicked=clicked)
    elif glyph in NAVIGATION_SEQUENCES:
        body = navigation_sequence_body(glyph, t, clicked=clicked)
    else:
        try:
            body = _parts(glyph, t, ink, accent, clicked)
        except KeyError:
            phase = excursion(t, spec.duration_ms*.38, spec.duration_ms*.24, spec.duration_ms*.38)
            return structural_svg_bytes(glyph, ink, accent, size, hover=phase, press=phase if clicked else 0.0)
    body = body.replace("{ink}", ink).replace("{accent}", frame_accent)
    stroke = 2 if size <= 18 else 1.8
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
            f'viewBox="0 0 24 24" fill="none" stroke="{ink}" stroke-width="{stroke}" '
            f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>').encode("utf-8")
