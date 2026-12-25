"""A local radial-contrast probe for a circular GUI progress stroke.

This measures positive evidence on one frame. Absence of a stroke is not proof
that a cycling control is disabled: a progress reset can have identical pixels.
No application, input, saved fit or temporal state belongs to this operation.
"""
from __future__ import annotations

import math
import cv2
import numpy as np


def circular_progress_probe(image: np.ndarray, params: dict) -> dict:
    if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
            or image.ndim != 3 or image.shape[2] not in (3, 4) or not image.size):
        raise ValueError('Circular progress requires a nonempty uint8 BGR image')
    h, w = image.shape[:2]
    defaults = dict(center_x=-1.0, center_y=-1.0, radius=29.0,
                    radial_half_width=2.5, stroke_half_width=0.9,
                    angle_start=90.0, angle_end=93.5,
                    angle_samples=3, radial_samples=5,
                    contrast_threshold=25.0, green_threshold=15.0,
                    green_contrast_threshold=5.0)
    unknown = set(params) - set(defaults)
    if unknown:
        raise ValueError('Unknown circular progress parameters: ' + ', '.join(sorted(unknown)))
    p = {**defaults, **params}
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in p.values()):
        raise ValueError('Circular progress parameters must be finite numbers')
    cx = (w - 1) / 2 if p['center_x'] == -1 else p['center_x']
    cy = (h - 1) / 2 if p['center_y'] == -1 else p['center_y']
    radius, half, stroke = p['radius'], p['radial_half_width'], p['stroke_half_width']
    if (not 0 <= cx < w or not 0 <= cy < h or not 0 < stroke < half < radius
            or not 0 <= p['angle_start'] < p['angle_end'] <= 360
            or not 0 <= p['contrast_threshold'] <= 255
            or not 0 <= p['green_threshold'] <= 255
            or not 0 < p['green_contrast_threshold'] <= 510):
        raise ValueError('Invalid circular progress geometry or threshold')
    for key in ('angle_samples', 'radial_samples'):
        if type(p[key]) is not int or not 3 <= p[key] <= 65:
            raise ValueError('Circular progress sample counts must be integers from 3 to 65')
    angles = np.deg2rad(np.linspace(p['angle_start'], p['angle_end'], p['angle_samples'], dtype=np.float32))
    radii = np.linspace(radius-stroke, radius+stroke, p['radial_samples'], dtype=np.float32)
    xs = (cx+radii[:, None]*np.cos(angles)).astype(np.float32)
    ys = (cy+radii[:, None]*np.sin(angles)).astype(np.float32)
    # The indicator uses actual source pixels. Keep the small stroke sample
    # separate from interpolated neighbouring background reference points.
    xs, ys = np.rint(xs), np.rint(ys)
    background_radii = np.array([radius-half, radius+half], dtype=np.float32)
    bxs = (cx+background_radii[:, None]*np.cos(angles)).astype(np.float32)
    bys = (cy+background_radii[:, None]*np.sin(angles)).astype(np.float32)
    if (np.any(xs < 0) or np.any(xs > w-1) or np.any(ys < 0) or np.any(ys > h-1)
            or np.any(bxs < 0) or np.any(bxs > w-1) or np.any(bys < 0) or np.any(bys > h-1)):
        raise ValueError('Circular progress sampling sector is clipped by the input')
    pixels = cv2.remap(image[:, :, :3], xs, ys, cv2.INTER_NEAREST).astype(np.float32)
    background = cv2.remap(image[:, :, :3], bxs, bys, cv2.INTER_LINEAR).astype(np.float32)
    fraction = ((np.hypot(xs-cx, ys-cy)-background_radii[0])/(background_radii[-1]-background_radii[0]))[:, :, None]
    baseline = background[0][None]*(1-fraction)+background[-1][None]*fraction
    contrast = (pixels-baseline).min(axis=2)
    crests = contrast.max(axis=0)
    pixel_green = pixels[:, :, 1]-np.maximum(pixels[:, :, 0], pixels[:, :, 2])
    green = pixel_green.max(axis=0)
    background_green = background[:, :, 1]-np.maximum(background[:, :, 0], background[:, :, 2])
    # A green-tinted background alone is not a stroke. Require the crest to
    # exceed both radial sides, and both green thresholds on the same ray.
    local_green = green-background_green.max(axis=0)
    green_positive = ((green >= p['green_threshold'])
                      & (local_green >= p['green_contrast_threshold']))
    score, green_score = float(np.median(crests)), float(np.median(green))
    green_active = np.count_nonzero(green_positive) > p['angle_samples']/2
    active = score >= p['contrast_threshold'] or green_active
    mask = np.zeros((h, w), np.uint8)
    sample_mask = np.zeros((h, w), np.uint8)
    sample_mask[np.rint(ys).astype(int), np.rint(xs).astype(int)] = 255
    background_mask = np.zeros((h, w), np.uint8)
    background_mask[np.rint(bys).astype(int), np.rint(bxs).astype(int)] = 255
    for col in range(p['angle_samples']):
        if crests[col] >= p['contrast_threshold']:
            row = int(np.argmax(contrast[:, col]))
            mask[round(float(ys[row, col])), round(float(xs[row, col]))] = 255
        if green_positive[col]:
            row = int(np.argmax(pixel_green[:, col]))
            mask[round(float(ys[row, col])), round(float(xs[row, col]))] = 255
    values = dict(active_evidence=bool(active), state='active' if active else 'unknown',
                  pale_contrast=score, green_excess=green_score,
                  green_local_contrast=float(np.median(local_green)),
                  green_active_evidence=bool(green_active),
                  contrast_unit='uint8_channel_levels',
                  ray_contrast=crests.tolist(), ray_green=green.tolist(),
                  ray_green_inner=background_green[0].tolist(),
                  ray_green_outer=background_green[1].tolist(),
                  ray_green_local_contrast=local_green.tolist(),
                  absence_is_idle=False)
    return dict(values=values, mask=mask, sample_mask=sample_mask, background_mask=background_mask)
