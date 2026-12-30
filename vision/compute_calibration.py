"""Calibrate template search on the machine that actually serves the requests."""
from __future__ import annotations

import numpy as np

from vision import compute_benchmark, compute_inventory, template_compute

VERSION = 1


def cases():
    """Generated pairs only. Bound direct correlation work for large templates on slow GPUs."""
    rng = np.random.default_rng(20261227)
    for width, height, tw, th in ((1280, 720, 8, 4), (960, 540, 8, 8), (960, 540, 16, 16),
                                  (720, 405, 32, 24), (480, 270, 90, 21), (320, 180, 120, 120)):
        frame = rng.integers(0, 256, (height, width, 3), dtype=np.uint8)
        x, y = (width - tw) // 2, (height - th) // 2
        yield compute_benchmark.TemplateCase(f"auto-{tw}x{th}", frame, frame[y:y+th, x:x+tw].copy(), 0.9)


def current(benchmark, facts):
    if not benchmark or benchmark.get("fingerprint") != facts["fingerprint"]:
        return False
    source = benchmark.get("set", {})
    return source.get("kind") != "automatic" or (
        source.get("version") == VERSION and source.get("threads") == facts["opencv"]["threads"])


def _restriction(benchmark):
    """Preserve a manual tune restricted to a subset, including after a driver update."""
    source = benchmark.get("set", {})
    if source.get("kind") == "automatic":
        return source.get("devices")
    inventory = benchmark.get("machine", {}).get("opencl_devices", [])
    previous = {row["key"] for row in inventory if row["kind"] == "gpu"}
    measured = previous.intersection(benchmark.get("executors", {}))
    return sorted(measured) if measured != previous else None


def prepare(path):
    """Reuse a valid local measurement or run once before serving. Explicit policies never tune."""
    profile = template_compute.read_profile(path)
    if profile["policy"] != template_compute.POLICY_AUTO:
        return profile
    facts = compute_inventory.inventory()
    previous = profile["benchmark"] or {}
    if current(previous, facts):
        return profile
    restriction = _restriction(previous)
    devices = [row["key"] for row in facts["opencl_devices"] if row["kind"] == "gpu"
               and (restriction is None or row["key"] in restriction)]
    if not devices:
        return profile
    source = {"kind": "automatic", "version": VERSION, "threads": facts["opencv"]["threads"],
              "devices": restriction}
    result = compute_benchmark.run(tuple(cases()), devices=devices, repeats=3, set_description=source)
    if result["fingerprint"] != facts["fingerprint"]:
        raise template_compute.TemplateComputeError("Compute devices changed during calibration")
    # A concurrent operator choice or completed calibration takes precedence.
    latest = template_compute.read_profile(path)
    if latest != profile:
        return latest
    profile["benchmark"] = result
    template_compute.write_profile(path, profile)
    return profile
