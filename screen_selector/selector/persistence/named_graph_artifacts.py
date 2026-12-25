"""Project-owned persistence seam for reusable named CV graph artifacts."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Mapping

from screen_selector.cv.panel.context_ports import CVPanelCompiledArtifact

from project_core.storage import ArtifactStore
from .project_cv_store import resolve_project_path


NAMED_GRAPH_LIBRARY_ARTIFACT_REF = (
    "cv/authoring/named_graph_artifacts.v1.json"
)
NAMED_GRAPH_LIBRARY_JSON_ROLE = "cv_named_graph_artifact_library"
NAMED_GRAPH_LIBRARY_SCHEMA_VERSION = (
    "screph.cv_named_graph_artifact_library.v1"
)
NAMED_GRAPH_LIBRARY_PROJECT_FIELD = "cv_named_graph_artifact_library"
NAMED_GRAPH_LIBRARY_MAX_ITEMS = 64
NAMED_GRAPH_LIBRARY_MAX_BYTES = 2 * 1024 * 1024

_PROJECT_REF_KEYS = {
    "artifact_ref",
    "content_hash",
    "content_digest",
    "schema_version",
    "artifact_count",
    "revision",
}


class NamedGraphArtifactIntegrityError(RuntimeError):
    """A named graph artifact or its project binding is invalid."""


def _canonical_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _require_digest(name: str, value: object) -> str:
    normalized = str(value or "").strip().lower()
    if len(normalized) != 64 or any(
        character not in "0123456789abcdef"
        for character in normalized
    ):
        raise NamedGraphArtifactIntegrityError(
            f"{name} must be a lowercase sha256 digest."
        )
    return normalized


def _project_id(project_payload: Mapping[str, Any]) -> str:
    project_info = project_payload.get("project_info")
    if not isinstance(project_info, Mapping):
        return ""
    return str(project_info.get("project_id") or "").strip()


@dataclass(frozen=True, slots=True)
class NamedGraphArtifactLibrary:
    """One bounded project artifact; the Selector project owner is canonical."""

    project_id: str
    revision: int = 0
    artifacts: tuple[CVPanelCompiledArtifact, ...] = ()
    schema_version: str = NAMED_GRAPH_LIBRARY_SCHEMA_VERSION
    json_role: str = NAMED_GRAPH_LIBRARY_JSON_ROLE

    def __post_init__(self) -> None:
        project_id = str(self.project_id or "").strip()
        if not project_id:
            raise ValueError("Named graph library project_id is required.")
        if self.schema_version != NAMED_GRAPH_LIBRARY_SCHEMA_VERSION:
            raise ValueError("Unsupported named graph library schema.")
        if self.json_role != NAMED_GRAPH_LIBRARY_JSON_ROLE:
            raise ValueError("Unexpected named graph library json_role.")
        if isinstance(self.revision, bool) or not isinstance(
            self.revision,
            int,
        ):
            raise TypeError("Named graph library revision must be an integer.")
        if self.revision < 0:
            raise ValueError(
                "Named graph library revision must be non-negative."
            )
        artifacts = tuple(self.artifacts or ())
        if len(artifacts) > NAMED_GRAPH_LIBRARY_MAX_ITEMS:
            raise ValueError("Named graph library exceeds its item budget.")
        if any(
            not isinstance(item, CVPanelCompiledArtifact)
            for item in artifacts
        ):
            raise TypeError(
                "Named graph library requires compiled artifact snapshots."
            )
        if any(item.spec_kind != "method_graph" for item in artifacts):
            raise ValueError("Named graph library accepts processing graphs only.")
        refs = tuple(item.artifact_ref for item in artifacts)
        names = tuple(item.artifact_name.casefold() for item in artifacts)
        if len(refs) != len(set(refs)) or len(names) != len(set(names)):
            raise ValueError(
                "Named graph library contains duplicate identities."
            )
        ordered = tuple(
            sorted(
                artifacts,
                key=lambda item: (
                    item.artifact_name.casefold(),
                    item.artifact_ref,
                ),
            )
        )
        object.__setattr__(self, "project_id", project_id)
        object.__setattr__(self, "artifacts", ordered)
        if len(_canonical_bytes(self.to_dict())) > (
            NAMED_GRAPH_LIBRARY_MAX_BYTES
        ):
            raise ValueError("Named graph library exceeds its byte budget.")

    def _content_payload(self) -> dict[str, Any]:
        return {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "revision": self.revision,
            "artifacts": [item.to_dict() for item in self.artifacts],
        }

    @property
    def content_digest(self) -> str:
        return hashlib.sha256(
            _canonical_bytes(self._content_payload())
        ).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            **self._content_payload(),
            "content_digest": self.content_digest,
        }

    def with_artifact(
        self,
        artifact: CVPanelCompiledArtifact,
        *,
        overwrite: bool = False,
    ) -> "NamedGraphArtifactLibrary":
        if not isinstance(artifact, CVPanelCompiledArtifact):
            raise TypeError("artifact must be a compiled artifact snapshot.")
        if artifact.spec_kind != "method_graph":
            raise ValueError("Only processing graph artifacts are supported.")
        key = artifact.artifact_name.casefold()
        existing = next(
            (
                item
                for item in self.artifacts
                if item.artifact_name.casefold() == key
            ),
            None,
        )
        if existing is not None:
            if existing == artifact:
                return self
            if not overwrite:
                raise FileExistsError(
                    "A named graph artifact with this name already exists."
                )
            artifacts = tuple(
                artifact
                if item.artifact_name.casefold() == key
                else item
                for item in self.artifacts
            )
        else:
            if len(self.artifacts) >= NAMED_GRAPH_LIBRARY_MAX_ITEMS:
                raise ValueError(
                    "Named graph library is full; no artifact was evicted."
                )
            artifacts = (*self.artifacts, artifact)
        return NamedGraphArtifactLibrary(
            project_id=self.project_id,
            revision=self.revision + 1,
            artifacts=artifacts,
        )

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "NamedGraphArtifactLibrary":
        if not isinstance(value, Mapping):
            raise TypeError("Named graph library must be an object.")
        payload = dict(value)
        expected = {
            "json_role",
            "schema_version",
            "project_id",
            "revision",
            "artifacts",
            "content_digest",
        }
        if set(payload) != expected:
            raise ValueError("Named graph library keys are invalid.")
        if isinstance(payload["revision"], bool) or not isinstance(
            payload["revision"],
            int,
        ):
            raise TypeError("Named graph library revision must be an integer.")
        raw_artifacts = payload["artifacts"]
        if not isinstance(raw_artifacts, list):
            raise TypeError("Named graph library artifacts must be a list.")
        library = cls(
            project_id=payload["project_id"],
            revision=payload["revision"],
            artifacts=tuple(
                CVPanelCompiledArtifact.from_mapping(item)
                for item in raw_artifacts
            ),
            schema_version=payload["schema_version"],
            json_role=payload["json_role"],
        )
        supplied = _require_digest(
            "content_digest",
            payload["content_digest"],
        )
        if supplied != library.content_digest:
            raise NamedGraphArtifactIntegrityError(
                "Named graph library content digest mismatch."
            )
        return library


@dataclass(frozen=True, slots=True)
class NamedGraphArtifactLoadResult:
    library: NamedGraphArtifactLibrary | None = None
    artifact_ref: str = ""
    content_hash: str = ""
    error: str = ""


def write_named_graph_project_artifact(
    *,
    artifact_store: ArtifactStore,
    library_payload: Mapping[str, Any],
    project_id: str,
) -> dict[str, Any]:
    try:
        library = NamedGraphArtifactLibrary.from_mapping(library_payload)
    except Exception as exc:
        raise NamedGraphArtifactIntegrityError(
            "Named graph library state is invalid."
        ) from exc
    if library.project_id != str(project_id or "").strip():
        raise NamedGraphArtifactIntegrityError(
            "Named graph library belongs to another project."
        )
    encoded = _canonical_bytes(library.to_dict())
    if len(encoded) > NAMED_GRAPH_LIBRARY_MAX_BYTES:
        raise NamedGraphArtifactIntegrityError(
            "Named graph library exceeds its byte budget."
        )
    current_digest = artifact_store.current_digest(
        NAMED_GRAPH_LIBRARY_ARTIFACT_REF
    )
    if current_digest is None:
        record = artifact_store.write_bytes(
            NAMED_GRAPH_LIBRARY_ARTIFACT_REF,
            encoded,
            media_type="application/json",
            file_ext="json",
            producer="selector.cv_named_graph_artifacts",
        )
    else:
        record = artifact_store.replace_bytes(
            NAMED_GRAPH_LIBRARY_ARTIFACT_REF,
            encoded,
            expected_current_digest=current_digest,
            media_type="application/json",
            file_ext="json",
            producer="selector.cv_named_graph_artifacts",
        )
    return {
        "artifact_ref": record.artifact_ref,
        "content_hash": record.content_sha256.removeprefix("sha256:"),
        "content_digest": library.content_digest,
        "schema_version": library.schema_version,
        "artifact_count": len(library.artifacts),
        "revision": library.revision,
    }


def load_named_graph_project_artifact(
    *,
    project_payload: Mapping[str, Any],
    project_dir: str,
    artifact_root_rel: str,
) -> NamedGraphArtifactLoadResult:
    raw_ref = project_payload.get(NAMED_GRAPH_LIBRARY_PROJECT_FIELD)
    if raw_ref is None:
        return NamedGraphArtifactLoadResult()
    if not isinstance(raw_ref, Mapping):
        return NamedGraphArtifactLoadResult(
            error="named_graph_project_ref_invalid"
        )
    artifact_ref = str(raw_ref.get("artifact_ref") or "").strip()
    content_hash = str(raw_ref.get("content_hash") or "").strip()
    try:
        if {str(key) for key in raw_ref} != _PROJECT_REF_KEYS:
            raise NamedGraphArtifactIntegrityError(
                "Named graph project ref keys are invalid."
            )
        if artifact_ref != NAMED_GRAPH_LIBRARY_ARTIFACT_REF:
            raise NamedGraphArtifactIntegrityError(
                "Named graph artifact ref is unsupported."
            )
        content_hash = _require_digest("content_hash", content_hash)
        content_digest = _require_digest(
            "content_digest",
            raw_ref.get("content_digest"),
        )
        if raw_ref.get("schema_version") != (
            NAMED_GRAPH_LIBRARY_SCHEMA_VERSION
        ):
            raise NamedGraphArtifactIntegrityError(
                "Named graph library schema is unsupported."
            )
        artifact_count = raw_ref.get("artifact_count")
        revision = raw_ref.get("revision")
        if (
            isinstance(artifact_count, bool)
            or not isinstance(artifact_count, int)
            or not 0 <= artifact_count <= NAMED_GRAPH_LIBRARY_MAX_ITEMS
            or isinstance(revision, bool)
            or not isinstance(revision, int)
            or revision < 0
        ):
            raise NamedGraphArtifactIntegrityError(
                "Named graph project ref counters are invalid."
            )
        root = resolve_project_path(project_dir, artifact_root_rel)
        if root is None:
            raise NamedGraphArtifactIntegrityError(
                "Project artifact root is unavailable."
            )
        path = ArtifactStore(root).resolve_ref(artifact_ref)
        if path.stat().st_size > NAMED_GRAPH_LIBRARY_MAX_BYTES:
            raise NamedGraphArtifactIntegrityError(
                "Named graph library exceeds its byte budget."
            )
        encoded = path.read_bytes()
        if hashlib.sha256(encoded).hexdigest() != content_hash:
            raise NamedGraphArtifactIntegrityError(
                "Named graph artifact content hash mismatch."
            )
        decoded = json.loads(encoded.decode("utf-8"))
        library = NamedGraphArtifactLibrary.from_mapping(decoded)
        if library.project_id != _project_id(project_payload):
            raise NamedGraphArtifactIntegrityError(
                "Named graph project identity mismatch."
            )
        if (
            library.content_digest != content_digest
            or len(library.artifacts) != artifact_count
            or library.revision != revision
        ):
            raise NamedGraphArtifactIntegrityError(
                "Named graph project ref metadata mismatch."
            )
        return NamedGraphArtifactLoadResult(
            library=library,
            artifact_ref=artifact_ref,
            content_hash=content_hash,
        )
    except Exception as exc:
        return NamedGraphArtifactLoadResult(
            artifact_ref=artifact_ref,
            content_hash=content_hash,
            error=(
                str(exc)
                if isinstance(exc, NamedGraphArtifactIntegrityError)
                else f"Named graph artifact read failed ({exc})."
            ),
        )


class SelectorProjectNamedGraphArtifactPort:
    """CV recipe dependency backed by the active Selector project owner."""

    def __init__(self, data_manager: object) -> None:
        if data_manager is None:
            raise TypeError("data_manager is required.")
        self._data_manager = data_manager

    def list_compiled_artifacts(
        self,
    ) -> tuple[CVPanelCompiledArtifact, ...]:
        return self._library().artifacts

    def capture_compiled_artifact(
        self,
        artifact_ref: str,
    ) -> CVPanelCompiledArtifact:
        normalized = str(artifact_ref or "").strip()
        matches = tuple(
            item
            for item in self._library().artifacts
            if item.artifact_ref == normalized
        )
        if len(matches) != 1:
            raise RuntimeError(
                "Named graph artifact ref is stale or unavailable."
            )
        return matches[0]

    def publish_compiled_artifact(
        self,
        artifact: CVPanelCompiledArtifact,
        *,
        overwrite: bool = False,
    ) -> CVPanelCompiledArtifact:
        project_id, store = self._active_owner()
        library = self._library(project_id=project_id)
        updated = library.with_artifact(
            artifact,
            overwrite=overwrite,
        )
        project_ref = write_named_graph_project_artifact(
            artifact_store=store,
            library_payload=updated.to_dict(),
            project_id=project_id,
        )
        setter = getattr(
            self._data_manager,
            "set_current_named_graph_artifact_library_state",
            None,
        )
        if not callable(setter):
            raise RuntimeError(
                "Selector project owner has no named graph artifact seam."
            )
        setter(
            payload=updated.to_dict(),
            artifact_ref=project_ref["artifact_ref"],
            content_hash=project_ref["content_hash"],
            error="",
        )
        trigger = getattr(self._data_manager, "trigger_auto_save", None)
        if callable(trigger):
            trigger()
        return self.capture_compiled_artifact(artifact.artifact_ref)

    def _state(self) -> dict[str, Any]:
        getter = getattr(
            self._data_manager,
            "get_current_named_graph_artifact_library_state",
            None,
        )
        if not callable(getter):
            raise RuntimeError(
                "Selector project owner has no named graph artifact seam."
            )
        state = getter()
        if not isinstance(state, Mapping):
            raise RuntimeError("Named graph artifact state is invalid.")
        error = str(state.get("error") or "").strip()
        if error:
            raise NamedGraphArtifactIntegrityError(error)
        return dict(state)

    def _library(
        self,
        *,
        project_id: str = "",
    ) -> NamedGraphArtifactLibrary:
        state = self._state()
        resolved_project_id = str(
            project_id
            or getattr(self._data_manager, "current_project_id", "")
            or ""
        ).strip()
        raw = state.get("payload")
        if not raw:
            return NamedGraphArtifactLibrary(
                project_id=resolved_project_id
            )
        if not isinstance(raw, Mapping):
            raise NamedGraphArtifactIntegrityError(
                "Named graph artifact state must be an object."
            )
        library = NamedGraphArtifactLibrary.from_mapping(raw)
        if library.project_id != resolved_project_id:
            raise NamedGraphArtifactIntegrityError(
                "Named graph library belongs to another project."
            )
        return library

    def _active_owner(self) -> tuple[str, ArtifactStore]:
        project_id = str(
            getattr(self._data_manager, "current_project_id", "") or ""
        ).strip()
        project_dir = str(
            getattr(self._data_manager, "current_project_dir", "") or ""
        ).strip()
        artifact_root_rel = str(
            getattr(
                self._data_manager,
                "current_artifact_root_rel",
                "",
            )
            or ""
        ).strip()
        root = resolve_project_path(project_dir, artifact_root_rel)
        if not project_id or root is None:
            raise RuntimeError(
                "Save the project before publishing a named graph artifact."
            )
        return project_id, ArtifactStore(root)


__all__ = [
    "NAMED_GRAPH_LIBRARY_ARTIFACT_REF",
    "NAMED_GRAPH_LIBRARY_PROJECT_FIELD",
    "NAMED_GRAPH_LIBRARY_SCHEMA_VERSION",
    "NamedGraphArtifactIntegrityError",
    "NamedGraphArtifactLibrary",
    "NamedGraphArtifactLoadResult",
    "SelectorProjectNamedGraphArtifactPort",
    "load_named_graph_project_artifact",
    "write_named_graph_project_artifact",
]
