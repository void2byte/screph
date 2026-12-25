"""Prepare a pinned real sequence; never put evaluator labels in agent input."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import urllib.request

import cv2
import numpy as np


REFERENCE = Path(__file__).resolve().parents[2] / "application_test_lab/fixtures/temporal_car"
MAX_ARCHIVE_BYTES = 50_000_000


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def download_archive(reference: dict, target: Path) -> None:
    """Explicit opt-in download with a fixed source and finite byte budget."""
    with urllib.request.urlopen(reference["download_url"], timeout=30) as response:
        with target.open("xb") as stream:
            total = 0
            while block := response.read(1024 * 1024):
                total += len(block)
                if total > MAX_ARCHIVE_BYTES:
                    raise ValueError("LASIESTA download exceeds the fixture byte budget")
                stream.write(block)


def prepare(archive: Path, output: Path, reference: dict) -> dict:
    if archive.stat().st_size != reference["archive_bytes"] or digest(archive) != reference["archive_sha256"]:
        raise ValueError("LASIESTA archive does not match the pinned reference")
    tar = shutil.which("tar")
    if tar is None:
        raise RuntimeError("The existing Windows tar executable is required")
    output.mkdir(parents=True, exist_ok=False)
    listed = subprocess.run([tar, "-tf", str(archive)], check=True, capture_output=True, text=True)
    names = listed.stdout.splitlines()
    allowed = re.compile(r"(?:O_CL_01/O_CL_01-([1-9][0-9]{0,2})\.bmp|O_CL_01-GT/O_CL_01-GT_([1-9][0-9]{0,2})\.png)")
    seen = set()
    for name in names:
        if name in {"O_CL_01", "O_CL_01-GT", "O_CL_01/", "O_CL_01-GT/"}:
            continue
        match = allowed.fullmatch(name)
        if match is None or name in seen or not 1 <= int(match.group(1) or match.group(2)) <= 225:
            raise ValueError("Unexpected or duplicate LASIESTA archive member")
        seen.add(name)
    start, end = reference["source_frame_range"]
    input_root, evaluator_root = output / "input", output / "evaluator"
    input_root.mkdir()
    evaluator_root.mkdir()
    frame_members = [f"O_CL_01/O_CL_01-{frame}.bmp" for frame in range(start, end + 1)]
    mask_members = [f"O_CL_01-GT/O_CL_01-GT_{frame}.png" for frame in range(start, end + 1)]
    if not set(frame_members + mask_members) <= seen:
        raise ValueError("Pinned LASIESTA frame or annotation is missing")
    subprocess.run([tar, "-xf", str(archive), "-C", str(input_root), *frame_members], check=True)
    subprocess.run([tar, "-xf", str(archive), "-C", str(evaluator_root), *mask_members], check=True)
    frames, observations = [], []
    expected_shape = (reference["height"], reference["width"], 3)
    for index, (frame_member, mask_member) in enumerate(zip(frame_members, mask_members, strict=True)):
        frame_path, mask_path = input_root / frame_member, evaluator_root / mask_member
        if frame_path.is_symlink() or mask_path.is_symlink():
            raise ValueError("Fixture members must be ordinary files")
        frame = cv2.imdecode(np.fromfile(frame_path, dtype=np.uint8), cv2.IMREAD_COLOR)
        mask = cv2.imdecode(np.fromfile(mask_path, dtype=np.uint8), cv2.IMREAD_COLOR)
        if frame is None or mask is None or frame.shape != expected_shape or mask.shape != expected_shape:
            raise ValueError("LASIESTA image dimensions or decoding disagree with the reference")
        frames.append({"sequence_index": index, "source_frame": start + index,
                       "path": frame_member, "sha256": digest(frame_path)})
        bgr_label = np.array(reference["oracle_label_rgb"][::-1], dtype=np.uint8)
        ys, xs = np.nonzero(np.all(mask == bgr_label, axis=2))
        bbox = None if not xs.size else [int(xs.min()), int(ys.min()),
                                         int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)]
        observations.append({"sequence_index": index, "source_frame": start + index,
                             "object_id": "1", "visible_bbox": bbox,
                             "visible_pixels": int(xs.size), "mask_path": mask_member,
                             "mask_sha256": digest(mask_path)})
    sequence = {"format": "screph.agent-sequence-input.v1", "dataset": reference["dataset"],
                "sequence": reference["sequence"], "width": reference["width"],
                "height": reference["height"], "source_size": [reference["width"], reference["height"]],
                "frame_paths": frame_members, "original_indices": list(range(start, end + 1)),
                "frame_ids": [f"LASIESTA/O_CL_01/{frame}" for frame in range(start, end + 1)],
                "build_end": reference["build_sequence_indices"][1],
                "withheld_start": reference["held_out_sequence_indices"][0],
                "license": reference["license"], "source_url": reference["source_url"],
                "archive_sha256": reference["archive_sha256"], "frames": frames}
    oracle = {"format": "screph.agent-sequence-oracle.v1", "coordinate_space": "source_image_px",
              "bbox_format": "xywh_half_open", "evaluation_indices": reference["held_out_sequence_indices"],
              "observations": observations}
    write_json(input_root / "sequence.json", sequence)
    write_json(evaluator_root / "oracle.json", oracle)
    write_json(output / "reference.json", reference)
    shutil.copyfile(REFERENCE / "NOTICE.md", output / "NOTICE.md")
    receipt = {"format": "screph.agent-sequence-preparation.v1", "source_archive_sha256": digest(archive),
               "sequence_manifest_sha256": digest(input_root / "sequence.json"),
               "oracle_sha256": digest(evaluator_root / "oracle.json"),
               "frame_count": len(frames), "build_indices": reference["build_sequence_indices"],
               "held_out_indices": reference["held_out_sequence_indices"],
               "native_agent_qualified": False}
    write_json(output / "receipt.json", receipt)
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path, help="Already downloaded pinned LASIESTA archive")
    source.add_argument("--download", action="store_true", help="Download the official 38 MiB scene")
    parser.add_argument("--output", required=True, type=Path, help="Fresh local qualification directory")
    args = parser.parse_args()
    reference = json.loads((REFERENCE / "manifest.json").read_text(encoding="utf-8"))
    output = args.output.resolve()
    if output.exists():
        raise ValueError("Use a fresh output directory; existing qualification data is preserved")
    archive = args.archive.resolve() if args.archive else output.with_suffix(".rar")
    if args.download:
        archive.parent.mkdir(parents=True, exist_ok=True)
        download_archive(reference, archive)
    receipt = prepare(archive, output, reference)
    print(json.dumps({"output": str(output), **receipt}, ensure_ascii=False))


if __name__ == "__main__":
    main()
