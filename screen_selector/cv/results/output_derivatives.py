"""Publish a display-format derivative without changing immutable CV evidence."""

from copy import deepcopy
from pathlib import Path

from project_core.storage import ArtifactStore
from screen_selector.cv.image_artifacts.reader import image_reader
from screen_selector.cv.image_artifacts.writer import ImageArtifactWriter, encode_png
from screen_selector.cv.processing.image_processor import apply_output_mode_rgba
from screen_selector.cv.result_store.contracts import ArtifactEnvelope


def derive_output_mode(metadata: dict, image_path: str, mode: str) -> tuple[dict, dict]:
    kind = {"binary": "mask", "grayscale": "grayscale", "cutout": "cutout"}[mode]
    result = deepcopy(metadata)
    path = Path(image_path).absolute()
    root = Path(str(result.get("artifact_root") or "")).absolute()
    store = ArtifactStore(root)
    source_ref = path.relative_to(root).as_posix()
    source_asset = next(
        (
            a
            for a in result.get("assets", [])
            if (a.get("artifact_ref") or a.get("ref")) == source_ref
            and a.get("kind") == result.get("primary_output_kind")
        ),
        None,
    )
    if source_asset is None:
        raise ValueError("The image is not an output of this CV run")
    pixels = image_reader.rgba(
        path, expected_sha256="sha256:" + source_asset["sha256"], verify=True
    )
    writer = ImageArtifactWriter(store, producer="cv_output_format")
    # The source is already owned. raster() also admits physical processed outputs
    # into the same immutable namespace before constructing a view of them.
    from screen_selector.cv.image_artifacts.writer import copy_image_artifact

    source = copy_image_artifact(path, store, producer="cv_output_format")
    rendered = apply_output_mode_rgba(pixels, mode)
    details = {"derived_from": source_ref, "display_operation": mode}
    if mode == "binary":
        record = writer.raster(encode_png(rendered), metadata=details)
    else:
        record = writer.derived(
            encode_png(rendered),
            source=source,
            window_px=(0, 0, pixels.shape[1], pixels.shape[0]),
            color_mode="grayscale" if mode == "grayscale" else "rgba",
            metadata=details,
        )
    contract = deepcopy(source_asset.get("coordinate_contract") or {})
    contract["output_kind"] = kind
    transform = contract.get("output_to_source_transform")
    if isinstance(transform, dict):
        transform["source_frame_ref"] = record.artifact_ref
    asset = ArtifactEnvelope.from_record(
        record,
        kind=kind,
        role="display_derivative",
        path=str(store.resolve_ref(record.artifact_ref)),
        size_px={"w": pixels.shape[1], "h": pixels.shape[0]},
        coordinate_contract=contract,
    ).to_dict()
    result["assets"] = [
        a for a in result.get("assets", []) if a.get("kind") != kind
    ] + [asset]
    result["primary_output_kind"] = kind
    result["primary_output_artifact_ref"] = record.artifact_ref
    result["primary_output_path"] = asset["path"]
    result["selected_output_modes"] = list(
        dict.fromkeys([*result.get("selected_output_modes", []), mode])
    )
    return result, asset
