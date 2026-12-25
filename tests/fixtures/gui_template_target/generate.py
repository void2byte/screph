"""Original geometric dev scenes; truth comes from layout, never from matching.

Sources and references are rasterised separately from primitive geometry. No
screenshots, fonts, application assets, model outputs or holdout pixels are used.
"""

from hashlib import sha256
import argparse
import json
from pathlib import Path

import cv2
import numpy as np


VERSION = "gui1-dev-geometry.v1"
SEED = 20261008
FAMILIES = ("ticket_mark", "branch_switch")
THEMES = ("light", "dark")
DPIS = (1., 1.5, 2.)
KINDS = ("positive", "no_match", "duplicate")
LOGICAL_TEMPLATE_SIZE = (64, 40)


def case_specs():
    return tuple({"case_id": f"dev_{family}_{theme}_{int(dpi * 100)}_{kind}",
        "split": "dev", "family": family, "theme": theme, "dpi": dpi, "kind": kind,
        "expected": {"positive": "unique", "no_match": "no_match", "duplicate": "ambiguous"}[kind]}
        for kind in KINDS for family in FAMILIES for theme in THEMES for dpi in DPIS)


def holdout_plan():
    return {"status": "planned_only_no_pixels_no_hashes_no_evaluation", "renderer": "future_independent_Qt_window",
        "case_ids": [f"holdout_{family}_{theme}_{int(dpi * 100)}_{kind}"
            for kind in KINDS for family in ("ribbon_chip", "split_badge") for theme in THEMES for dpi in DPIS],
        "freeze_required": "independent renderings/truth, hashes, implementation and policy before opening"}


def _palette(theme):
    if theme == "light":
        return {"canvas": (247, 244, 240), "panel": (231, 227, 219), "border": (94, 87, 77),
                "ink": (48, 57, 83), "accent": (179, 103, 42), "secondary": (76, 153, 159)}
    return {"canvas": (24, 29, 35), "panel": (49, 55, 62), "border": (136, 146, 157),
            "ink": (228, 215, 201), "accent": (231, 158, 81), "secondary": (142, 197, 158)}


def draw_component(image, x, y, scale, family, theme, *, contrast=1., near_miss=False, blemish=False):
    """Draw directly into the source coordinate system; return declared extent."""
    palette = _palette(theme)
    background = np.array(palette["canvas"], dtype=float)
    def color(name):
        return np.rint(background + (np.array(palette[name]) - background) * contrast).astype(np.uint8)
    def rect(left, top, right, bottom, name):
        image[y + round(top * scale):y + round(bottom * scale),
              x + round(left * scale):x + round(right * scale)] = color(name)
    def disk(cx, cy, radius, name):
        yy, xx = np.ogrid[:image.shape[0], :image.shape[1]]
        mask = (xx - (x + cx * scale)) ** 2 + (yy - (y + cy * scale)) ** 2 <= (radius * scale) ** 2
        image[mask] = color(name)
    rect(0, 0, 64, 40, "border")
    rect(2, 2, 62, 38, "panel")
    if family == "ticket_mark":
        rect(7, 7, 22, 31, "ink")
        rect(11, 11, 18, 17, "panel")
        rect(29, 7, 56, 13, "accent")
        rect(29, 18, 44, 23, "secondary")
        disk(52, 29, 5, "ink")
        if near_miss:
            rect(7, 7, 22, 31, "panel")
            rect(8, 19, 24, 30, "secondary")
            rect(29, 7, 56, 13, "panel")
    elif family == "branch_switch":
        rect(8, 8, 14, 31, "accent")
        rect(8, 24, 36, 31, "accent")
        rect(21, 9, 38, 16, "ink")
        rect(32, 9, 38, 25, "ink")
        disk(51, 13, 6, "secondary")
        rect(46, 25, 58, 31, "ink")
        if near_miss:
            rect(8, 8, 38, 32, "panel")
            rect(8, 9, 38, 16, "secondary")
            rect(8, 24, 38, 31, "ink")
    else:
        raise ValueError(f"Unknown dev family: {family}")
    if blemish:
        rect(26, 30, 29, 33, "ink")
    return (x, y, x + round(64 * scale), y + round(40 * scale))


def render_case(spec):
    dpi, theme, family, kind = spec["dpi"], spec["theme"], spec["family"], spec["kind"]
    palette = _palette(theme)
    source = np.full((round(180 * dpi), round(256 * dpi), 3), palette["canvas"], np.uint8)
    template = np.full((40, 64, 3), palette["canvas"], np.uint8)
    draw_component(template, 0, 0, 1., family, theme)
    # Authored UI-like furniture. Its geometry is independent of truth count.
    rng = np.random.default_rng(SEED + int(sha256(spec["case_id"].encode()).hexdigest()[:8], 16))
    source[:round(19 * dpi)] = palette["panel"]
    for row in range(4):
        x, y = round(14 * dpi), round((139 + row * 8) * dpi)
        source[y:y + max(1, round(2 * dpi)), x:x + round(int(rng.integers(25, 100)) * dpi)] = palette["border"]
    distractor_family = FAMILIES[1 - FAMILIES.index(family)]
    distractor = draw_component(source, round(145 * dpi), round(30 * dpi), dpi,
                                distractor_family, theme, near_miss=True)
    truth = []
    if kind == "no_match":
        near = draw_component(source, round(25 * dpi), round(55 * dpi), dpi, family, theme, near_miss=True)
        distractors = [distractor, near]
    else:
        truth.append(draw_component(source, round(25 * dpi), round(55 * dpi), dpi, family, theme))
        distractors = [distractor]
    if kind == "duplicate":
        other_scale = {1.: 1.25, 1.5: 1.75, 2.: 1.5}[dpi]
        truth.append(draw_component(source, round(145 * dpi), round(88 * dpi), other_scale,
                                    family, theme, contrast=.78, blemish=True))
    return source, template, {"expected": spec["expected"], "coordinate_space": "physical_source_pixels",
        "bbox_format": "xyxy_half_open", "targets": truth, "distractors": distractors,
        "label_origin": "declared_component_identity_and_layout", "source_rasterized_separately": True}


def pixel_hash(array):
    channels = "GRAY" if array.ndim == 2 else "BGR"
    header = json.dumps({"shape": list(array.shape), "dtype": str(array.dtype), "channels": channels}, sort_keys=True).encode()
    return sha256(header + array.tobytes(order="C")).hexdigest()


def generate(destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    rows = []
    for spec in case_specs():
        source, template, truth = render_case(spec)
        row = {**spec, "truth": truth, "images": {}}
        for name, pixels in (("source", source), ("template", template)):
            path = destination / f"{spec['case_id']}_{name}.png"
            assert cv2.imwrite(str(path), pixels)
            row["images"][name] = {"path": path.name, "shape": list(pixels.shape),
                "file_sha256": sha256(path.read_bytes()).hexdigest(), "pixel_sha256": pixel_hash(pixels)}
        rows.append(row)
    manifest = {"generator_version": VERSION, "seed": SEED,
        "generator_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "opencv_version": cv2.__version__, "numpy_version": np.__version__,
        "provenance": "original_geometric_repository_fixtures", "cases": rows,
        "holdout": holdout_plan()}
    (destination / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    manifest = generate(args.output_dir)
    print(json.dumps({"output": str(Path(args.output_dir).resolve()), "dev_cases": len(manifest["cases"]),
                      "holdout": manifest["holdout"]["status"]}))
