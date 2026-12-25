"""Project-owned persistence seam for Sequence experiment manifests."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable, Mapping

from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequencePresentationStatus,
)
from screen_selector.cv.sequences.experiment_manifest import (
    SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF,
    SEQUENCE_EXPERIMENT_LIBRARY_MAX_BYTES,
    SEQUENCE_EXPERIMENT_LIBRARY_SCHEMA_VERSION,
    SequenceExperimentLibrary,
    SequenceExperimentLibrarySnapshot,
    SequenceExperimentManifest,
)

from project_core.storage import ArtifactStore
from .project_cv_store import resolve_project_path
from screph_process.messages import translate


SEQUENCE_EXPERIMENT_PROJECT_FIELD = "sequence_experiment_library"
_PROJECT_REF_KEYS = {
    "artifact_ref",
    "content_hash",
    "content_digest",
    "schema_version",
    "experiment_count",
    "revision",
}


class SequenceExperimentArtifactIntegrityError(RuntimeError):
    """The project points at an invalid or incompatible experiment artifact."""


@dataclass(frozen=True, slots=True)
class SequenceExperimentArtifactLoadResult:
    library: SequenceExperimentLibrary | None = None
    artifact_ref: str = ""
    content_hash: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _artifact_json_bytes(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(payload),
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        default=str,
    ).encode("utf-8")


def _require_artifact_byte_budget(payload: Mapping[str, Any]) -> None:
    if len(_artifact_json_bytes(payload)) > (
        SEQUENCE_EXPERIMENT_LIBRARY_MAX_BYTES
    ):
        raise SequenceExperimentArtifactIntegrityError(
            "Sequence experiment artifact exceeds its byte budget."
        )


def _require_digest(name: str, value: object) -> str:
    normalized = str(value or "").strip().lower()
    if len(normalized) != 64 or any(
        character not in "0123456789abcdef" for character in normalized
    ):
        raise SequenceExperimentArtifactIntegrityError(
            f"{name} must be a lowercase sha256 digest."
        )
    return normalized


def _project_id(project_payload: Mapping[str, Any]) -> str:
    project_info = project_payload.get("project_info")
    if not isinstance(project_info, Mapping):
        return ""
    return str(project_info.get("project_id") or "").strip()


def write_sequence_experiment_project_artifact(
    *,
    artifact_store: ArtifactStore,
    library_payload: Mapping[str, Any],
    project_id: str,
) -> dict[str, Any]:
    """Validate and write the one bounded library into the owner staging root."""

    try:
        library = SequenceExperimentLibrary.from_mapping(library_payload)
    except Exception as exc:
        raise SequenceExperimentArtifactIntegrityError(
            "Sequence experiment library state is invalid."
        ) from exc
    if library.project_id != str(project_id or "").strip():
        raise SequenceExperimentArtifactIntegrityError(
            "Sequence experiment library belongs to another project."
        )
    _require_artifact_byte_budget(library.to_dict())
    current_digest = artifact_store.current_digest(
        SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF
    )
    if current_digest is None:
        record = artifact_store.write_json(
            SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF,
            library.to_dict(),
            producer="selector.sequence_experiments",
        )
    else:
        record = artifact_store.replace_json(
            SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF,
            library.to_dict(),
            expected_current_digest=current_digest,
            producer="selector.sequence_experiments",
        )
    return {
        "artifact_ref": record.artifact_ref,
        "content_hash": record.content_sha256.removeprefix("sha256:"),
        "content_digest": library.content_digest,
        "schema_version": library.schema_version,
        "experiment_count": len(library.experiments),
        "revision": library.revision,
    }


def load_sequence_experiment_project_artifact(
    *,
    project_payload: Mapping[str, Any],
    project_dir: str,
    artifact_root_rel: str,
) -> SequenceExperimentArtifactLoadResult:
    """Follow only the explicit project ref and reject every mismatch."""

    raw_ref = project_payload.get(SEQUENCE_EXPERIMENT_PROJECT_FIELD)
    if raw_ref is None:
        return SequenceExperimentArtifactLoadResult()
    if not isinstance(raw_ref, Mapping):
        return SequenceExperimentArtifactLoadResult(
            error="sequence_experiment_project_ref_invalid"
        )
    try:
        actual_keys = {str(key) for key in raw_ref}
        if actual_keys != _PROJECT_REF_KEYS:
            raise SequenceExperimentArtifactIntegrityError(
                "Sequence experiment project ref keys are invalid."
            )
        artifact_ref = str(raw_ref.get("artifact_ref") or "").strip()
        if artifact_ref != SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF:
            raise SequenceExperimentArtifactIntegrityError(
                "Sequence experiment artifact ref is unsupported."
            )
        content_hash = _require_digest(
            "content_hash",
            raw_ref.get("content_hash"),
        )
        content_digest = _require_digest(
            "content_digest",
            raw_ref.get("content_digest"),
        )
        if (
            raw_ref.get("schema_version")
            != SEQUENCE_EXPERIMENT_LIBRARY_SCHEMA_VERSION
        ):
            raise SequenceExperimentArtifactIntegrityError(
                "Sequence experiment library schema is unsupported."
            )
        experiment_count = raw_ref.get("experiment_count")
        revision = raw_ref.get("revision")
        if (
            isinstance(experiment_count, bool)
            or not isinstance(experiment_count, int)
            or experiment_count < 0
            or isinstance(revision, bool)
            or not isinstance(revision, int)
            or revision < 0
        ):
            raise SequenceExperimentArtifactIntegrityError(
                "Sequence experiment project ref counters are invalid."
            )
        artifact_root = resolve_project_path(
            project_dir,
            artifact_root_rel,
        )
        if artifact_root is None:
            raise SequenceExperimentArtifactIntegrityError(
                "Project artifact root is unavailable."
            )
        store = ArtifactStore(artifact_root)
        artifact_path = store.resolve_ref(artifact_ref)
        if artifact_path.stat().st_size > (
            SEQUENCE_EXPERIMENT_LIBRARY_MAX_BYTES
        ):
            raise SequenceExperimentArtifactIntegrityError(
                "Sequence experiment artifact exceeds its byte budget."
            )
        encoded = artifact_path.read_bytes()
        if len(encoded) > SEQUENCE_EXPERIMENT_LIBRARY_MAX_BYTES:
            raise SequenceExperimentArtifactIntegrityError(
                "Sequence experiment artifact exceeds its byte budget."
            )
        if _sha256_bytes(encoded) != content_hash:
            raise SequenceExperimentArtifactIntegrityError(
                "Sequence experiment artifact content hash mismatch."
            )
        decoded = json.loads(encoded.decode("utf-8"))
        if not isinstance(decoded, Mapping):
            raise SequenceExperimentArtifactIntegrityError(
                "Sequence experiment artifact must contain a JSON object."
            )
        library = SequenceExperimentLibrary.from_mapping(decoded)
        if library.project_id != _project_id(project_payload):
            raise SequenceExperimentArtifactIntegrityError(
                "Sequence experiment artifact project identity mismatch."
            )
        if (
            library.content_digest != content_digest
            or len(library.experiments) != experiment_count
            or library.revision != revision
        ):
            raise SequenceExperimentArtifactIntegrityError(
                "Sequence experiment project ref metadata mismatch."
            )
        return SequenceExperimentArtifactLoadResult(
            library=library,
            artifact_ref=artifact_ref,
            content_hash=content_hash,
        )
    except Exception as exc:
        return SequenceExperimentArtifactLoadResult(
            artifact_ref=str(raw_ref.get("artifact_ref") or "").strip(),
            content_hash=str(raw_ref.get("content_hash") or "").strip(),
            error=(
                str(exc)
                if isinstance(
                    exc,
                    SequenceExperimentArtifactIntegrityError,
                )
                else f"Sequence experiment artifact read failed ({exc})."
            ),
        )


class SelectorSequenceExperimentPersistenceAdapter:
    """Sequence port backed by the current Selector project artifact owner."""

    def __init__(
        self,
        data_manager: object,
        *,
        current_project_ref: Callable[[], str],
    ) -> None:
        self._data_manager = data_manager
        self._current_project_ref = current_project_ref

    def issue_experiment_read(self, context: SequenceContext, experiment_id: str):
        """Issue revocable read rights from our verified library, never a caller manifest."""
        from screen_selector.cv.sequences.adapters.experiment_read import SequenceExperimentReadScope
        from screen_selector.cv.sequences.adapters.experiment_validation import validate_manifest_run
        from screen_selector.cv.temporal.immutable_read import _issue_immutable_read_authority

        unavailable = self._project_unavailable(context)
        if unavailable is not None:
            raise LookupError(unavailable.message)
        fingerprint, library = self._verified_read_library()
        manifest = next((item for item in library.experiments if item.experiment_id == experiment_id), None)
        if manifest is None:
            raise LookupError("Experiment is not in the current verified project library.")
        if not _same_project_ref(manifest.project_ref, context.project_ref):
            raise LookupError("Saved experiment belongs to another project path; Save As is not a read grant.")
        generation = getattr(getattr(self._data_manager, "canvas_controller", None), "_project_generation", None)
        if type(generation) is not int or generation != context.project_revision:
            raise LookupError("Current project binding is unavailable or changed.")

        def validate_current(binding):
            current_generation = getattr(getattr(self._data_manager, "canvas_controller", None), "_project_generation", None)
            current_fingerprint, current_library = self._verified_read_library()
            if (current_generation != generation or current_fingerprint != fingerprint
                    or not any(item.experiment_id == manifest.experiment_id for item in current_library.experiments)):
                raise LookupError("Immutable experiment read authority was revoked by project/library change.")
            if binding is not None and (binding.project_generation != generation
                    or not _same_project_ref(binding.project_ref, context.project_ref)):
                raise LookupError("Immutable experiment read authority belongs to another active binding.")

        authority = _issue_immutable_read_authority(
            run_ids=(manifest.baseline.run_id, manifest.candidate.run_id),
            validate_current=validate_current,
            validate_run=lambda query, run_id: validate_manifest_run(query, manifest, run_id),
        )
        authority.assert_current()
        return SequenceExperimentReadScope(manifest, authority, context.digest)

    def _verified_read_library(self):
        """Read back the exact artifact named by the current owner's loaded state."""
        state = self._state()
        if state.get("error"):
            raise SequenceExperimentArtifactIntegrityError(str(state["error"]))
        library = self._library_from_state(state)
        project_ref = str(self._current_project_ref() or "").strip()
        if not project_ref or not state.get("artifact_ref") or not state.get("content_hash"):
            raise SequenceExperimentArtifactIntegrityError("Saved experiment library is not published.")
        project_dir = str(getattr(self._data_manager, "current_project_dir", "") or "")
        artifact_root = str(getattr(self._data_manager, "current_artifact_root_rel", "") or "")
        loaded = load_sequence_experiment_project_artifact(
            project_payload={"project_info": {"project_id": library.project_id},
                SEQUENCE_EXPERIMENT_PROJECT_FIELD: {
                    "artifact_ref": state["artifact_ref"], "content_hash": state["content_hash"],
                    "content_digest": library.content_digest, "schema_version": library.schema_version,
                    "experiment_count": len(library.experiments), "revision": library.revision,
                }},
            project_dir=project_dir, artifact_root_rel=artifact_root,
        )
        if loaded.error or loaded.library is None or loaded.library != library:
            raise SequenceExperimentArtifactIntegrityError(loaded.error or "Experiment library changed after project load.")
        normalized = lambda value: os.path.normcase(str(Path(value).resolve(strict=False)))
        return (library.project_id, normalized(project_ref), normalized(project_dir), artifact_root,
                library.content_digest, library.revision, loaded.content_hash), library

    def load(
        self,
        context: SequenceContext,
    ) -> SequenceExperimentLibrarySnapshot:
        unavailable = self._project_unavailable(context)
        if unavailable is not None:
            return unavailable
        state = self._state()
        error = str(state.get("error") or "").strip()
        if error:
            return SequenceExperimentLibrarySnapshot(
                status=SequencePresentationStatus.FAILED,
                artifact_ref=str(state.get("artifact_ref") or ""),
                issue_codes=("sequence_experiment_library_integrity_failed",),
                message=error,
            )
        try:
            library = self._library_from_state(state)
        except Exception as exc:
            return SequenceExperimentLibrarySnapshot(
                status=SequencePresentationStatus.FAILED,
                issue_codes=("sequence_experiment_library_invalid",),
                message=translate(
                    "SelectorMessages",
                    "Experiment manifest недоступен ({exc}).",
                ).format(exc=exc),
            )
        return self._snapshot(
            library,
            artifact_ref=str(state.get("artifact_ref") or ""),
            content_hash=str(state.get("content_hash") or ""),
            message=(
                translate(
                    "SelectorMessages",
                    "Project artifact содержит {count} exploratory experiment(s).",
                ).format(count=len(library.experiments))
                if library.experiments
                else translate("SelectorMessages", "В проекте ещё нет сохранённых experiments.")
            ),
        )

    def save(
        self,
        context: SequenceContext,
        manifest: SequenceExperimentManifest,
    ) -> SequenceExperimentLibrarySnapshot:
        unavailable = self._project_unavailable(context)
        if unavailable is not None:
            return unavailable
        if not isinstance(manifest, SequenceExperimentManifest):
            raise TypeError(
                "manifest must be a SequenceExperimentManifest."
            )
        if (
            manifest.project_ref != context.project_ref
            or manifest.project_revision != context.project_revision
            or manifest.timeline_id != context.timeline_id
            or manifest.timeline_revision != context.timeline_revision
        ):
            return SequenceExperimentLibrarySnapshot(
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=("sequence_experiment_context_changed",),
                message=(
                    "Project/timeline revision changed before experiment "
                    "publication."
                ),
            )
        state = self._state()
        if str(state.get("error") or "").strip():
            return SequenceExperimentLibrarySnapshot(
                status=SequencePresentationStatus.FAILED,
                issue_codes=("sequence_experiment_library_integrity_failed",),
                message=str(state.get("error") or ""),
            )
        try:
            library = self._library_from_state(state)
            updated = library.with_manifest(manifest)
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
            artifact_root = resolve_project_path(
                project_dir,
                artifact_root_rel,
            )
            if artifact_root is None:
                raise RuntimeError("Project artifact root is unavailable.")
            _require_artifact_byte_budget(updated.to_dict())
            artifact_store = ArtifactStore(artifact_root)
            current_digest = artifact_store.current_digest(
                SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF
            )
            if current_digest is None:
                record = artifact_store.write_json(
                    SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF,
                    updated.to_dict(),
                    producer="selector.sequence_experiments",
                )
            else:
                record = artifact_store.replace_json(
                    SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF,
                    updated.to_dict(),
                    expected_current_digest=current_digest,
                    producer="selector.sequence_experiments",
                )
            setter = getattr(
                self._data_manager,
                "set_current_sequence_experiment_library_state",
                None,
            )
            if not callable(setter):
                raise RuntimeError(
                    "Selector project owner has no Sequence artifact seam."
                )
            setter(
                payload=updated.to_dict(),
                artifact_ref=record.artifact_ref,
                content_hash=record.content_sha256.removeprefix("sha256:"),
                error="",
            )
        except Exception as exc:
            return SequenceExperimentLibrarySnapshot(
                status=SequencePresentationStatus.FAILED,
                issue_codes=("sequence_experiment_library_write_failed",),
                message=translate(
                    "SelectorMessages",
                    "Experiment manifest не сохранён ({exc}).",
                ).format(exc=exc),
            )

        trigger_autosave = getattr(
            self._data_manager,
            "trigger_auto_save",
            None,
        )
        autosave_error = ""
        if callable(trigger_autosave):
            try:
                trigger_autosave()
            except Exception as exc:
                autosave_error = str(exc)
        if autosave_error:
            return self._snapshot(
                updated,
                artifact_ref=record.artifact_ref,
                content_hash=record.content_sha256.removeprefix("sha256:"),
                status=SequencePresentationStatus.PARTIAL,
                issue_codes=("sequence_experiment_autosave_failed",),
                message=(
                    translate(
                        "SelectorMessages",
                        "Experiment artifact записан, но autosave project ref не запущен "
                        "({autosave_error}).",
                    ).format(autosave_error=autosave_error)
                ),
            )
        return self._snapshot(
            updated,
            artifact_ref=record.artifact_ref,
            content_hash=record.content_sha256.removeprefix("sha256:"),
            message=(
                translate(
                    "SelectorMessages",
                    "Experiment {value}… записан в project artifacts; project ref будет "
                    "зафиксирован текущим Save/autosave lifecycle.",
                ).format(value=manifest.experiment_id[:20])
            ),
        )

    def _project_unavailable(
        self,
        context: SequenceContext,
    ) -> SequenceExperimentLibrarySnapshot | None:
        current_ref = str(self._current_project_ref() or "").strip()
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
        if (
            not current_ref
            or current_ref.startswith("runtime-project:")
            or not project_dir
            or not artifact_root_rel
        ):
            return SequenceExperimentLibrarySnapshot(
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=("sequence_experiment_project_not_saved",),
                message=(
                    translate(
                        "SelectorMessages",
                        "Сначала сохраните проект: durable experiment требует project "
                        "artifact root.",
                    )
                ),
            )
        if not _same_project_ref(current_ref, context.project_ref):
            return SequenceExperimentLibrarySnapshot(
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=("sequence_experiment_project_context_mismatch",),
                message=translate(
                    "SelectorMessages",
                    "Sequence context больше не совпадает с проектом.",
                ),
            )
        return None

    def _state(self) -> dict[str, Any]:
        getter = getattr(
            self._data_manager,
            "get_current_sequence_experiment_library_state",
            None,
        )
        if not callable(getter):
            return {
                "error": (
                    "Selector project owner has no Sequence artifact seam."
                )
            }
        value = getter()
        return dict(value) if isinstance(value, Mapping) else {}

    def _library_from_state(
        self,
        state: Mapping[str, Any],
    ) -> SequenceExperimentLibrary:
        raw_payload = state.get("payload")
        project_id = str(
            getattr(self._data_manager, "current_project_id", "") or ""
        ).strip()
        if not project_id:
            raise RuntimeError("Current Selector project has no identity.")
        if not raw_payload:
            return SequenceExperimentLibrary(project_id=project_id)
        if not isinstance(raw_payload, Mapping):
            raise TypeError("Experiment library state must be a mapping.")
        library = SequenceExperimentLibrary.from_mapping(raw_payload)
        if library.project_id != project_id:
            raise ValueError(
                "Experiment library belongs to another Selector project."
            )
        return library

    @staticmethod
    def _snapshot(
        library: SequenceExperimentLibrary,
        *,
        artifact_ref: str,
        content_hash: str,
        status: SequencePresentationStatus | None = None,
        issue_codes: tuple[str, ...] = (),
        message: str = "",
    ) -> SequenceExperimentLibrarySnapshot:
        resolved_status = status or (
            SequencePresentationStatus.READY
            if library.experiments
            else SequencePresentationStatus.EMPTY
        )
        return SequenceExperimentLibrarySnapshot(
            status=resolved_status,
            experiments=library.experiments,
            artifact_ref=artifact_ref,
            content_hash=content_hash,
            issue_codes=issue_codes,
            message=message,
        )


def _same_project_ref(left: str, right: str) -> bool:
    left_text = str(left or "").strip()
    right_text = str(right or "").strip()
    if not left_text or not right_text:
        return False
    try:
        return os.path.normcase(
            str(Path(left_text).resolve(strict=False))
        ) == os.path.normcase(str(Path(right_text).resolve(strict=False)))
    except (OSError, ValueError):
        return left_text == right_text


__all__ = [
    "SEQUENCE_EXPERIMENT_PROJECT_FIELD",
    "SelectorSequenceExperimentPersistenceAdapter",
    "SequenceExperimentArtifactIntegrityError",
    "SequenceExperimentArtifactLoadResult",
    "load_sequence_experiment_project_artifact",
    "write_sequence_experiment_project_artifact",
]
