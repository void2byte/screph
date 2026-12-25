"""Validate actual path-list output against the reviewed teaching assets."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path


@dataclass(frozen=True)
class PartsInput:
    path: Path
    sha256: str
    width: int
    height: int
    expected_count: int


def load_inputs(paths_file, *, manifest_path=None):
    if not str(paths_file).strip():
        raise ValueError("input_paths_file is required; provide the reviewed image path list")
    receipt = Path(paths_file).resolve(strict=True)
    if not receipt.is_file() or receipt.stat().st_size > 65536:
        raise ValueError("Path-list receipt must be a bounded JSON file")
    raw = receipt.read_bytes()
    payload = json.loads(raw.decode("utf-8-sig"))
    paths = payload.get("paths") if isinstance(payload, dict) else None
    if not isinstance(paths, list) or len(paths) != 3 or any(not isinstance(p, str) for p in paths):
        raise ValueError("Path-list receipt requires three ordered PNG paths")
    manifest_path = (Path(manifest_path) if manifest_path is not None else
        Path(__file__).resolve().parents[2] / "experiments/intro_film/media/machine-parts/manifest.json")
    rows = json.loads(manifest_path.read_text(encoding="utf-8"))["images"]
    if [row["file"] for row in rows] != ["parts-01.png", "parts-02.png", "parts-03.png"]:
        raise ValueError("Trusted teaching asset manifest has an unexpected order")
    from PySide6.QtGui import QImage
    result = []
    seen = set()
    for item, row in zip(paths, rows, strict=True):
        requested = Path(item)
        if not requested.is_absolute() or requested.is_symlink():
            raise ValueError("Imported path must be an explicit absolute source file")
        path = requested.resolve(strict=True)
        if (not path.is_file() or path in seen or path.name != row["file"]
                or path.stat().st_size > 16 * 1024 * 1024):
            raise ValueError("Input path order, identity or size is invalid")
        digest = sha256(path.read_bytes()).hexdigest()
        if digest != row["sha256"]:
            raise ValueError("Input PNG differs from its reviewed asset manifest")
        image = QImage(str(path))
        if image.isNull() or (image.width(), image.height()) != (row["width"], row["height"]):
            raise ValueError("Input PNG dimensions differ from the reviewed asset")
        seen.add(path)
        result.append(PartsInput(path, digest, image.width(), image.height(), row["expectedRoundParts"]))
    if "sha256" in payload and payload["sha256"] != [item.sha256 for item in result]:
        raise ValueError("Path-list receipt hashes differ from the actual inputs")
    return result, {"paths_file": str(receipt), "paths_file_sha256": sha256(raw).hexdigest(),
                    "ordered_paths": [str(item.path) for item in result],
                    "source_sha256": [item.sha256 for item in result]}
