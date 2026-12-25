from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from project_core.paths import validate_artifact_ref


_PATH_SEPARATORS_RE = re.compile(r"[\\/]+")
_INVALID_SEGMENT_RE = re.compile(r"[^A-Za-z0-9._-]+")
_MAX_ARTIFACT_SEGMENT_LENGTH = 48
_MAX_SELECTION_DIR_LENGTH = 28
_MAX_RUN_DIR_LENGTH = 32
_MAX_SELECTION_RUN_DIR_LENGTH = 48
_MAX_FEATURE_DIR_LENGTH = 32


def compact_artifact_part(value: str, *, max_length: int) -> str:
    """Shorten a path component deterministically while keeping it recognizable."""
    text = str(value or "")
    limit = max(16, int(max_length))
    if len(text) <= limit:
        return text
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    prefix_length = max(1, limit - len(digest) - 1)
    prefix = text[:prefix_length].rstrip("._-") or "item"
    return f"{prefix}_{digest}"


def sanitize_artifact_part(value: str, fallback: str = "item") -> str:
    text = str(value or "").strip()
    if not text:
        return fallback
    text = _PATH_SEPARATORS_RE.sub("_", text.replace(" ", "_"))
    text = _INVALID_SEGMENT_RE.sub("_", text)
    text = text.strip("._-")
    text = text or fallback
    stem, separator, extension = text.rpartition(".")
    if (
        len(text) > _MAX_ARTIFACT_SEGMENT_LENGTH
        and separator
        and stem
        and 0 < len(extension) <= 10
    ):
        stem_limit = _MAX_ARTIFACT_SEGMENT_LENGTH - len(extension) - 1
        return (
            f"{compact_artifact_part(stem, max_length=stem_limit)}"
            f".{extension}"
        )
    return compact_artifact_part(
        text,
        max_length=_MAX_ARTIFACT_SEGMENT_LENGTH,
    )


def join_artifact_ref(*parts: str) -> str:
    raw_parts: list[str] = []
    for value in parts:
        if type(value) is not str:
            raise TypeError("artifact ref parts must be strings")
        text = value
        raw_parts.extend(text.split("/"))
    return validate_artifact_ref("/".join(raw_parts))


def split_artifact_ref(ref: str) -> tuple[str, ...]:
    return tuple(validate_artifact_ref(ref).split("/"))


def make_selection_dir_name(
    selection_id: str,
    *,
    source_kind: str = "",
    element_id: str = "",
) -> str:
    parts = [sanitize_artifact_part(selection_id, fallback="selection")]
    if source_kind:
        parts.append(sanitize_artifact_part(source_kind, fallback="source"))
    if element_id:
        parts.append(f"element_{sanitize_artifact_part(element_id, fallback='item')}")
    return compact_artifact_part(
        "__".join(parts),
        max_length=_MAX_SELECTION_DIR_LENGTH,
    )


def make_run_dir_name(
    run_id: str,
    *,
    run_kind: str = "",
    method_key: str = "",
    runtime: str = "",
    max_length: int = _MAX_RUN_DIR_LENGTH,
) -> str:
    parts = [sanitize_artifact_part(run_id, fallback="run")]
    if run_kind:
        parts.append(sanitize_artifact_part(run_kind, fallback="cv_run"))
    if method_key:
        parts.append(sanitize_artifact_part(method_key, fallback="method"))
    if runtime:
        parts.append(sanitize_artifact_part(runtime, fallback="runtime"))
    return compact_artifact_part(
        "__".join(parts),
        max_length=max_length,
    )


