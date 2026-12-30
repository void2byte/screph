"""Verify a previous template placement or an exhaustive miss on current pixels."""
from __future__ import annotations

import numpy as np
from xxhash import xxh3_128_digest


def pixel_digest(image: np.ndarray) -> bytes:
    """Hash selected pixels in row order without row padding."""
    return xxh3_128_digest(memoryview(np.ascontiguousarray(image)))


class TemplateTrack:
    """One evaluation. The owner supplies and commits a small, frame-independent record."""

    def __init__(self, previous, origin, *, reuse_position, reuse_misses):
        self.previous = previous
        self.origin = origin
        self.reuse_position = reuse_position
        self.reuse_misses = reuse_misses
        self.result = None
        self.hit = False

    def match(self, matcher, image, template, **params):
        from .gui_features import mask_from_boxes, scaled_template_mask

        method = params["method"].strip().lower()
        alpha = template[:, :, 3] if template.ndim == 3 and template.shape[2] == 4 else None
        # Edge extraction depends on the surrounding image. CCOEFF ignores alpha.
        if (params["use_edges"] or (alpha is not None and method == "ccoeff_normed" and not np.all(alpha))):
            return matcher(image, template, **params)

        def digest(box):
            x, y, right, bottom = box
            pixels = image[y:bottom, x:right]
            mask = scaled_template_mask(alpha, method, (right - x, bottom - y))
            if mask is not None:
                # The matcher treats every nonzero byte as included (also partial alpha).
                pixels = pixels[mask != 0]
            return pixel_digest(pixels).hex() if pixels.size else None

        dx, dy = self.origin
        if self.reuse_position and self.previous is not None and "box" in self.previous:
            x, y, right, bottom = self.previous["box"]
            box = [x - dx, y - dy, right - dx, bottom - dy]
            if self._inside(box, image.shape, params) and digest(box) == self.previous["digest"]:
                self.hit = True
                detection = dict(self.previous["detection"], bbox=box)
                metrics = dict(method=method, threshold=params["threshold"], detections_count=1,
                               best_score=detection["score"], best_scale=detection["scale"],
                               search="previous_position", search_tiles=0, cache_hit=True)
                return [detection], mask_from_boxes(image.shape[:2], [box]), metrics

        # A miss is only valid for the entire searched input. The point affects tile
        # boundaries (and rounding), even though a miss visits every ring.
        # A near check and the following expanded search must not evict each other.
        misses = (self.previous or {}).get("misses", []) if self.reuse_misses else []
        scope = self._scope(image, params) if self.reuse_misses else None
        domain_digest = None
        for empty in misses:
            if scope == empty["scope"]:
                domain_digest = self._domain_digest(image, params)
                if domain_digest == empty["digest"]:
                    self.hit = True
                    metrics = dict(empty["metrics"], search="unchanged_region",
                                   search_tiles=0, cache_hit=True)
                    return [], mask_from_boxes(image.shape[:2], []), metrics
                break

        detections, mask, metrics = matcher(image, template, **params)
        if not detections and self.reuse_misses:
            saved = dict(metrics)
            saved.pop("compute_device", None)
            if domain_digest is None:
                domain_digest = self._domain_digest(image, params)
            current = dict(scope=scope, digest=domain_digest, metrics=saved)
            other = [entry for entry in misses if entry["scope"] != scope]
            self.result = dict(misses=[current, *other[:1]])
        elif self.reuse_position and len(detections) == 1:
            detection = dict(detections[0])
            box = detection.pop("bbox")
            value = digest(box)
            if value is not None:
                x, y, right, bottom = box
                self.result = dict(box=[x + dx, y + dy, right + dx, bottom + dy],
                                   digest=value, detection=detection)
        return detections, mask, metrics

    def _scope(self, image, params):
        return [list(self.origin), list(image.shape), list(params["search_region"] or ()),
                list(params["search_point"] or ())]

    @staticmethod
    def _domain_digest(image, params):
        if params["search_region"] is not None:
            x, y, right, bottom = params["search_region"]
            image = image[max(y, 0):max(bottom, 0), max(x, 0):max(right, 0)]
        return pixel_digest(image).hex() if image.size else ""

    @staticmethod
    def _inside(box, shape, params):
        x, y, right, bottom = box
        height, width = shape[:2]
        left, top, end_x, end_y = params["search_region"] or (0, 0, width, height)
        point = params["search_point"]
        return (max(0, left) <= x < right <= min(width, end_x)
                and max(0, top) <= y < bottom <= min(height, end_y)
                and (point is None or tuple(point) == ((x + right) // 2, (y + bottom) // 2)))
