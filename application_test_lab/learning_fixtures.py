"""Prepare real, immutable-source datasets before launching the test application."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import zipfile

import numpy as np
from PIL import Image

from learning_data import (
    BinaryInstanceMask,
    DetectionDraftStore,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewDetectionObject,
    NewSegmentationInstance,
    SegmentationDraftStore,
)
from learning_workspace.demo_dataset import install_flowers_demo
from project_core import ArtifactStore

PENN_FUDAN_URL = "https://www.cis.upenn.edu/~jshi/ped_html/PennFudanPed.zip"
PENN_FUDAN_SHA256 = "9095a9613c95586f1c7f2a327d454833d16e0f5e17e5f83d35027ffd315b48e2"


def prepare_learning_fixtures(workspace: Path, archive: Path) -> dict:
    """Use a fresh workspace; preserve original images and exact instance masks.

    This is fixture setup, not GUI import coverage. No model results are seeded.
    Twelve evenly spaced images from each campus provide 24 distinct source files.
    """
    if workspace.exists() and any(workspace.iterdir()):
        raise FileExistsError(f"Expected an empty test workspace: {workspace}")
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != PENN_FUDAN_SHA256:
        raise ValueError(f"Penn-Fudan archive SHA-256 mismatch: {digest}")
    workspace.mkdir(parents=True, exist_ok=True)
    artifacts = ArtifactStore(workspace / "artifacts")
    install_flowers_demo(workspace, artifacts=artifacts)
    evidence = {"source_url": PENN_FUDAN_URL, "archive_sha256": digest, "samples": []}
    with zipfile.ZipFile(archive) as source:
        names = sorted(
            n for n in source.namelist() if "/PNGImages/" in n and n.endswith(".png")
        )
        if len(names) != 170:
            raise ValueError("Expected the official 170-image Penn-Fudan archive")
        selected = []
        for prefix in ("FudanPed", "PennPed"):
            group = [n for n in names if Path(n).name.startswith(prefix)]
            selected.extend(group[i * (len(group) - 1) // 11] for i in range(12))
        with (
            DetectionDraftStore.create(
                workspace / "datasets/penn-fudan-detection/draft.sqlite3",
                draft_id="dataset:penn-fudan-detection",
                name="Penn-Fudan mini · detection",
            ) as detection,
            SegmentationDraftStore.create(
                workspace / "datasets/penn-fudan-segmentation/draft.sqlite3",
                draft_id="dataset:penn-fudan-segmentation",
                name="Penn-Fudan mini · segmentation",
            ) as segmentation,
        ):
            for store in (detection, segmentation):
                store.add_classes(
                    (ImageClassDefinition("class:person", "Person", "#4C78A8"),),
                    expected_revision=store.revision,
                )
            for name in selected:
                stem = Path(name).stem
                image_bytes = source.read(name)
                mask_bytes = source.read(
                    name.replace("/PNGImages/", "/PedMasks/").replace(
                        ".png", "_mask.png"
                    )
                )
                with Image.open(io.BytesIO(image_bytes)) as image:
                    width, height = image.size
                with Image.open(io.BytesIO(mask_bytes)) as image:
                    labels = np.array(image)
                if labels.shape != (height, width):
                    raise ValueError(f"Image/mask dimensions disagree: {stem}")
                artifact = artifacts.write_bytes(
                    f"datasets/penn-fudan/media/{stem}.png",
                    image_bytes,
                    media_type="image/png",
                    file_ext="png",
                    producer="application_test_lab.penn_fudan",
                )
                sample_id = f"sample:{stem}"
                sample = ImageSampleImport(
                    sample_id=sample_id,
                    artifact=artifact,
                    width=width,
                    height=height,
                    original_name=Path(name).name,
                    source_kind=MediaSourceKind.FILE,
                    source_ref=f"{PENN_FUDAN_URL}#{stem}",
                )
                for store in (detection, segmentation):
                    store.add_samples((sample,), expected_revision=store.revision)
                instance_ids = [int(i) for i in np.unique(labels) if i != 0]
                if not instance_ids:
                    raise ValueError(f"No annotated pedestrian: {stem}")
                for instance_id in instance_ids:
                    mask = BinaryInstanceMask(
                        width,
                        height,
                        np.packbits(
                            (labels == instance_id).reshape(-1),
                            bitorder="little",
                        ).tobytes(),
                    )
                    detection.add_object(
                        NewDetectionObject(
                            object_id=f"object:{stem}-{instance_id}",
                            sample_id=sample_id,
                            class_id="class:person",
                            bounds=mask.bounds,
                            source_kind="import",
                            source_ref=f"import:penn-fudan-{stem}-mask-{instance_id}",
                        ),
                        expected_revision=detection.revision,
                    )
                    segmentation.add_instance(
                        NewSegmentationInstance(
                            instance_id=f"instance:{stem}-{instance_id}",
                            sample_id=sample_id,
                            class_id="class:person",
                            mask=mask,
                            source_kind="import",
                            source_ref=f"import:penn-fudan-{stem}-mask-{instance_id}",
                        ),
                        expected_revision=segmentation.revision,
                    )
                evidence["samples"].append(
                    {
                        "source": name,
                        "image_sha256": hashlib.sha256(image_bytes).hexdigest(),
                        "mask_sha256": hashlib.sha256(mask_bytes).hexdigest(),
                        "instances": len(instance_ids),
                        "width": width,
                        "height": height,
                    }
                )
    (workspace / "fixture-provenance.json").write_text(
        json.dumps(evidence, indent=2) + "\n",
        encoding="utf-8",
    )
    return evidence


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    receipt = prepare_learning_fixtures(args.workspace, args.archive)
    print(
        json.dumps(
            {
                "workspace": str(args.workspace.resolve()),
                "samples": len(receipt["samples"]),
            }
        )
    )