@dataclass(frozen=True)
class RunArtifactLayout:
    selection_dir_ref: str
    source_dir_ref: str
    canonical_source_image_ref: str
    source_image_ref: str
    run_dir_ref: str
    outputs_dir_ref: str
    extra_dir_ref: str
    config_snapshot_ref: str
    execution_recipe_ref: str
    metrics_ref: str
    mask_ref: str
    grayscale_ref: str
    cutout_ref: str

    def extra_output_ref(self, name: str, file_ext: str = "json") -> str:
        base_name = compact_artifact_part(
            sanitize_artifact_part(name, fallback="extra_output"),
            max_length=20,
        )
        ext = str(file_ext or "").strip().lstrip(".")
        file_name = f"{base_name}.{ext}" if ext else base_name
        return join_artifact_ref(self.extra_dir_ref, file_name)


def build_run_artifact_layout(
    *,
    selection_id: str,
    run_id: str,
    source_kind: str = "",
    element_id: str = "",
    run_kind: str = "",
    method_key: str = "",
    runtime: str = "",
    source_image_name: str = "source_image.png",
) -> RunArtifactLayout:
    selection_dir_name = make_selection_dir_name(
        selection_id,
        source_kind=source_kind,
        element_id=element_id,
    )
    run_dir_budget = max(
        20,
        _MAX_SELECTION_RUN_DIR_LENGTH - len(selection_dir_name),
    )
    run_dir_name = make_run_dir_name(
        run_id,
        run_kind=run_kind,
        method_key=method_key,
        runtime=runtime,
        max_length=min(_MAX_RUN_DIR_LENGTH, run_dir_budget),
    )

    selection_dir_ref = join_artifact_ref("selections", selection_dir_name)
    source_dir_ref = join_artifact_ref(selection_dir_ref, "source")
    canonical_source_image_ref = join_artifact_ref(
        source_dir_ref,
        "canonical_source.png",
    )
    source_image_ref = join_artifact_ref(source_dir_ref, source_image_name)
    run_dir_ref = join_artifact_ref(selection_dir_ref, "runs", run_dir_name)
    outputs_dir_ref = join_artifact_ref(run_dir_ref, "outputs")
    extra_dir_ref = join_artifact_ref(run_dir_ref, "extra")
    return RunArtifactLayout(
        selection_dir_ref=selection_dir_ref,
        source_dir_ref=source_dir_ref,
        canonical_source_image_ref=canonical_source_image_ref,
        source_image_ref=source_image_ref,
        run_dir_ref=run_dir_ref,
        outputs_dir_ref=outputs_dir_ref,
        extra_dir_ref=extra_dir_ref,
        config_snapshot_ref=join_artifact_ref(run_dir_ref, "config_snapshot.json"),
        execution_recipe_ref=join_artifact_ref(run_dir_ref, "execution_recipe.json"),
        metrics_ref=join_artifact_ref(run_dir_ref, "metrics.json"),
        mask_ref=join_artifact_ref(outputs_dir_ref, "mask.png"),
        grayscale_ref=join_artifact_ref(outputs_dir_ref, "grayscale.png"),
        cutout_ref=join_artifact_ref(outputs_dir_ref, "cutout.png"),
    )


@dataclass(frozen=True)
class FeatureArtifactLayout:
    feature_dir_ref: str
    crop_ref: str
    mask_ref: str
    preview_ref: str


def build_feature_artifact_layout(
    *,
    feature_id: str,
    kind: str = "",
) -> FeatureArtifactLayout:
    feature_name = sanitize_artifact_part(feature_id, fallback="feature")
    kind_name = sanitize_artifact_part(kind, fallback="feature")
    feature_dir_name = compact_artifact_part(
        f"{feature_name}__{kind_name}",
        max_length=_MAX_FEATURE_DIR_LENGTH,
    )
    feature_dir_ref = join_artifact_ref("features", feature_dir_name)
    return FeatureArtifactLayout(
        feature_dir_ref=feature_dir_ref,
        crop_ref=join_artifact_ref(feature_dir_ref, "source_crop.png"),
        mask_ref=join_artifact_ref(feature_dir_ref, "mask.png"),
        preview_ref=join_artifact_ref(feature_dir_ref, "preview.png"),
    )
