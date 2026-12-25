"""How the Canvas project map looks: the user's choices, kept on this machine.

These are presentation settings only. What the map shows (centre, distance, object and
link filters) stays in the owner's ``View``; nothing here reaches the project.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace

from .layout import STRATEGIES

LINK_SHAPES = ("arcs", "straight")
TITLE_MODES = ("auto", "near", "none")
DEPTH_MODES = ("perspective", "scale", "flat")
EXTENTS = ("whole", "part")
CLIP_VIEWS = ("decks", "nodes")

# Bounds of each numeric setting, also the range of its slider (in percent).
RANGES = {
    "curvature": (0.0, 2.0),
    "link_width": (0.5, 2.0),
    "spread": (0.7, 1.8),
    "thumb_scale": (0.7, 1.6),
    "map_opacity": (0.3, 1.0),
}
CHOICES = {
    "link_shape": LINK_SHAPES,
    "strategy": STRATEGIES,
    "titles": TITLE_MODES,
    "depth_mode": DEPTH_MODES,
    "extent": EXTENTS,
    "clips": CLIP_VIEWS,
}


@dataclass(frozen=True, slots=True)
class MapAppearance:
    link_shape: str = "arcs"      # arcs, or straight segments
    curvature: float = 1.0        # arc height relative to the default
    link_width: float = 1.0
    signals: bool = True          # travelling chevrons on directed links
    strategy: str = "clouds"      # see layout.STRATEGIES
    spread: float = 1.0           # distance between members of a cloud or ring
    thumb_scale: float = 1.0      # size of thumbnails and piles
    titles: str = "auto"          # auto: by zoom; near: only big nodes; none: hover only
    halos: bool = True            # tint behind clouds and clips
    agent_views: bool = True      # images the agent opened count as viewed (stack order)
    depth_mode: str = "perspective"
    map_opacity: float = 1.0      # how strongly the bound map shows around the image
    # whole: the same map of the whole project whatever frame is open and wherever the camera is;
    # part: the neighbourhood of the open frame, with branches folded into stacks
    extent: str = "whole"
    # On the whole map. decks: every frame is on the map, those of a clip or a section lie in one deck;
    # nodes: clips and sections are nodes, joined with the frames that have markup
    clips: str = "decks"
    # The minimap is not here: the Canvas minimap button (NavigatorController) shows or
    # hides both the image navigator and the map's minimap.

    @classmethod
    def from_payload(cls, payload) -> "MapAppearance":
        """Read stored choices; unknown keys are ignored and bad values fall back."""
        default = cls()
        if not isinstance(payload, dict):
            return default
        values = {}
        for spec in fields(cls):
            if spec.name not in payload:
                continue
            value, fallback = payload[spec.name], getattr(default, spec.name)
            if isinstance(fallback, bool):
                if isinstance(value, bool):
                    values[spec.name] = value
            elif isinstance(fallback, float):
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    low, high = RANGES[spec.name]
                    values[spec.name] = min(high, max(low, float(value)))
            elif value in CHOICES[spec.name]:
                values[spec.name] = value
        return replace(default, **values)

    def to_payload(self) -> dict:
        return asdict(self)
