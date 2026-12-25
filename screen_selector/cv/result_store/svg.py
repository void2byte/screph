from pathlib import Path
from typing import List
import numpy as np


def write_contours_svg(
    contours: List[np.ndarray],
    offset_x: int,
    offset_y: int,
    width: int,
    height: int,
    out_path: Path,
    stroke_color: str = "#ff0000",
    stroke_width: int = 1,
):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    parts = [
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}' viewBox='0 0 {width} {height}'>"
    ]
    for c in contours or []:
        pts = c.reshape(-1, 2)
        d = []
        for i, p in enumerate(pts):
            x = int(p[0]) + int(offset_x)
            y = int(p[1]) + int(offset_y)
            if i == 0:
                d.append(f"M{x},{y}")
            else:
                d.append(f"L{x},{y}")
        d.append("Z")
        parts.append(
            f"<path d='{' '.join(d)}' fill='none' stroke='{stroke_color}' stroke-width='{stroke_width}'/>"
        )
    parts.append("</svg>")
    Path(out_path).write_text("".join(parts), encoding="utf-8")


def write_filled_svg(
    contours: List[np.ndarray],
    offset_x: int,
    offset_y: int,
    width: int,
    height: int,
    out_path: Path,
    fill_color: str = "#00ff00",
    fill_opacity: float = 0.5,
):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    parts = [
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}' viewBox='0 0 {width} {height}'>"
    ]
    for c in contours or []:
        pts = c.reshape(-1, 2)
        d = []
        for i, p in enumerate(pts):
            x = int(p[0]) + int(offset_x)
            y = int(p[1]) + int(offset_y)
            if i == 0:
                d.append(f"M{x},{y}")
            else:
                d.append(f"L{x},{y}")
        d.append("Z")
        parts.append(
            f"<path d='{' '.join(d)}' fill='{fill_color}' fill-opacity='{fill_opacity}' stroke='none'/>"
        )
    parts.append("</svg>")
    Path(out_path).write_text("".join(parts), encoding="utf-8")
