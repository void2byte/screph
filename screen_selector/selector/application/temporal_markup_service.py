"""Selector transaction and persistence authority for temporal markup."""

from __future__ import annotations

import json
import os
import hashlib
import logging
from dataclasses import dataclass, replace
from pathlib import Path
from threading import RLock
from typing import Callable, Final, Mapping
from utils.file_publication import write_json_atomic

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.temporal_markup import (
    TemporalElementMembership,
    TemporalIdentityLineage,
    TemporalTrack,
    TemporalTrackObservation,
)
from screph_process.messages import QT_TRANSLATE_NOOP, translate

_logger = logging.getLogger(__name__)

SCHEMA_VERSION = 2
_TEMPORAL_MARKUP_SUFFIX: Final[str] = ".temporal-markup.json"
TEMPORAL_MARKUP_PROJECT_FIELD: Final[str] = "temporal_markup"
TEMPORAL_MARKUP_PROJECT_REF_SCHEMA_VERSION: Final[str] = (
    "selector-temporal-markup-ref.v1"
)


def _decode_temporal_markup_payload(
    payload: bytes,
    *,
    source: str,
) -> tuple[dict, int, tuple[TemporalTrack, ...]]:
    if not isinstance(payload, bytes):
        raise TypeError("Temporal markup payload must be bytes.")
    try:
        decoded = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid temporal markup sidecar: {source}") from exc
    if not isinstance(decoded, dict):
        raise ValueError(
            f"Temporal markup sidecar root must be an object: {source}"
        )
    if str(decoded.get("json_role") or "") != "selector_temporal_markup":
        raise ValueError(f"Invalid temporal markup json_role: {source}")
    raw_schema_version = decoded.get("schema_version")
    if (
        isinstance(raw_schema_version, bool)
        or not isinstance(raw_schema_version, int)
        or raw_schema_version != SCHEMA_VERSION
    ):
        raise ValueError(f"Unsupported temporal markup schema version: {source}")
    raw_revision = decoded.get("revision")
    if (
        isinstance(raw_revision, bool)
        or not isinstance(raw_revision, int)
        or raw_revision < 0
    ):
        raise ValueError(f"Invalid temporal markup revision: {source}")
    raw_tracks = decoded.get("tracks")
    if not isinstance(raw_tracks, list):
        raise ValueError(f"Temporal markup tracks must be an array: {source}")
    try:
        tracks = tuple(TemporalTrack.from_dict(item) for item in raw_tracks)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid temporal markup track payload: {source}") from exc
    track_ids = tuple(item.track_id for item in tracks)
    if len(set(track_ids)) != len(track_ids):
        raise ValueError(f"Temporal markup track ids must be unique: {source}")
    _validate_element_memberships(tracks)
    if "history" in decoded or "redo" in decoded:
        raise ValueError(
            f"Temporal markup sidecar contains removed embedded history: {source}"
        )
    return decoded, raw_revision, tracks


def temporal_markup_path(project_path: str | Path) -> Path:
    """Return the Selector-owned temporal sidecar for one project JSON."""

    path = Path(project_path)
    return path.with_name(f"{path.stem}{_TEMPORAL_MARKUP_SUFFIX}")


def read_temporal_markup_bytes(project_path: str | Path) -> bytes | None:
    """Read and fully validate one canonical temporal sidecar."""

    path = temporal_markup_path(project_path)
    if not path.exists():
        return None
    payload = path.read_bytes()
    _decode_temporal_markup_payload(payload, source=str(path))
    return payload


def build_temporal_markup_project_ref(
    destination_project_path: str | Path,
    payload: bytes | None,
) -> dict[str, object]:
    """Describe canonical sidecar presence without duplicating its data."""

    if payload is None:
        return {
            "schema_version": TEMPORAL_MARKUP_PROJECT_REF_SCHEMA_VERSION,
            "state": "empty",
            "sidecar_schema_version": SCHEMA_VERSION,
            "revision": 0,
        }
    _decoded, revision, _tracks = _decode_temporal_markup_payload(
        payload,
        source=str(temporal_markup_path(destination_project_path)),
    )
    return {
        "schema_version": TEMPORAL_MARKUP_PROJECT_REF_SCHEMA_VERSION,
        "state": "present",
        "sidecar_schema_version": SCHEMA_VERSION,
        "revision": revision,
        "artifact_ref": temporal_markup_path(destination_project_path).name,
        "content_hash": hashlib.sha256(payload).hexdigest(),
    }


