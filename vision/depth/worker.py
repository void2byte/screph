"""Fixed, application-shipped entrypoint for one local depth model execution."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys


def main() -> int:
    request_path = Path(sys.argv[1])
    root = request_path.parent
    report = {"schema": "screph.depth-report.v1"}
    try:
        # -I omits cwd and ambient PYTHONPATH. Admit only our source closure,
        # not the full application checkout or its third-party modules.
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        import numpy as np
        from vision.depth import estimate_depth, export_depth
        from vision.depth.core import _shape

        if request_path.stat().st_size > 16384:
            raise ValueError("Depth request exceeds bounds")
        request = json.loads(request_path.read_text(encoding="utf-8"))
        if not isinstance(request, dict) or request.get("schema") != "screph.depth-request.v1":
            raise ValueError("Invalid depth request")
        shape = request["shape"]
        if not isinstance(shape, list) or len(shape) != 3 or any(type(x) is not int for x in shape) or shape[2] != 3:
            raise ValueError("Invalid depth image shape")
        _shape(*shape[:2])
        image_path = root / "image.bgr"
        if image_path.stat().st_size != shape[0] * shape[1] * 3:
            raise ValueError("Invalid depth image byte count")
        raw = image_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != request["source_image_sha256"]:
            raise ValueError("Depth source digest changed")
        image = np.frombuffer(raw, dtype=np.uint8).reshape(shape)
        depth = estimate_depth(image, model_path=request["model_path"],
                               profile=request["profile"], device=request["device"])
        export_depth(root / "depth.npz", depth)
        report["status"] = "ok"
    except ImportError as exc:
        report.update(status="configuration_error", message=(
            f"Selected ML Python {sys.executable} is missing a depth dependency: {exc}. "
            "Select a compatible environment or repair ML in Components and environments.")[:4096])
    except (ValueError, FileNotFoundError) as exc:
        report.update(status="configuration_error", message=str(exc)[:4096])
    except Exception as exc:
        report.update(status="error", message=f"{type(exc).__name__}: {exc}"[:4096])
    (root / "report.json").write_text(json.dumps(report, allow_nan=False), encoding="utf-8")
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
