from __future__ import annotations

import re
from dataclasses import dataclass


_PATH_SEPARATORS_RE = re.compile(r"[\\/]+")
_INVALID_SEGMENT_RE = re.compile(r"[^A-Za-z0-9._-]+")
def sanitize_artifact_part(value: str, fallback: str = "item") -> str:
    text = str(value or "").strip()
    if not text:
        return fallback
    text = _PATH_SEPARATORS_RE.sub("_", text.replace(" ", "_"))
    text = _INVALID_SEGMENT_RE.sub("_", text)
    text = text.strip("._-")
    return text or fallback


def normalize_artifact_ref(ref: str) -> str:
    text = str(ref or "").strip()
    if not text:
        raise ValueError("Artifact ref cannot be empty")
    if text.startswith("/") or text.startswith("\\"):
        raise ValueError(f"Artifact ref must be relative: {ref}")
    if re.match(r"^[A-Za-z]:", text):
        raise ValueError(f"Artifact ref must be relative: {ref}")

    normalized_parts: list[str] = []
    for raw_part in text.replace("\\", "/").split("/"):
        part = str(raw_part or "").strip()
        if not part or part == ".":
            continue
        if part == "..":
            raise ValueError(f"Artifact ref cannot contain '..': {ref}")
        normalized_parts.append(sanitize_artifact_part(part, fallback="item"))

    if not normalized_parts:
        raise ValueError(f"Artifact ref cannot be normalized: {ref}")
    return "/".join(normalized_parts)


def join_artifact_ref(*parts: str) -> str:
    raw_parts: list[str] = []
    for value in parts:
        text = str(value or "").strip()
        if not text:
            continue
        raw_parts.extend(segment for segment in text.replace("\\", "/").split("/") if segment)
    return normalize_artifact_ref("/".join(raw_parts))


def split_artifact_ref(ref: str) -> tuple[str, ...]:
    return tuple(normalize_artifact_ref(ref).split("/"))


def make_artifact_ref(*parts: str) -> str:
    return join_artifact_ref(*parts)


def parse_artifact_ref(ref: str) -> tuple[str, ...]:
    return split_artifact_ref(ref)


def is_artifact_ref(ref: str) -> bool:
    try:
        normalize_artifact_ref(ref)
        return True
    except Exception:
        return False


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
    return "__".join(parts)


def make_run_dir_name(
    run_id: str,
    *,
    run_kind: str = "",
    method_key: str = "",
    runtime: str = "",
) -> str:
    parts = [sanitize_artifact_part(run_id, fallback="run")]
    if run_kind:
        parts.append(sanitize_artifact_part(run_kind, fallback="cv_run"))
    if method_key:
        parts.append(sanitize_artifact_part(method_key, fallback="method"))
    if runtime:
        parts.append(sanitize_artifact_part(runtime, fallback="runtime"))
    return "__".join(parts)


@dataclass(frozen=True)
class RunArtifactLayout:
    selection_dir_ref: str
    source_dir_ref: str
    source_image_ref: str
    run_dir_ref: str
    outputs_dir_ref: str
    extra_dir_ref: str
    config_snapshot_ref: str
    metrics_ref: str
    mask_ref: str
    grayscale_ref: str
    cutout_ref: str

    def extra_output_ref(self, name: str, file_ext: str = "json") -> str:
        base_name = sanitize_artifact_part(name, fallback="extra_output")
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
    run_dir_name = make_run_dir_name(
        run_id,
        run_kind=run_kind,
        method_key=method_key,
        runtime=runtime,
    )

    selection_dir_ref = join_artifact_ref("selections", selection_dir_name)
    source_dir_ref = join_artifact_ref(selection_dir_ref, "source")
    source_image_ref = join_artifact_ref(source_dir_ref, source_image_name)
    run_dir_ref = join_artifact_ref(selection_dir_ref, "runs", run_dir_name)
    outputs_dir_ref = join_artifact_ref(run_dir_ref, "outputs")
    extra_dir_ref = join_artifact_ref(run_dir_ref, "extra")
    return RunArtifactLayout(
        selection_dir_ref=selection_dir_ref,
        source_dir_ref=source_dir_ref,
        source_image_ref=source_image_ref,
        run_dir_ref=run_dir_ref,
        outputs_dir_ref=outputs_dir_ref,
        extra_dir_ref=extra_dir_ref,
        config_snapshot_ref=join_artifact_ref(run_dir_ref, "config_snapshot.json"),
        metrics_ref=join_artifact_ref(run_dir_ref, "metrics.json"),
        mask_ref=join_artifact_ref(outputs_dir_ref, "mask.png"),
        grayscale_ref=join_artifact_ref(outputs_dir_ref, "grayscale.png"),
        cutout_ref=join_artifact_ref(outputs_dir_ref, "cutout.png"),
    )
