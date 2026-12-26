"""Run the delivered CV project on its original image, independently of Screph."""
from __future__ import annotations

import hashlib
import importlib
import json
from pathlib import Path
import sys

import cv2
import numpy as np


def main(project_directory=None):
    root = Path(project_directory).resolve() if project_directory is not None else Path(__file__).resolve().parent
    sys.path.insert(0, str(root))  # The delivered project also works under python -I.
    manifest = json.loads((root / "demo-inputs.json").read_text(encoding="utf-8"))
    image = cv2.imread(str(root / manifest["image"]), cv2.IMREAD_COLOR)
    if image is None:
        raise RuntimeError("The original image is missing or unreadable")
    output = root / "demo-output"
    output.mkdir(exist_ok=True)
    results = []
    for method in manifest["methods"]:
        result = importlib.import_module(method["module"]).run(image)
        masks = [port for port in result["ports"].values()
                 if port["kind"] == "mask" and isinstance(port.get("value"), np.ndarray)]
        if len(masks) != 1:
            raise RuntimeError(f"{method['case']}: expected exactly one mask output")
        port = masks[0]
        mask = port["value"]
        digest = hashlib.sha256(mask.tobytes()).hexdigest()
        if digest != method["expected_mask_sha256"]:
            raise RuntimeError(f"{method['case']}: exported code differs from the live GUI mask")
        if list(mask.shape) != [method["roi"][3], method["roi"][2]]:
            raise RuntimeError(f"{method['case']}: exported mask has the wrong ROI dimensions")
        mask_path = output / f"{method['case']}-mask.png"
        if not cv2.imwrite(str(mask_path), mask):
            raise RuntimeError(f"Could not save {mask_path}")
        results.append({"case": method["case"], "status": "passed", "roi": method["roi"],
                        "mask_sha256": digest, "foreground_pixels": int(np.count_nonzero(mask)),
                        "coordinate_space": port["coordinate_space"], "roi_offset": port["roi_offset"],
                        "mask": mask_path.name})
    summary = {"status": "passed", "image_shape": list(image.shape), "results": results}
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
