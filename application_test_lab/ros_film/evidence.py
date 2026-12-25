"""Independent saved-CV replay compared to a real DDS receiver observation."""
from hashlib import sha256
import json
from pathlib import Path

import numpy as np


def compare_saved_baseline(receipt, saved, manifest_path, output, *, checkpoint):
    from ros_integration.adapters.cv import evaluate_frame
    from ros_integration.frames import RosFrame
    manifest_path = Path(manifest_path).resolve(strict=True)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    frame = manifest["frames"][receipt["frame_index"]]
    path = Path(frame["wire_path"]).resolve(strict=True)
    if not path.is_relative_to(manifest_path.parent) or path.stat().st_size > 16 * 1024 * 1024:
        raise AssertionError("DDS reference pixels escaped their owned input directory")
    raw = path.read_bytes()
    if (sha256(raw).hexdigest() != frame["frame_sha256"] or frame["frame_sha256"] != receipt["frame_sha256"]
            or len(raw) != frame["height"] * frame["width"] * 3):
        raise AssertionError("DDS reference pixels changed before independent replay")
    image = np.frombuffer(raw, dtype=np.uint8).reshape(frame["height"], frame["width"], 3)
    baseline = evaluate_frame(saved["saved_project_path"], saved["subject_id"],
        RosFrame(image, receipt["header"], {}), expected_sha256=saved["project_sha256"], checkpoint=checkpoint)
    actual = dict(schema="screph.ros.observation.v1", header=receipt["header"],
                  project=receipt["project"], observation=receipt["observation"])
    if baseline != actual:
        raise AssertionError("Received DDS observation differs from independent saved-CV replay")
    data = json.dumps(baseline, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
    Path(output).write_bytes(data)
    return dict(exact_baseline_equal=True, reference_pixels_sha256=frame["frame_sha256"],
                baseline_sha256=sha256(data).hexdigest(), baseline_file=str(output),
                owner="ros_integration.adapters.cv.evaluate_frame")
