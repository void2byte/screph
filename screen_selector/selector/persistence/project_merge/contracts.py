"""Finite input and provenance contracts for canonical project consolidation."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import hashlib
import json
import uuid


class ProjectMergeError(ValueError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def stable_id(namespace: str, kind: str, original: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"screph:project-merge:{namespace}:{kind}:{original}"))


@dataclass(frozen=True)
class MergeInput:
    path: Path
    branch: str
    label: str = ""
    expected_sha256: str = ""

    def __post_init__(self):
        object.__setattr__(self, "path", Path(self.path).absolute())
        if not self.branch.strip():
            raise ProjectMergeError("Every input requires an explicit branch")


@dataclass(frozen=True)
class MergeImageInput:
    path: Path
    label: str
    expected_sha256: str
    metadata: dict = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "path", Path(self.path).absolute())
        if not self.label or len(self.expected_sha256) != 64:
            raise ProjectMergeError("Additional images require a label and pinned SHA256")


@dataclass
class MergeOrigin:
    input: MergeInput
    namespace: str
    digest: str
    payload: dict
    artifacts: dict[str, dict] = field(default_factory=dict)
    source_frames: list[dict] = field(default_factory=list)
    id_maps: dict[str, dict[str, str]] = field(default_factory=dict)
    issues: list[dict] = field(default_factory=list)


@dataclass
class ProjectMergePlan:
    destination: Path
    project_name: str
    project_id: str
    origins: list[MergeOrigin]
    issues: list[dict] = field(default_factory=list)
    extra_frames: list[dict] = field(default_factory=list)

    def report(self) -> dict:
        frames = []
        for origin in self.origins:
            for frame in origin.source_frames:
                frames.append({"timeline_frame_index": len(frames), "frame_ref": frame["frame_ref"],
                    "label": f"{origin.input.branch} / {origin.input.label or origin.input.path.stem} / {frame['source_id']}",
                    "file_sha256": frame["file_sha256"], "preview_image_sha256": frame["preview_sha256"],
                    "origin_project": str(origin.input.path), "origin_source_id": frame["source_id"]})
        for frame in self.extra_frames:
            frames.append({"timeline_frame_index": len(frames), "frame_ref": frame["frame_ref"],
                "label": frame["label"], "file_sha256": frame["file_sha256"], "origins": frame["origins"]})
        return {
            "format": "screph.project-merge-plan.v1",
            "destination": str(self.destination), "project_id": self.project_id,
            "project_name": self.project_name,
            "counts": {key: sum(len(origin.payload.get(key, [])) for origin in self.origins)
                       for key in ("gui_elements", "image_features", "edges", "source_images")},
            "input_count": len(self.origins),
            "source_frame_count": sum(len(o.source_frames) for o in self.origins) + len(self.extra_frames),
            "extra_frames": self.extra_frames,
            "timeline_frame_map": frames,
            "issues": self.issues + [issue for o in self.origins for issue in o.issues],
            "origins": [{"path": str(o.input.path), "sha256": o.digest,
                         "project_id": o.payload["project_info"]["project_id"],
                         "namespace": o.namespace, "branch": o.input.branch,
                         "id_maps": o.id_maps, "source_frames": o.source_frames,
                         "artifacts": o.artifacts} for o in self.origins],
        }


def read_inputs(path: Path) -> tuple[list[MergeInput], dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != "screph.project-merge-inputs.v1":
        raise ProjectMergeError("Unsupported project merge input manifest")
    return [MergeInput(Path(row["path"]), row["branch"], row.get("label", ""),
                       row.get("sha256", "")) for row in data["inputs"]], data
