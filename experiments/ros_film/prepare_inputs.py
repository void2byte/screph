"""Prepare the reviewed synthetic photographs as lossless ROS wire pixels."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def prepare_inputs(output_dir, input_paths_file=None):
    """Return a manifest path; decode only, with no resizing or pixel editing."""
    from PIL import Image
    import numpy as np
    from application_test_lab.intro_film.inputs import load_inputs

    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve().parents[1] / "intro_film/media/machine-parts"
    source_manifest = source / "manifest.json"
    if input_paths_file is None:
        input_paths_file = output / "input-paths.json"
        input_paths_file.write_text(json.dumps({"paths": [str(source / f"parts-{i:02d}.png")
                                                          for i in range(1, 4)]}), encoding="utf-8")
    inputs, source_receipt = load_inputs(input_paths_file)
    frames = []
    for index, item in enumerate(inputs):
        with Image.open(item.path) as image:
            pixels = np.array(image.convert("RGB"), dtype=np.uint8)[:, :, ::-1].copy()
        raw = pixels.tobytes()
        path = output / f"parts-{index + 1:02d}.bgr"
        path.write_bytes(raw)
        frames.append({"index": index, "file": item.path.name, "source_path": str(item.path),
                       "source_sha256": item.sha256, "wire_path": str(path),
                       "frame_sha256": hashlib.sha256(raw).hexdigest(),
                       "width": item.width, "height": item.height, "encoding": "bgr8",
                       "step": item.width * 3, "expected_count": item.expected_count})
    manifest = {"schema": "screph.ros-film.inputs.v1", "source": "image_gen.imagegen built-in",
                "source_manifest": str(source_manifest),
                "source_manifest_sha256": hashlib.sha256(source_manifest.read_bytes()).hexdigest(),
                "source_receipt": source_receipt, "physical_camera": False,
                "independent_accuracy_dataset": False, "pixel_edits": False,
                "preparation": "PNG decoded to packed BGR8, original dimensions preserved",
                "frames": frames}
    target = output / "manifest.json"
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--input-paths-file")
    args = parser.parse_args()
    print(prepare_inputs(args.output, args.input_paths_file))


if __name__ == "__main__":
    main()
