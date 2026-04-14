from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from screen_selector.selector.domain.result_models import ArtifactRecord

from .artifact_refs import join_artifact_ref, normalize_artifact_ref


class ArtifactStore:
    def __init__(self, root_dir: str | Path):
        self.root_dir = Path(root_dir)
        self.manifests_dir = self.root_dir / "manifests"

    def resolve_ref(self, artifact_ref: str) -> Path:
        normalized = normalize_artifact_ref(artifact_ref)
        return self.root_dir.joinpath(*normalized.split("/"))

    # Compatibility alias for the earlier hash-based prototype.
    def get_blob_path(self, artifact_ref: str) -> Path:
        return self.resolve_ref(artifact_ref)

    def has_artifact(self, artifact_ref: str) -> bool:
        return self.resolve_ref(artifact_ref).exists()

    # Compatibility alias for the earlier hash-based prototype.
    def has_blob(self, artifact_ref: str) -> bool:
        return self.has_artifact(artifact_ref)

    def _write_file(self, path: Path, payload: bytes, *, overwrite: bool) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and not overwrite:
            raise FileExistsError(f"Artifact already exists: {path}")
        tmp_path = path.with_name(f"{path.name}.tmp")
        if tmp_path.exists():
            tmp_path.unlink()
        tmp_path.write_bytes(payload)
        tmp_path.replace(path)

    def write_bytes(
        self,
        artifact_ref: str,
        data: bytes,
        *,
        media_type: str = "",
        file_ext: str = "",
        producer: str = "",
        metadata: dict[str, Any] | None = None,
        overwrite: bool = True,
    ) -> ArtifactRecord:
        normalized_ref = normalize_artifact_ref(artifact_ref)
        payload = bytes(data or b"")
        path = self.resolve_ref(normalized_ref)
        self._write_file(path, payload, overwrite=overwrite)
        return ArtifactRecord(
            artifact_ref=normalized_ref,
            content_hash=hashlib.sha256(payload).hexdigest(),
            media_type=str(media_type or ""),
            file_ext=str(file_ext or "").lstrip(".") or path.suffix.lstrip("."),
            size_bytes=len(payload),
            created_at=datetime.now(timezone.utc).isoformat(),
            producer=str(producer or ""),
            metadata=dict(metadata or {}),
        )

    def put_bytes(
        self,
        data: bytes,
        *,
        artifact_ref: str,
        media_type: str = "",
        file_ext: str = "",
        producer: str = "",
        metadata: dict[str, Any] | None = None,
        overwrite: bool = True,
    ) -> ArtifactRecord:
        return self.write_bytes(
            artifact_ref,
            data,
            media_type=media_type,
            file_ext=file_ext,
            producer=producer,
            metadata=metadata,
            overwrite=overwrite,
        )

    def write_json(
        self,
        artifact_ref: str,
        payload: Any,
        *,
        producer: str = "",
        metadata: dict[str, Any] | None = None,
        overwrite: bool = True,
    ) -> ArtifactRecord:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            default=str,
        ).encode("utf-8")
        return self.write_bytes(
            artifact_ref,
            encoded,
            media_type="application/json",
            file_ext="json",
            producer=producer,
            metadata=metadata,
            overwrite=overwrite,
        )

    def put_json(
        self,
        payload: Any,
        *,
        artifact_ref: str,
        producer: str = "",
        metadata: dict[str, Any] | None = None,
        overwrite: bool = True,
    ) -> ArtifactRecord:
        return self.write_json(
            artifact_ref,
            payload,
            producer=producer,
            metadata=metadata,
            overwrite=overwrite,
        )

    def read_bytes(self, artifact_ref: str) -> bytes:
        return self.resolve_ref(artifact_ref).read_bytes()

    def load_json(self, artifact_ref: str) -> Any:
        return json.loads(self.read_bytes(artifact_ref).decode("utf-8"))

    def manifest_path(self, name: str) -> Path:
        manifest_name = str(name or "").strip() or "manifest"
        if not manifest_name.lower().endswith(".json"):
            manifest_name = f"{manifest_name}.json"
        return self.resolve_ref(join_artifact_ref("manifests", manifest_name))

    def write_manifest(self, name: str, payload: Any) -> Path:
        path = self.manifest_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = payload.to_dict() if hasattr(payload, "to_dict") else payload
        path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        return path

    def load_manifest(self, name: str) -> Any:
        path = self.manifest_path(name)
        return json.loads(path.read_text(encoding="utf-8"))