def read_temporal_markup_project_payload(
    project_payload: Mapping[str, object],
    project_path: str | Path,
) -> bytes | None:
    """Resolve and verify the sidecar declared by a canonical project.

    The project reference is authoritative. An undeclared sidecar is not
    silently adopted by filename; a project with no reference may only have
    no temporal sidecar at all.
    """

    if not isinstance(project_payload, Mapping):
        raise TypeError("Canonical project payload must be a mapping.")
    if TEMPORAL_MARKUP_PROJECT_FIELD not in project_payload:
        sidecar_path = temporal_markup_path(project_path)
        if sidecar_path.exists():
            raise ValueError(
                "Canonical project does not declare its temporal markup sidecar."
            )
        return None
    descriptor = project_payload.get(TEMPORAL_MARKUP_PROJECT_FIELD)
    if not isinstance(descriptor, Mapping):
        raise ValueError("Temporal markup project reference must be an object.")
    schema_version = str(descriptor.get("schema_version") or "")
    if schema_version != TEMPORAL_MARKUP_PROJECT_REF_SCHEMA_VERSION:
        raise ValueError("Unsupported temporal markup project reference schema.")
    sidecar_schema_version = descriptor.get("sidecar_schema_version")
    if (
        isinstance(sidecar_schema_version, bool)
        or not isinstance(sidecar_schema_version, int)
        or sidecar_schema_version != SCHEMA_VERSION
    ):
        raise ValueError("Unsupported temporal markup sidecar reference schema.")
    revision = descriptor.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ValueError("Invalid temporal markup project reference revision.")

    state = str(descriptor.get("state") or "")
    sidecar_path = temporal_markup_path(project_path)
    if state == "empty":
        if revision != 0:
            raise ValueError(
                "Empty temporal markup project reference must have revision 0."
            )
        if sidecar_path.exists():
            raise ValueError(
                "Project declares empty temporal markup but a sidecar exists."
            )
        return None
    if state != "present":
        raise ValueError("Unsupported temporal markup project reference state.")

    expected_ref = sidecar_path.name
    if str(descriptor.get("artifact_ref") or "") != expected_ref:
        raise ValueError("Temporal markup artifact reference does not match project.")
    expected_hash = str(descriptor.get("content_hash") or "")
    if len(expected_hash) != 64 or any(
        character not in "0123456789abcdef" for character in expected_hash
    ):
        raise ValueError("Invalid temporal markup content hash.")
    payload = read_temporal_markup_bytes(project_path)
    if payload is None:
        raise ValueError("Declared temporal markup sidecar is missing.")
    actual_hash = hashlib.sha256(payload).hexdigest()
    if actual_hash != expected_hash:
        raise ValueError("Temporal markup sidecar content hash mismatch.")
    _decoded, actual_revision, _tracks = _decode_temporal_markup_payload(
        payload,
        source=str(sidecar_path),
    )
    if actual_revision != revision:
        raise ValueError("Temporal markup sidecar revision mismatch.")
    return payload


