"""Synthetic textured input; alpha geometry is exclusively independent evidence.

The unmodified CNC compositor supplies actual BGR input pixels, including the
table, texture, rotation, transparent edges and shadows. No truth mask enters CV.
"""
from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
import json

import cv2
import numpy as np

WIDTH, HEIGHT = 1200, 800
# Physical-looking scene coordinates use the CNC renderer's synthetic 2 px/mm
# mapping. They are authored BEFORE segmentation and are not camera calibration.
STOCKS = (
    ((100, 60), (160, 285), 17),
    ((140, 65), (430, 285), -21),
    ((205, 90), (305, 105), 11),
)
SCRAPS = (
    ((12, 10), (95, 100), -14),
    ((14, 11), (520, 105), 28),
    ((13, 9), (315, 245), -32),
)


@lru_cache(maxsize=1)
def rendered_scene():
    from cnc_runtime import scenes

    names = ("table-background-synthetic.png", "workpiece-transparent.png")
    manifest = json.loads((scenes.ROOT / "assets-manifest.json").read_text(encoding="utf-8"))
    declared = {item["file"]: item["sha256"] for item in manifest["assets"]}
    assets = {}
    for name in names:
        actual = sha256((scenes.ROOT / name).read_bytes()).hexdigest()
        if actual != declared[name]:
            raise ValueError("Synthetic fixture asset integrity mismatch: " + name)
        assets[name] = actual
    frame = cv2.resize(cv2.imread(str(scenes.ROOT / names[0])), (WIDTH, HEIGHT))
    masks, objects = [], []
    for index, (size, center, angle) in enumerate((*STOCKS, *SCRAPS)):
        layer, geometry, transform = scenes.layer(names[1], size, center, angle)
        if np.any(geometry[[0, -1], :]) or np.any(geometry[:, [0, -1]]):
            raise ValueError("Synthetic fixture geometry is clipped")
        if any(np.any((geometry > 0) & (other > 0)) for other in masks):
            raise ValueError("Synthetic fixture objects overlap")
        frame = scenes.composite(frame, layer)
        geometry.setflags(write=False)
        masks.append(geometry)
        objects.append({"id": ("stock-" + str(index + 1)) if index < 3 else ("scrap-" + str(index - 2)),
                        "kind": "stock" if index < 3 else "scrap", "size_mm": list(size),
                        "center_mm": list(center), "angle_deg": angle,
                        "layer_transform": transform, "alpha_area_px": int(np.count_nonzero(geometry)),
                        "alpha_bbox_px": list(cv2.boundingRect(geometry))})
    frame.setflags(write=False)
    provenance = {"format": "screph.plugin-film.synthetic-scene.v2", "synthetic": True,
                  "renderer": "cnc_runtime.scenes.layer/composite", "image_size": [WIDTH, HEIGHT],
                  "source_coordinate_space": "source_image_px", "world_to_pixel": [[2, 0, 0], [0, -2, 800], [0, 0, 1]],
                  "alpha_geometry_threshold": scenes.ALPHA_GEOMETRY, "assets_sha256": assets,
                  "objects": objects, "truth_used_as_cv_input": False}
    return frame, tuple(masks), provenance


def source_pixels():
    return rendered_scene()[0].copy()


def independent_geometry():
    """Renderer alpha truth, never derived from HSV or pipeline output."""
    masks = rendered_scene()[1]
    return tuple(mask.copy() for mask in masks)


def scene_provenance():
    # JSON copy prevents consumers from changing the cached scene description.
    return json.loads(json.dumps(rendered_scene()[2]))
