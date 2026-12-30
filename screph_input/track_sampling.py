"""Pure, explicit temporal normalization shared by track repair and playback."""
from __future__ import annotations

import math

from .input_devices.protocol import MOTION_MAX_STEP, MOTION_MIN_INTERVAL_SECONDS

MAX_PACED_SAMPLES = 100_000
MAX_PACED_INTERVAL_MS = 8.0


def paced_samples(points, times, *, time_factor=1.0, max_step=MOTION_MAX_STEP,
                  min_interval_ms=MOTION_MIN_INTERVAL_SECONDS * 1000, max_interval_ms=MAX_PACED_INTERVAL_MS):
    """Return relative-time samples; preserve anchors and the measured polyline.

    Equal clock ticks have no recoverable internal timing. Retain their final
    position (the first click anchor is retained instead at the initial tick).
    Interpolate sparse edges, extending their duration if required by pacing.
    max_step bounds each pixel axis, including after integer rounding.
    Original recordings are never modified by this function.
    """
    if len(points) != len(times) or len(times) < 2:
        raise ValueError('A movement needs matching positions and timestamps')
    if any(not math.isfinite(value) or value <= 0 for value in (time_factor, max_step, min_interval_ms, max_interval_ms)):
        raise ValueError('Sampling limits must be positive and finite')
    if max_step != int(max_step) or min_interval_ms > max_interval_ms:
        raise ValueError('Pixel step must be integral and sampling intervals ordered')
    samples = [(points[0], times[0])]
    for point, stamp in zip(points[1:], times[1:]):
        if stamp < samples[-1][1]:
            raise ValueError('Movement timestamps go backwards')
        if stamp == samples[-1][1]:
            if len(samples) > 1:
                samples[-1] = (point, stamp)
        else:
            samples.append((point, stamp))
    if len(samples) < 2:
        raise ValueError('Movement has no measurable duration')
    result = [(samples[0][0], 0.0)]
    elapsed = 0.0
    for (start, before), (end, after) in zip(samples, samples[1:]):
        dx, dy = end[0] - start[0], end[1] - start[1]
        duration = (after - before) * time_factor
        count = max(1, math.ceil(max(abs(dx), abs(dy)) / max_step), math.ceil(duration / max_interval_ms))
        if len(result) + count > MAX_PACED_SAMPLES:
            raise ValueError('Movement requires too many paced samples')
        interval = max(min_interval_ms, duration / count)
        for index in range(1, count + 1):
            point = (start[0] + round(dx * index / count), start[1] + round(dy * index / count))
            elapsed += interval
            result.append((point, elapsed))
    return result
