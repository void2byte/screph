"""Reviewed immutable response used by the ROS film; never authors on playback."""
from hashlib import sha256
import json
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parents[2] / "experiments/ros_film/agent_recordings/cv-agent-plates-v1"
MANIFEST_SHA256 = "8c6f22128fb5e86920a94d557590808549c777c0a157ad00fc8fcd8ba94831c2"


def recorded_roi():
    from .agent_recording_runtime import FORMAT
    from .auto_tune_runtime import read_bounded
    raw = read_bounded(DIRECTORY / "recording.json", 1_000_000)
    if len(raw) > 1_000_000 or sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError("ROS film CV recording integrity mismatch")
    document = json.loads(raw)
    if document.get("format") != FORMAT:
        raise ValueError("ROS film requires a standard ROI Agent recording")
    binding = document["binding"]
    return tuple(int(value) for value in binding["roi"]), binding["pixels"]


def align_parts_roi(ex, *, actions=None):
    from dataclasses import replace
    from .roi_geometry import set_exact_roi_geometry
    rect, expected = recorded_roi()
    evidence = yield from set_exact_roi_geometry(ex, rect, expected_pixels_sha256=expected["sha256"], actions=actions)
    parts = ex.navigation
    snapshot = ex.panel.context_ports.input.capture_selected_roi(ex.panel)
    parts.contract = replace(parts.contract, roi=rect)
    parts.input_pixels, parts.lineage = snapshot.image.copy(), snapshot.lineage
    ex.final_evidence["recorded_cv_roi"] = evidence
    return evidence