def write_temporal_markup_bytes(
    project_path: str | Path,
    payload: bytes | None,
) -> Path:
    """Atomically publish or remove one Selector-owned temporal sidecar."""

    path = temporal_markup_path(project_path)
    if payload is None:
        path.unlink(missing_ok=True)
        return path
    # Validate before publication so an autosave or Save As cannot create a
    # sidecar that the canonical temporal service would later reject.
    _decode_temporal_markup_payload(payload, source=str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary.write_bytes(payload)
        temporary.replace(path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return path


def sync_temporal_markup_sidecar(
    source_project_path: str | Path | None,
    destination_project_path: str | Path,
    *,
    payload_override: bytes | None | object = None,
    payload_is_overridden: bool = False,
) -> Path:
    """Copy the current temporal aggregate across an existing project boundary.

    ``payload_override`` is used by the immutable autosave snapshot.  The
    destination is cleared when the source has no temporal aggregate, avoiding
    stale sidecars after Save As or a fresh project.
    """

    if payload_is_overridden:
        payload = payload_override
    else:
        source = str(source_project_path or "").strip()
        payload = read_temporal_markup_bytes(source) if source else None
    destination = temporal_markup_path(destination_project_path)
    source = str(source_project_path or "").strip()
    if source and temporal_markup_path(source).resolve() == destination.resolve():
        return destination
    return write_temporal_markup_bytes(destination_project_path, payload)


@dataclass(frozen=True, slots=True)
class TemporalMarkupSnapshot:
    revision: int
    tracks: tuple[TemporalTrack, ...]

    def __post_init__(self) -> None:
        _validate_element_memberships(self.tracks)


def _validate_element_memberships(tracks: tuple[TemporalTrack, ...]) -> None:
    element_ids: set[str] = set()
    element_uuids: set[str] = set()
    for track in tracks:
        confirmed = [item for item in track.observations if item.element_membership is not None]
        if not confirmed:
            continue
        frame_counts: dict[tuple[str, str, int | None], int] = {}
        for item in track.observations:
            ref = item.source_frame_ref
            frame = (ref.asset_id, ref.asset_revision_id, ref.source_frame_ordinal)
            frame_counts[frame] = frame_counts.get(frame, 0) + 1
        for observation in confirmed:
            membership = observation.element_membership
            if membership.element_id in element_ids or membership.element_uuid in element_uuids:
                raise ValueError("An element can belong to only one temporal observation.")
            ref = observation.source_frame_ref
            frame = (ref.asset_id, ref.asset_revision_id, ref.source_frame_ordinal)
            if frame_counts[frame] != 1:
                raise ValueError("A confirmed element must have an unambiguous source frame within its track.")
            element_ids.add(membership.element_id)
            element_uuids.add(membership.element_uuid)


def _require_same_memberships(previous: TemporalTrack | None, updated: TemporalTrack) -> None:
    def memberships(track: TemporalTrack | None) -> dict[SourceFrameRef, TemporalElementMembership]:
        if track is None:
            return {}
        return {
            item.source_frame_ref: item.element_membership
            for item in track.observations
            if item.element_membership is not None
        }

    if memberships(previous) != memberships(updated):
        raise ValueError("Change element membership using its explicit temporal command.")


SnapshotListener = Callable[[TemporalMarkupSnapshot], None]
ElementLookup = Callable[[str], ScreenElement | None]


def _notify_snapshot(listeners: tuple[SnapshotListener, ...], snapshot: TemporalMarkupSnapshot) -> None:
    for listener in listeners:
        try:
            listener(snapshot)
        except Exception:
            _logger.exception("Temporal markup snapshot listener failed")


class TemporalMarkupRevisionConflict(RuntimeError):
    """Canonical temporal aggregate changed after a typed preview."""


class TemporalMarkupTrackConflict(TemporalMarkupRevisionConflict):
    """A touched track or protected observation changed after preview."""

    def __init__(self, message: str, *, issue_code: str) -> None:
        super().__init__(message)
        self.issue_code = str(issue_code or "").strip()
        if not self.issue_code:
            raise ValueError("Temporal track conflict issue_code is required.")


class TemporalMarkupProjectScopeError(RuntimeError):
    """A temporal service was requested outside the active project scope."""


class TemporalMarkupService:
    def __init__(self, project_path: str | Path) -> None:
        self.project_path = Path(project_path)
        self.path = temporal_markup_path(self.project_path)
        self._lock = RLock()
        self._project_history_service = None
        self._element_lookup: ElementLookup | None = None
        self._listeners: list[SnapshotListener] = []

    def bind_element_lookup(self, lookup: ElementLookup) -> None:
        """Use the active Selector document for explicit element confirmation."""
        if not callable(lookup):
            raise TypeError("Temporal membership requires an element lookup.")
        self._element_lookup = lookup

    def subscribe(self, callback: SnapshotListener) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(callback)

        def unsubscribe() -> None:
            with self._lock:
                if callback in self._listeners:
                    self._listeners.remove(callback)

        return unsubscribe

    def bind_project_history(self, service) -> None:
        """Attach the canonical project stack used by the selector window."""

        if (
            self._project_history_service is not None
            and self._project_history_service is not service
        ):
            raise TemporalMarkupProjectScopeError(
                "Temporal markup is already bound to another project history."
            )
        self._project_history_service = service

    def snapshot(self) -> TemporalMarkupSnapshot:
        if not self.path.exists():
            return TemporalMarkupSnapshot(0, ())
        _payload, revision, tracks = _decode_temporal_markup_payload(
            self.path.read_bytes(),
            source=str(self.path),
        )
        return TemporalMarkupSnapshot(revision, tracks)

    def apply_track(
        self,
        track: TemporalTrack,
        *,
        expected_revision: int,
    ) -> TemporalMarkupSnapshot:
        with self._lock:
            current = self.snapshot()
            if current.revision != int(expected_revision):
                raise TemporalMarkupRevisionConflict(
                    f"Temporal markup revision conflict: expected {expected_revision}, "
                    f"actual {current.revision}."
                )
            _require_same_memberships(
                next((item for item in current.tracks if item.track_id == track.track_id), None), track,
            )
            tracks = [item for item in current.tracks if item.track_id != track.track_id]
            tracks.append(track)
            updated = TemporalMarkupSnapshot(current.revision + 1, tuple(tracks))
            self._write(updated)
            self._record_project_history(current, updated, QT_TRANSLATE_NOOP(
                "HistoryEntry",
                "Изменить temporal track",
            ))
            return updated

    def apply_tracks(
        self,
        tracks: tuple[TemporalTrack, ...],
        *,
        expected_revision: int,
        expected_track_digests: tuple[tuple[str, str], ...] = (),
        expected_protected_observation_digests: tuple[
            tuple[str, str], ...
        ] = (),
        history_label: str | None = None,
    ) -> TemporalMarkupSnapshot:
        """Apply a reviewed batch under one lock, revision and undo command."""

        resolved = tuple(tracks or ())
        if not resolved:
            raise ValueError("Temporal track batch must not be empty.")
        if any(not isinstance(item, TemporalTrack) for item in resolved):
            raise TypeError("Temporal track batch contains an invalid track.")
        ids = tuple(item.track_id for item in resolved)
        if len(set(ids)) != len(ids):
            raise ValueError("Temporal track batch contains duplicate track ids.")
        if history_label is None:
            history_label = translate("SelectorMessages", "Изменить temporal tracks")
        label = str(history_label or "").strip()
        if not label:
            raise ValueError("Temporal track batch history label is required.")
        with self._lock:
            current = self.snapshot()
            current_by_id = {item.track_id: item for item in current.tracks}
            for track_id, expected_digest in tuple(
                expected_protected_observation_digests or ()
            ):
                actual_digest = _protected_observation_digest(
                    current_by_id.get(str(track_id))
                )
                if actual_digest != str(expected_digest):
                    raise TemporalMarkupTrackConflict(
                        "Protected temporal observations changed after batch "
                        f"preview: {track_id}",
                        issue_code=(
                            "temporal_tracking_protected_observations_changed"
                        ),
                    )
            for track_id, expected_digest in tuple(
                expected_track_digests or ()
            ):
                actual_digest = _temporal_track_digest(
                    current_by_id.get(str(track_id))
                )
                if actual_digest != str(expected_digest):
                    raise TemporalMarkupTrackConflict(
                        "Temporal track changed after batch preview: "
                        f"{track_id}",
                        issue_code="temporal_tracking_touched_track_changed",
                    )
            if current.revision != int(expected_revision):
                raise TemporalMarkupRevisionConflict(
                    f"Temporal markup revision conflict: expected {expected_revision}, "
                    f"actual {current.revision}."
                )
            for item in resolved:
                _require_same_memberships(current_by_id.get(item.track_id), item)
            replacements = {item.track_id: item for item in resolved}
            updated_tracks = [
                replacements.pop(item.track_id, item)
                for item in current.tracks
            ]
            updated_tracks.extend(
                item
                for item in resolved
                if item.track_id in replacements
            )
            updated = TemporalMarkupSnapshot(
                current.revision + 1,
                tuple(updated_tracks),
            )
            self._write(updated)
            self._record_project_history(current, updated, label)
            return updated

    def confirm_element_membership(
        self,
        track_id: str,
        source_frame_ref: SourceFrameRef,
        *,
        element_id: str,
        element_uuid: str,
        expected_revision: int,
    ) -> TemporalMarkupSnapshot:
        """Confirm a current authored element for one exact track observation."""
        membership = TemporalElementMembership(element_id, element_uuid)
        with self._lock:
            current, track = self._track_for_update(track_id, expected_revision)
            observation = self._exact_observation(track, source_frame_ref)
            if self._element_lookup is None:
                raise TemporalMarkupProjectScopeError("Temporal membership requires the active Selector document.")
            element = self._element_lookup(element_id)
            if not isinstance(element, ScreenElement) or element.id != element_id or element.uuid_val != element_uuid:
                raise LookupError("Temporal membership element identity changed or is missing.")
            frame = parse_source_frame_ref(element.properties.get("geometry_source_frame_ref"))
            if not observation.is_on_frame(frame):
                raise ValueError("Temporal membership element belongs to another source frame.")
            if sum(item.is_on_frame(frame) for item in track.observations) != 1:
                raise ValueError("Temporal membership observation has ambiguous source frame identity.")
            if observation.element_membership == membership:
                return current
            if observation.element_membership is not None:
                raise ValueError("Remove the existing temporal element membership before replacing it.")
            return self._change_membership(current, track, observation, membership, translate(
                "SelectorMessages",
                "Подтвердить элемент трека",
            ))

    def remove_element_membership(
        self,
        track_id: str,
        source_frame_ref: SourceFrameRef,
        *,
        element_id: str,
        element_uuid: str,
        expected_revision: int,
    ) -> TemporalMarkupSnapshot:
        """Remove only the specified confirmed identity, including an orphaned one."""
        membership = TemporalElementMembership(element_id, element_uuid)
        with self._lock:
            current, track = self._track_for_update(track_id, expected_revision)
            observation = self._exact_observation(track, source_frame_ref)
            if observation.element_membership != membership:
                raise LookupError("Temporal element membership changed or is missing.")
            return self._change_membership(current, track, observation, None, translate(
                "SelectorMessages",
                "Снять подтверждение элемента трека",
            ))

    @staticmethod
    def _exact_observation(
        track: TemporalTrack, source_frame_ref: SourceFrameRef,
    ) -> TemporalTrackObservation:
        observation = next(
            (item for item in track.observations if item.source_frame_ref == source_frame_ref), None,
        )
        if observation is None:
            raise LookupError("Temporal observation not found.")
        return observation

    def _change_membership(
        self,
        current: TemporalMarkupSnapshot,
        track: TemporalTrack,
        observation: TemporalTrackObservation,
        membership: TemporalElementMembership | None,
        label: str,
    ) -> TemporalMarkupSnapshot:
        confirmed = replace(observation, element_membership=membership)
        changed = replace(track, observations=tuple(
            confirmed if item.source_frame_ref == observation.source_frame_ref else item
            for item in track.observations
        ))
        updated = TemporalMarkupSnapshot(current.revision + 1, tuple(
            changed if item.track_id == track.track_id else item for item in current.tracks
        ))
        self._write(updated)
        self._record_project_history(current, updated, label)
        return updated

    def upsert_keyframe(
        self,
        track_id: str,
        observation: TemporalTrackObservation,
        *,
        expected_revision: int,
    ) -> TemporalMarkupSnapshot:
        current = self.snapshot()
        if current.revision != int(expected_revision):
            raise TemporalMarkupRevisionConflict(
                f"Temporal markup revision conflict: expected {expected_revision}, "
                f"actual {current.revision}."
            )
        track = next((item for item in current.tracks if item.track_id == track_id), None)
        if track is None:
            raise LookupError(f"Temporal track not found: {track_id}")
        keyframe = replace(
            observation, keyframe=True, source="manual", protected=True,
            element_membership=next((item.element_membership for item in track.observations
                                     if item.source_frame_ref == observation.source_frame_ref), None),
        )
        return self.apply_track(
            track.with_observation(keyframe),
            expected_revision=expected_revision,
        )

    def remove_keyframe(self, track_id: str, source_frame_ref, *, expected_revision: int) -> TemporalMarkupSnapshot:
        current, track = self._track_for_update(track_id, expected_revision)
        observation = next((item for item in track.observations if item.source_frame_ref == source_frame_ref), None)
        if observation is None or not observation.keyframe:
            raise LookupError("Temporal keyframe not found.")
        return self.apply_track(track.without_observation(source_frame_ref), expected_revision=current.revision)

    def trim_track(self, track_id: str, *, first_ordinal: int | None = None, last_ordinal: int | None = None, expected_revision: int) -> TemporalMarkupSnapshot:
        current, track = self._track_for_update(track_id, expected_revision)
        kept = tuple(
            item for item in track.observations
            if item.source_frame_ref.source_frame_ordinal is not None
            and (first_ordinal is None or item.source_frame_ref.source_frame_ordinal >= first_ordinal)
            and (last_ordinal is None or item.source_frame_ref.source_frame_ordinal <= last_ordinal)
        )
        if not kept:
            raise ValueError("Track trim would remove every observation.")
        updated = TemporalTrack(track.track_id, track.label, kept, track.source_run_id, track.metadata)
        return self.apply_track(updated, expected_revision=current.revision)

    def set_observation_state(self, track_id: str, source_frame_ref, state: str, *, expected_revision: int) -> TemporalMarkupSnapshot:
        current, track = self._track_for_update(track_id, expected_revision)
        item = next((value for value in track.observations if value.source_frame_ref == source_frame_ref), None)
        if item is None:
            raise LookupError("Temporal observation not found.")
        updated = replace(item, state=state, keyframe=True, source="manual", protected=True)
        return self.apply_track(track.with_observation(updated), expected_revision=current.revision)

    def split_track(
        self,
        track_id: str,
        split_ordinal: int,
        new_track_id: str,
        *,
        expected_revision: int,
        reason_code: str = "identity_edit",
    ) -> TemporalMarkupSnapshot:
        with self._lock:
            current, track = self._track_for_update(track_id, expected_revision)
            updated = self._build_split_snapshot(
                current,
                track=track,
                split_ordinal=split_ordinal,
                new_track_id=new_track_id,
                reason_code=reason_code,
            )
            self._write(updated)
            self._record_project_history(current, updated, QT_TRANSLATE_NOOP(
                "HistoryEntry",
                "Разделить temporal track",
            ))
            return updated

    def preview_split_track(
        self,
        track_id: str,
        split_ordinal: int,
        new_track_id: str,
        *,
        expected_revision: int,
        reason_code: str = "identity_edit",
    ) -> TemporalMarkupSnapshot:
        """Build the exact split result without publishing canonical state."""

        with self._lock:
            current, track = self._track_for_update(
                track_id,
                expected_revision,
            )
            return self._build_split_snapshot(
                current,
                track=track,
                split_ordinal=split_ordinal,
                new_track_id=new_track_id,
                reason_code=reason_code,
            )

    @staticmethod
    def _build_split_snapshot(
        current: TemporalMarkupSnapshot,
        *,
        track: TemporalTrack,
        split_ordinal: int,
        new_track_id: str,
        reason_code: str,
    ) -> TemporalMarkupSnapshot:
        target_track_id = str(new_track_id or "").strip()
        if not target_track_id:
            raise ValueError("New temporal track id must not be empty.")
        if target_track_id == track.track_id:
            raise ValueError("Track split requires a new identity.")
        if any(
            item.track_id == target_track_id
            for item in current.tracks
        ):
            raise ValueError(
                f"Temporal track already exists: {target_track_id}"
            )
        if isinstance(split_ordinal, bool) or not isinstance(
            split_ordinal,
            int,
        ):
            raise TypeError("Track split ordinal must be an integer.")
        ordinal = split_ordinal
        if any(
            item.source_frame_ref.source_frame_ordinal is None
            for item in track.observations
        ):
            raise ValueError(
                "Track split requires source frame ordinals."
            )
        left = tuple(
            item
            for item in track.observations
            if int(item.source_frame_ref.source_frame_ordinal) < ordinal
        )
        right = tuple(
            item
            for item in track.observations
            if int(item.source_frame_ref.source_frame_ordinal) >= ordinal
        )
        if not left or not right:
            raise ValueError(
                "Track split requires observations on both sides."
            )
        target_ids = (track.track_id, target_track_id)
        left_lineage = TemporalIdentityLineage(
            operation="split",
            source_track_ids=(track.track_id,),
            target_track_ids=target_ids,
            canonical_revision=current.revision + 1,
            reason_code=reason_code,
            role="left",
        )
        left_track = TemporalTrack(
            track.track_id,
            track.label,
            left,
            track.source_run_id,
            {
                **track.metadata,
                "identity_lineage": left_lineage.to_dict(),
            },
        )
        right_lineage = TemporalIdentityLineage(
            operation="split",
            source_track_ids=(track.track_id,),
            target_track_ids=target_ids,
            canonical_revision=current.revision + 1,
            reason_code=reason_code,
            role="right",
        )
        right_track = TemporalTrack(
            target_track_id,
            track.label,
            right,
            track.source_run_id,
            {
                **track.metadata,
                "split_from": track.track_id,
                "identity_lineage": right_lineage.to_dict(),
            },
        )
        tracks = [
            item
            for item in current.tracks
            if item.track_id != track.track_id
        ]
        tracks.extend((left_track, right_track))
        return TemporalMarkupSnapshot(
            current.revision + 1,
            tuple(tracks),
        )

    def reassign_track_id(
        self,
        track_id: str,
        new_track_id: str,
        *,
        expected_revision: int,
        reason_code: str = "identity_edit",
    ) -> TemporalMarkupSnapshot:
        """Rename one canonical identity as one revisioned transaction."""
        new_track_id = str(new_track_id or "").strip()
        if not new_track_id:
            raise ValueError("New temporal track id must not be empty.")
        with self._lock:
            current, track = self._track_for_update(track_id, expected_revision)
            if any(item.track_id == new_track_id for item in current.tracks):
                raise ValueError(f"Temporal track already exists: {new_track_id}")
            renamed = TemporalTrack(
                new_track_id,
                track.label,
                track.observations,
                track.source_run_id,
                {
                    **track.metadata,
                    "identity_reassigned_from": track.track_id,
                    "identity_lineage": TemporalIdentityLineage(
                        operation="reassign",
                        source_track_ids=(track.track_id,),
                        target_track_ids=(new_track_id,),
                        canonical_revision=current.revision + 1,
                        reason_code=reason_code,
                    ).to_dict(),
                },
            )
            tracks = [renamed if item.track_id == track_id else item for item in current.tracks]
            updated = TemporalMarkupSnapshot(current.revision + 1, tuple(tracks))
            self._write(updated)
            self._record_project_history(current, updated, QT_TRANSLATE_NOOP(
                "HistoryEntry",
                "Переименовать temporal track",
            ))
            return updated

    def merge_tracks(
        self,
        primary_track_id: str,
        secondary_track_id: str,
        *,
        expected_revision: int,
        overlap_policy: str = "reject",
        reason_code: str = "identity_edit",
    ) -> TemporalMarkupSnapshot:
        """Merge identities without silently resolving overlapping observations.

        ``reject`` is the safe UI policy. ``prefer_primary`` and
        ``prefer_manual`` are explicit automation policies for reviewed data.
        """
        with self._lock:
            current, primary = self._track_for_update(primary_track_id, expected_revision)
            updated = self._build_merge_snapshot(
                current,
                primary=primary,
                secondary_track_id=secondary_track_id,
                overlap_policy=overlap_policy,
                reason_code=reason_code,
            )
            self._write(updated)
            self._record_project_history(current, updated, QT_TRANSLATE_NOOP(
                "HistoryEntry",
                "Объединить temporal tracks",
            ))
            return updated

    def preview_merge_tracks(
        self,
        primary_track_id: str,
        secondary_track_id: str,
        *,
        expected_revision: int,
        overlap_policy: str = "reject",
        reason_code: str = "identity_edit",
    ) -> TemporalMarkupSnapshot:
        """Build the exact merge result without publishing canonical state."""

        with self._lock:
            current, primary = self._track_for_update(
                primary_track_id,
                expected_revision,
            )
            return self._build_merge_snapshot(
                current,
                primary=primary,
                secondary_track_id=secondary_track_id,
                overlap_policy=overlap_policy,
                reason_code=reason_code,
            )

    @staticmethod
    def _build_merge_snapshot(
        current: TemporalMarkupSnapshot,
        *,
        primary: TemporalTrack,
        secondary_track_id: str,
        overlap_policy: str,
        reason_code: str,
    ) -> TemporalMarkupSnapshot:
        if primary.track_id == secondary_track_id:
            raise ValueError("Track merge requires two different identities.")
        if overlap_policy not in {"reject", "prefer_primary", "prefer_manual"}:
            raise ValueError(
                f"Unsupported temporal overlap policy: {overlap_policy!r}."
            )
        secondary = next(
            (
                item
                for item in current.tracks
                if item.track_id == secondary_track_id
            ),
            None,
        )
        if secondary is None:
            raise LookupError(f"Temporal track not found: {secondary_track_id}")
        observations = {
            item.source_frame_ref: item for item in primary.observations
        }
        for candidate in secondary.observations:
            existing = observations.get(candidate.source_frame_ref)
            if existing is None:
                observations[candidate.source_frame_ref] = candidate
                continue
            if existing == candidate:
                continue
            if existing.element_membership is not None or candidate.element_membership is not None:
                raise ValueError("Track merge overlap includes a confirmed element membership.")
            if overlap_policy == "reject":
                raise ValueError(
                    "Track merge has overlapping observations; choose an explicit "
                    "review policy before merging."
                )
            if overlap_policy == "prefer_manual":
                existing_manual = (
                    existing.source == "manual" or existing.protected
                )
                candidate_manual = (
                    candidate.source == "manual" or candidate.protected
                )
                if existing_manual == candidate_manual:
                    raise ValueError(
                        "Track merge overlap is ambiguous: both observations "
                        "have the same manual/protected priority."
                    )
                if candidate_manual:
                    observations[candidate.source_frame_ref] = candidate
        merged = TemporalTrack(
            primary.track_id,
            primary.label,
            tuple(observations.values()),
            primary.source_run_id,
            {
                **primary.metadata,
                "merged_identity_ids": sorted(
                    set(primary.metadata.get("merged_identity_ids") or ())
                    | {secondary.track_id}
                ),
                "identity_lineage": TemporalIdentityLineage(
                    operation="merge",
                    source_track_ids=(
                        primary.track_id,
                        secondary.track_id,
                    ),
                    target_track_ids=(primary.track_id,),
                    canonical_revision=current.revision + 1,
                    reason_code=reason_code,
                ).to_dict(),
            },
        )
        merged = TemporalTrack(
            merged.track_id,
            merged.label,
            tuple(
                sorted(
                    merged.observations,
                    key=lambda item: (
                        item.source_frame_ref.asset_id,
                        item.source_frame_ref.source_frame_ordinal
                        if item.source_frame_ref.source_frame_ordinal is not None
                        else -1,
                    ),
                )
            ),
            merged.source_run_id,
            merged.metadata,
        )
        tracks = [
            merged if item.track_id == primary.track_id else item
            for item in current.tracks
            if item.track_id != secondary.track_id
        ]
        return TemporalMarkupSnapshot(current.revision + 1, tuple(tracks))

    def _record_project_history(
        self,
        before: TemporalMarkupSnapshot,
        after: TemporalMarkupSnapshot,
        label: str,
    ) -> None:
        if self._project_history_service is None:
            return
        from screen_selector.selector.application.undo.temporal_markup_delta_command import (
            TemporalTrackDelta,
            TemporalTrackDeltaProjectCommand,
            TemporalTrackDeltaRow,
        )
        before_by_id = {item.track_id: item for item in before.tracks}
        after_by_id = {item.track_id: item for item in after.tracks}
        changed_ids = tuple(
            sorted(
                track_id
                for track_id in set(before_by_id) | set(after_by_id)
                if before_by_id.get(track_id) != after_by_id.get(track_id)
            )
        )
        if not changed_ids:
            return
        delta = TemporalTrackDelta(
            tuple(
                TemporalTrackDeltaRow(
                    track_id,
                    before_by_id.get(track_id),
                    after_by_id.get(track_id),
                )
                for track_id in changed_ids
            )
        )
        command = TemporalTrackDeltaProjectCommand(
            delta=delta,
            prepare_callback=self._prepare_project_delta,
            apply_callback=self._apply_project_delta,
            label=label,
            generation=self._project_history_service.project_generation,
        )
        result = self._project_history_service.execute(command)
        if not result.ok:
            from screen_selector.selector.application.undo.project_command import (
                TransitionDirection,
            )

            self._apply_project_delta(
                delta,
                TransitionDirection.UNDO,
                True,
            )
            raise RuntimeError(result.message or "Temporal delta command failed")

    def _prepare_project_delta(self, delta, direction, initial_redo: bool, context=None) -> None:
        from screen_selector.selector.application.undo.project_command import (
            TransitionDirection,
            TransitionPreparationContext,
            TransitionPreparationError,
        )

        if context is None:
            context = TransitionPreparationContext()
        current_by_id = context.resource(
            ("temporal_tracks", id(self)),
            lambda: {item.track_id: item for item in self.snapshot().tracks},
        )
        expected_after = direction is TransitionDirection.UNDO or initial_redo
        for row in delta.rows:
            expected = row.after if expected_after else row.before
            target = row.after if direction is TransitionDirection.REDO else row.before
            context.transition(
                ("temporal_track", id(self), row.track_id),
                read_current=lambda: current_by_id.get(row.track_id),
                expected=expected, target=target,
                conflict=(
                    "Temporal track changed outside the global project history: "
                    f"{row.track_id}"
                ),
            )
            if target is None:
                current_by_id.pop(row.track_id, None)
            else:
                current_by_id[row.track_id] = target
        try:
            _validate_element_memberships(tuple(current_by_id.values()))
        except ValueError as exc:
            raise TransitionPreparationError(str(exc)) from exc

    def _apply_project_delta(self, delta, direction, force: bool) -> None:
        from screen_selector.selector.application.undo.project_command import (
            TransitionDirection,
        )

        with self._lock:
            if not force:
                self._prepare_project_delta(delta, direction, False)
            current = self.snapshot()
            tracks_by_id = {item.track_id: item for item in current.tracks}
            order = [item.track_id for item in current.tracks]
            use_after = direction is TransitionDirection.REDO
            for row in delta.rows:
                target = row.after if use_after else row.before
                if target is None:
                    tracks_by_id.pop(row.track_id, None)
                    order = [item for item in order if item != row.track_id]
                else:
                    tracks_by_id[row.track_id] = target
                    if row.track_id not in order:
                        order.append(row.track_id)
            self._write(
                TemporalMarkupSnapshot(
                    current.revision + 1,
                    tuple(tracks_by_id[item] for item in order),
                )
            )

    def _track_for_update(self, track_id: str, expected_revision: int):
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise TypeError("Expected temporal markup revision must be a non-negative integer.")
        current = self.snapshot()
        if current.revision != expected_revision:
            raise TemporalMarkupRevisionConflict(
                "Temporal markup revision conflict: expected "
                f"{expected_revision}, actual {current.revision}."
            )
        track = next((item for item in current.tracks if item.track_id == track_id), None)
        if track is None:
            raise LookupError(f"Temporal track not found: {track_id}")
        return current, track

    def _write(self, snapshot: TemporalMarkupSnapshot) -> None:
        payload = {
            "json_role": "selector_temporal_markup",
            "schema_version": SCHEMA_VERSION,
            "revision": snapshot.revision,
            "tracks": [item.to_dict() for item in snapshot.tracks],
        }
        self._write_payload(payload)
        _notify_snapshot(tuple(self._listeners), snapshot)

    def _write_payload(self, payload: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(self.path, payload, overwrite=True)


def _temporal_track_digest(track: TemporalTrack | None) -> str:
    payload = None if track is None else track.to_dict()
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _protected_observation_digest(track: TemporalTrack | None) -> str:
    payload = (
        []
        if track is None
        else [
            item.to_dict()
            for item in track.observations
            if item.protected_from_cv
        ]
    )
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


class TemporalMarkupProjectOwner:
    """Own exactly one temporal service for the active project generation."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._active_key: tuple[str, int] | None = None
        self._active_service: TemporalMarkupService | None = None
        self._disconnect_service: Callable[[], None] | None = None
        self._listeners: list[SnapshotListener] = []

    def subscribe(self, callback: SnapshotListener) -> Callable[[], None]:
        """Subscribe across the lifetime of the owner, including project changes."""
        with self._lock:
            self._listeners.append(callback)

        def unsubscribe() -> None:
            with self._lock:
                if callback in self._listeners:
                    self._listeners.remove(callback)

        return unsubscribe

    def resolve(
        self,
        project_path: str | Path,
        *,
        project_generation: int,
        project_history: object | None = None,
        element_lookup: ElementLookup | None = None,
    ) -> TemporalMarkupService:
        path_text = str(project_path or "").strip()
        if not path_text:
            raise TemporalMarkupProjectScopeError(
                "Temporal markup requires a saved or opened project."
            )
        if (
            isinstance(project_generation, bool)
            or not isinstance(project_generation, int)
        ):
            raise TemporalMarkupProjectScopeError(
                "Temporal markup project generation must be an integer."
            )
        generation = project_generation
        if generation < 0:
            raise TemporalMarkupProjectScopeError(
                "Temporal markup project generation must be non-negative."
            )
        if project_history is not None:
            history_generation = getattr(
                project_history,
                "project_generation",
                None,
            )
            if (
                isinstance(history_generation, bool)
                or not isinstance(history_generation, int)
                or history_generation != generation
            ):
                raise TemporalMarkupProjectScopeError(
                    "Temporal markup project/history generations do not match."
                )

        resolved_path = Path(path_text).resolve(strict=False)
        key = (os.path.normcase(str(resolved_path)), generation)
        with self._lock:
            if self._active_key != key or self._active_service is None:
                if self._disconnect_service is not None:
                    self._disconnect_service()
                self._active_key = key
                service = TemporalMarkupService(resolved_path)
                self._active_service = service

                def forward(snapshot: TemporalMarkupSnapshot) -> None:
                    if self._active_service is service:
                        _notify_snapshot(tuple(self._listeners), snapshot)

                self._disconnect_service = service.subscribe(forward)
            if project_history is not None:
                self._active_service.bind_project_history(project_history)
            if element_lookup is not None:
                self._active_service.bind_element_lookup(element_lookup)
            return self._active_service

    def clear(self) -> None:
        """Drop the previous project scope after a project-generation reset."""

        with self._lock:
            if self._disconnect_service is not None:
                self._disconnect_service()
                self._disconnect_service = None
            self._active_key = None
            self._active_service = None


__all__ = [
    "TEMPORAL_MARKUP_PROJECT_FIELD",
    "TEMPORAL_MARKUP_PROJECT_REF_SCHEMA_VERSION",
    "TemporalMarkupProjectOwner",
    "TemporalMarkupProjectScopeError",
    "TemporalMarkupService",
    "TemporalMarkupRevisionConflict",
    "TemporalMarkupSnapshot",
    "build_temporal_markup_project_ref",
    "read_temporal_markup_bytes",
    "read_temporal_markup_project_payload",
    "sync_temporal_markup_sidecar",
    "temporal_markup_path",
    "write_temporal_markup_bytes",
]
