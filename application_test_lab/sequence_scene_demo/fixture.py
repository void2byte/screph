"""Reproducible source artwork; never produces detector results or recipes."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import shutil

import cv2
import numpy as np

from utils.app_paths import get_resource_root
from utils.runtime_detection import is_packaged_runtime


RELATIVE_ROOT = Path("application_test_lab/fixtures/sequence_scenes")
SIZE = (640, 360)
SEGMENTS = (4, 5, 4)
COUNT = sum(SEGMENTS)


def fixture_root() -> Path:
    """Installed optional resources, or the source root in development."""
    return get_resource_root() / RELATIVE_ROOT


def frame_pixels(index: int) -> np.ndarray:
    """Three original pictograms: a pier, a night sky, and mountains (BGR)."""
    if type(index) is not int or not 0 <= index < COUNT:
        raise ValueError("Scene fixture frame index is out of range")
    scene = 0 if index < 4 else 1 if index < 9 else 2
    levels = (242, 22, 236)
    image = np.full((SIZE[1], SIZE[0], 3), levels[scene], dtype=np.uint8)
    ink = (42, 55, 62) if scene != 1 else (220, 226, 235)
    if scene == 0:
        cv2.circle(image, (477, 91), 27, (95, 165, 215), -1)
        cv2.line(image, (95, 248), (545, 248), ink, 3)
        cv2.rectangle(image, (138, 208), (301, 219), ink, -1)
        for x in (157, 277):
            cv2.line(image, (x, 219), (x, 277), ink, 5)
        hull = np.array([(344, 218), (462, 218), (440, 245), (366, 245)])
        cv2.fillPoly(image, [hull], ink)
        cv2.line(image, (401, 142), (401, 217), ink, 3)
        cv2.polylines(image, [np.array([(398, 149), (353, 207), (398, 207)])], True, ink, 3)
    elif scene == 1:
        cv2.circle(image, (453, 96), 29, ink, -1)
        cv2.circle(image, (465, 86), 27, (22, 22, 22), -1)
        for x, y in ((117, 77), (219, 104), (325, 61), (509, 158), (169, 149)):
            cv2.drawMarker(image, (x, y), ink, cv2.MARKER_CROSS, 8, 1)
        cv2.polylines(image, [np.array([(91, 278), (242, 158), (352, 278)])], False, ink, 3)
        cv2.polylines(image, [np.array([(299, 278), (401, 197), (536, 278)])], False, ink, 3)
    else:
        for points in (((91, 275), (235, 117), (377, 275)), ((289, 275), (407, 157), (547, 275))):
            cv2.polylines(image, [np.array(points)], False, ink, 4)
        cv2.polylines(image, [np.array([(205, 151), (235, 117), (269, 155), (239, 146)])], False, ink, 3)
        cv2.circle(image, (481, 81), 24, (90, 174, 218), -1)
        cv2.line(image, (88, 281), (552, 281), ink, 3)
    cv2.putText(image, ("PIER", "NIGHT", "MOUNTAINS")[scene], (24, 42),
                cv2.FONT_HERSHEY_SIMPLEX, .8, ink, 2, cv2.LINE_8)
    cv2.putText(image, f"{index + 1:02d} / {COUNT}", (500, 336),
                cv2.FONT_HERSHEY_SIMPLEX, .55, ink, 1, cv2.LINE_8)
    return image


def rgb_digest(pixels: np.ndarray) -> str:
    return sha256(np.ascontiguousarray(cv2.cvtColor(pixels, cv2.COLOR_BGR2RGB)).tobytes()).hexdigest()


def write_fixture(root: Path | None = None) -> dict:
    """Explicit developer command; the live lesson only verifies/copies assets."""
    if is_packaged_runtime(module_globals=globals()):
        raise RuntimeError("Scene artwork generation requires a source checkout")
    root = fixture_root() if root is None else Path(root)
    root.mkdir(parents=True, exist_ok=True)
    truth = json.loads((root / "ground_truth.json").read_text("utf-8"))
    rows = []
    for index in range(COUNT):
        pixels = frame_pixels(index)
        success, encoded = cv2.imencode(".png", pixels, [cv2.IMWRITE_PNG_COMPRESSION, 9])
        if not success:
            raise RuntimeError("Cannot encode scene fixture")
        filename = f"frame_{index + 1:02d}.png"
        payload = encoded.tobytes()
        (root / filename).write_bytes(payload)
        rows.append(dict(index=index, file=filename, sha256=sha256(payload).hexdigest(),
                         rgb_sha256=rgb_digest(pixels)))
    manifest = dict(schema_version=1, fixture_id="sequence-scenes-pier-night-mountains-v1",
                    origin="original_programmatic_artwork", third_party_assets=[],
                    rights="Original Screph teaching artwork; distributed under the repository terms.",
                    generator="application_test_lab.sequence_scene_demo.fixture",
                    generator_sha256=sha256(Path(__file__).read_text("utf-8").encode("utf-8")).hexdigest(),
                    generator_hash_normalization="utf8-lf",
                    dimensions=list(SIZE), frame_count=COUNT, segments=list(SEGMENTS),
                    ground_truth_file="ground_truth.json",
                    ground_truth_sha256=sha256((root / "ground_truth.json").read_bytes()).hexdigest(),
                    boundary_convention=truth["boundary_convention"], frames=rows)
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8", newline="\n")
    return manifest


def verify_fixture(root: Path | None = None) -> tuple[dict, dict]:
    root = fixture_root() if root is None else Path(root)
    manifest = json.loads((root / "manifest.json").read_text("utf-8"))
    truth_path = root / "ground_truth.json"
    truth = json.loads(truth_path.read_text("utf-8"))
    if (manifest["schema_version"] != 1
            or manifest["fixture_id"] != "sequence-scenes-pier-night-mountains-v1"
            or manifest["ground_truth_file"] != "ground_truth.json"
            or manifest["frame_count"] != COUNT or manifest["dimensions"] != list(SIZE)
            or manifest["segments"] != list(SEGMENTS) or len(manifest["frames"]) != COUNT
            or manifest["ground_truth_sha256"] != sha256(truth_path.read_bytes()).hexdigest()
            or truth["boundary_frames"] != [4, 9] or truth["frame_count"] != COUNT):
        raise AssertionError("Scene fixture or independent ground truth was changed")
    if not (root / "NOTICE.md").is_file():
        raise FileNotFoundError(root / "NOTICE.md")
    for index, row in enumerate(manifest["frames"]):
        if row["index"] != index or row["file"] != f"frame_{index + 1:02d}.png":
            raise AssertionError("Scene fixture order/path is invalid")
        payload = (root / row["file"]).read_bytes()
        image = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)
        if (sha256(payload).hexdigest() != row["sha256"] or image is None
                or image.shape != (SIZE[1], SIZE[0], 3) or rgb_digest(image) != row["rgb_sha256"]):
            raise AssertionError("Scene fixture image integrity check failed")
    return manifest, truth


def copy_fixture(destination: Path) -> tuple[dict, dict, tuple[Path, ...]]:
    source = fixture_root()
    manifest, truth = verify_fixture(source)
    destination.mkdir(parents=True, exist_ok=False)
    paths = tuple(destination / row["file"] for row in manifest["frames"])
    for row, path in zip(manifest["frames"], paths, strict=True):
        shutil.copyfile(source / row["file"], path)
    for name in ("manifest.json", "ground_truth.json", "NOTICE.md"):
        shutil.copyfile(source / name, destination / name)
    verify_fixture(destination)
    return manifest, truth, paths


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Regenerate checked-in PNG assets and manifest")
    args = parser.parse_args()
    if args.write:
        write_fixture()
    verify_fixture()
