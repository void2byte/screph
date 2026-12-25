"""Build the bundled 300-photo Flowers example from the official pinned archive."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import tarfile

from PIL import Image, ImageOps

SOURCE_URL = "https://storage.googleapis.com/download.tensorflow.org/example_images/flower_photos.tgz"
SOURCE_SHA256 = "4c54ace7911aaffe13a365c34f650e71dd5bf1be0a58b464e5a7183e3e595d9c"
CLASSES = ("daisy", "dandelion", "roses", "sunflowers", "tulips")


def build(archive: Path, output: Path) -> dict:
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != SOURCE_SHA256:
            raise ValueError("Official Flowers archive SHA-256 mismatch")
    if output.exists() and any(output.iterdir()):
        raise FileExistsError(f"Output is not empty: {output}")
    (output / "images").mkdir(parents=True)
    samples = []
    seen = set()
    with tarfile.open(archive) as source:
        names = sorted(n for n in source.getnames() if n.endswith(".jpg"))
        if len(names) != 3670:
            raise ValueError("Expected the official 3670-photo archive")
        license_bytes = source.extractfile("flower_photos/LICENSE.txt").read()
        (output / "LICENSE").write_bytes(license_bytes)
        for label, category in enumerate(CLASSES):
            # Hash ordering avoids selecting adjacent filenames/bursts.
            group = sorted(
                (n for n in names if n.split("/")[-2] == category),
                key=lambda n: hashlib.sha256(n.encode()).hexdigest(),
            )
            count = 0
            for name in group:
                original = source.extractfile(name).read()
                with Image.open(io.BytesIO(original)) as image:
                    image = ImageOps.exif_transpose(image).convert("RGB")
                    pixel_digest = hashlib.sha256(image.tobytes()).hexdigest()
                    if pixel_digest in seen:
                        continue
                    seen.add(pixel_digest)
                    image.thumbnail((320, 320), Image.Resampling.LANCZOS)
                    filename = f"{category}-{count:03d}.jpg"
                    target = output / "images" / filename
                    image.save(target, quality=90, optimize=True)
                    width, height = image.size
                payload = target.read_bytes()
                samples.append(
                    {
                        "sample_id": f"sample:flowers-{category}-{count}",
                        "source_split": "unsplit",
                        "source_index": names.index(name),
                        "source_label": label,
                        "source_path": name,
                        "source_sha256": hashlib.sha256(original).hexdigest(),
                        "class_id": f"class:flowers-{category}",
                        "file": f"images/{filename}",
                        "sha256": hashlib.sha256(payload).hexdigest(),
                        "size_bytes": len(payload),
                        "width": width,
                        "height": height,
                    }
                )
                count += 1
                if count == 60:
                    break
            if count != 60:
                raise ValueError(f"Insufficient distinct photographs: {category}")
    manifest = {
        "format": "screph.bundled-demo-dataset.v1",
        "dataset_id": "flowers-mini",
        "name": "Flowers mini · 300 цветных фотографий",
        "task_ref": "classification.single_label.v1",
        "license": "CC-BY-2.0",
        "upstream": {"url": SOURCE_URL, "sha256": SOURCE_SHA256},
        "classes": [
            {
                "id": f"class:flowers-{name}",
                "name": name.title(),
                "color": color,
                "source_label": i,
            }
            for i, (name, color) in enumerate(
                zip(CLASSES, ("#4C78A8", "#F58518", "#E45756", "#72B7B2", "#B279A2"))
            )
        ],
        "samples": samples,
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output / "README.md").write_text(
        "# Flowers mini\n\n300 real RGB photographs, 60 per class: daisy, dandelion, roses, "
        "sunflowers, tulips. Images retain their aspect ratio and are resized to at most "
        "320 pixels per side, then encoded as JPEG quality 90. Source filenames and hashes "
        "are recorded in manifest.json. LICENSE contains the original CC-BY-2.0 terms "
        "and per-image photographer attribution (look up source_path).\n\n"
        "Reproduce with scripts/prepare_flowers_demo.py and the pinned official archive. "
        "No TensorFlow dependency is required. This is an educational subset, not a benchmark.\n",
        encoding="utf-8",
    )
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parents[1]
        / "learning_workspace/demo_assets/flowers_mini",
    )
    args = parser.parse_args()
    print(len(build(args.archive, args.output)["samples"]))
