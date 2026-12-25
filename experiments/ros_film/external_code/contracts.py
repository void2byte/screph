"""Exact generated package identity and demonstration-level plate measurements."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

SCHEMA = "screph.ros.cv-result.v1"
MAX_BYTES = 70 * 1024 * 1024


def export_identity(root, pinned_sha256):
    root = Path(root).resolve(strict=True)
    raw = (root / "ROS_PACKAGE.json").read_bytes()
    if len(raw) > 4 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != pinned_sha256:
        raise ValueError("Export manifest identity differs")
    receipt = json.loads(raw)
    files = receipt.get("files", {})
    if receipt.get("schema") != "screph.ros.package-materials.v1" or not isinstance(files, dict) or not 1 <= len(files) <= 600:
        raise ValueError("Invalid generated package inventory")
    total = 0
    for name, digest in files.items():
        path = (root / name).resolve(strict=True)
        total += path.stat().st_size
        if not path.is_relative_to(root) or path.is_symlink() or not path.is_file() or total > MAX_BYTES:
            raise ValueError("Export path or size is unsafe")
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Export file identity differs: " + name)
    package = receipt["package_name"]
    manifest_ref = f"src/{package}/{package}/package_manifest.json"
    if manifest_ref not in files:
        raise ValueError("Missing verified package manifest")
    raw = (root / manifest_ref).read_bytes()
    manifest = json.loads(raw)
    selected = manifest["default_subject_id"]
    if selected not in receipt["selected_subject_ids"] or selected not in manifest["subjects"]:
        raise ValueError("Select an exact default saved CV subject before this demonstration")
    contract = manifest["subjects"][selected]
    source = contract["input"]
    if source["color_order"] != "BGR" or source["dtype"] != "uint8" or len(source["shape"]) != 3 or source["shape"][2] != 3:
        raise ValueError("Film source requires full BGR uint8 input")
    node_input = manifest["node_input"]
    input_raw = json.dumps(node_input, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if hashlib.sha256(input_raw).hexdigest() != manifest["node_input_sha256"]:
        raise ValueError("Authored node input hash differs")
    return {"export_manifest_sha256": pinned_sha256, "package_name": package,
            "package_manifest_sha256": hashlib.sha256(raw).hexdigest(),
            "cv_code_subject_id": selected, "entrypoint": contract["entrypoint"],
            "source_shape": source["shape"], "roi": source["roi"],
            "project_id": manifest["project_id"], "canonical_sha256": manifest["canonical_sha256"],
            "cv_files": manifest["cv_files"], "files": files,
            "node_input": node_input, "node_input_sha256": manifest["node_input_sha256"],
            "domain_id": manifest["ros"]["domain_id"]}


def verify_authored_input(status, identity, *, require_domain=True):
    """No CLI source override: effective status must equal the pinned input."""
    source = identity["node_input"]
    if source["mode"] != "ros_topic" or not source["topic"].startswith("/"):
        raise ValueError("This film requires its explicitly authored ROS topic")
    if (status.get("input_mode") != source["mode"]
            or status.get("input_sha256") != identity["node_input_sha256"]
            or status.get("input_topic") != source["topic"]
            or (require_domain and status.get("domain_id") != identity["domain_id"])):
        raise ValueError("Effective ROS input or domain differs from the authored export")
    return {key: status[key] for key in ("input_mode", "input_sha256", "input_topic")}


def measure_ports(value):
    """Consumer-owned interpretation; the generated publisher has no plate policy."""
    import numpy as np
    module_name = "ros_film_measurement_geometry"
    if module_name not in sys.modules:
        path = Path(__file__).resolve().with_name("geometry.py")
        spec = importlib.util.spec_from_file_location(module_name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
    measure = sys.modules[module_name].measure_quadrilateral
    if value.get("schema") != SCHEMA or value.get("status") != "ok":
        raise ValueError("Unsuccessful generic CV result")
    result = []
    for key, port in value["ports"].items():
        if port["kind"] != "contours" or port["state"] == "absent":
            continue
        if port["coordinate_space"] != "base_roi":
            raise ValueError("Unknown contour coordinate space")
        rows = port["value"]
        if not isinstance(rows, list) or len(rows) > 200:
            raise ValueError("Contour array bound exceeded")
        for index, row in enumerate(rows):
            dtype = np.dtype(row["dtype"])
            shape = row["shape"]
            if (dtype.kind not in "iuf" or not isinstance(shape, list)
                    or not shape or any(type(n) is not int or n < 0 for n in shape)
                    or np.prod(shape, dtype=object) > 400000):
                raise ValueError("Malformed contour array")
            points = np.asarray(row["points"], dtype=dtype)
            if list(points.shape) != shape or not np.isfinite(points).all():
                raise ValueError("Contour points differ from declared shape")
            try:
                measurement = measure(points, port["roi_offset"])
            except ValueError:
                continue  # Non-quadrilateral objects are not claimed as plates.
            result.append({**measurement, "output_port": key, "contour_index": index})
    return result


def geometry_agrees(actual, expected):
    """Compare derived OpenCV geometry across runtime versions, not raw CV data."""
    import math
    def equal(a, b):
        if isinstance(a, bool) or isinstance(b, bool):
            return type(a) is type(b) and a == b
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return math.isfinite(a) and math.isfinite(b) and math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-3)
        if isinstance(a, list) and isinstance(b, list):
            return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
        if isinstance(a, dict) and isinstance(b, dict):
            if set(a) != set(b):
                return False
            for key in a:
                if key in {"rotated_rectangle_px", "quadrilateral_px"}:
                    x, y = a[key], b[key]
                    if not isinstance(x, list) or not isinstance(y, list) or len(x) != 4 or len(y) != 4:
                        return False
                    if not any(equal(x, ring[i:] + ring[:i]) for ring in (y, list(reversed(y))) for i in range(4)):
                        return False
                elif not equal(a[key], b[key]):
                    return False
            return True
        return type(a) is type(b) and a == b
    return equal(actual, expected)
