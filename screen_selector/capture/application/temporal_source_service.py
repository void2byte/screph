"""Capture-owned resolution and relink services for temporal CV inputs."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from threading import Event
from typing import Callable, Iterable
from uuid import uuid4

from screen_selector.capture.application.temporal_reader import (
    CfrVideoTemporalFrameReader,
    CapturedFrameTemporalReader,
    ImageSequenceTemporalFrameReader,
    PyAvVideoTemporalFrameReader,
    ResolvedFrameSource,
    DecodedFramePacket,
    TemporalFrameReader,
    TemporalInputEntry,
    TemporalInputSnapshot,
    TimestampQuality,
    read_image_file,
)
from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FILE,
    SOURCE_KIND_IMAGE_FOLDER,
    MediaSourceSpec,
)
from screen_selector.capture.domain.source_fingerprint import (
    FingerprintCancelledError,
    SourceFingerprint,
    SourceVerificationLevel,
    fingerprint_file,
    fingerprint_folder_members,
    validate_relink,
)
from screen_selector.capture.domain.temporal_identity import (
    SourceFrameRef,
    TimelinePlacement,
)


class SourceResolutionError(LookupError):
    pass


class SourceRevisionMismatchError(SourceResolutionError):
    pass


class FrameUnavailableError(SourceResolutionError):
    """One timeline frame cannot be read now; ``reason`` is a fixed code for the caller."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class FrozenFrame:
    """One timeline frame and a reader for it which never asks the live timeline."""

    snapshot: TemporalInputSnapshot
    reader: TemporalFrameReader
    clip_frame: int
    source_kind: str
    timeline_ns: int | None
    duration_ns: int | None
    captured_at: datetime | None = None

    @property
    def placement(self) -> TimelinePlacement:
        return self.snapshot.entries[0].timeline_placement


@dataclass(frozen=True, slots=True)
class RegisteredTemporalSource:
    spec: MediaSourceSpec
    fingerprint: SourceFingerprint | None = None
    timestamp_quality: TimestampQuality = TimestampQuality.UNAVAILABLE

    @classmethod
    def from_spec(cls, spec: MediaSourceSpec) -> "RegisteredTemporalSource":
        fingerprint = None
        if spec.fingerprint_algorithm:
            try:
                level = SourceVerificationLevel(spec.fingerprint_verification_level)
            except ValueError as exc:
                raise ValueError(
                    "Unsupported persisted source fingerprint verification level: "
                    f"{spec.fingerprint_verification_level!r}."
                ) from exc
            fingerprint = SourceFingerprint(
                algorithm=spec.fingerprint_algorithm,
                digest=spec.fingerprint_digest,
                size_bytes=spec.fingerprint_size_bytes,
                modified_ns=spec.fingerprint_modified_ns,
                verification_level=level,
            )
        return cls(spec=spec, fingerprint=fingerprint)


class SourceFingerprintJob:
    """Cancellable synchronous job intended for an injected worker executor."""

    def __init__(
        self,
        source: MediaSourceSpec,
        *,
        verification_level: SourceVerificationLevel = (
            SourceVerificationLevel.CONTENT_SHA256
        ),
        cancelled: Event | None = None,
    ) -> None:
        self.source = source
        self.verification_level = verification_level
        self._cancelled = cancelled if cancelled is not None else Event()

    def cancel(self) -> None:
        self._cancelled.set()

    def run(self, progress=None) -> MediaSourceSpec:
        if self.source.kind == SOURCE_KIND_IMAGE_FOLDER:
            fingerprint = fingerprint_folder_members(
                self.source.resolved_frame_paths,
                root=self.source.path,
                is_cancelled=self._cancelled.is_set,
                progress=progress,
            )
        else:
            fingerprint = fingerprint_file(
                self.source.path,
                verification_level=self.verification_level,
                is_cancelled=self._cancelled.is_set,
                progress=progress,
            )
        return replace(
            self.source,
            fingerprint_algorithm=fingerprint.algorithm,
            fingerprint_digest=fingerprint.digest,
            fingerprint_size_bytes=fingerprint.size_bytes,
            fingerprint_modified_ns=fingerprint.modified_ns,
            fingerprint_verification_level=fingerprint.verification_level.value,
        )


class CaptureSourceFrameResolver:
    """Immutable resolver over one frozen Capture source catalog.

    One source may stand on the timeline several times, also in different revisions.
    """

    def __init__(self, sources: Iterable[RegisteredTemporalSource]) -> None:
        self._sources: dict[str, dict[str, RegisteredTemporalSource]] = {}
        for source in sources:
            self._sources.setdefault(source.spec.asset_id, {}).setdefault(source.spec.asset_revision_id, source)

    def resolve(self, source_frame_ref: SourceFrameRef) -> ResolvedFrameSource:
        revisions = self._sources.get(source_frame_ref.asset_id)
        if revisions is None:
            raise SourceResolutionError(
                f"Unknown temporal source asset: {source_frame_ref.asset_id}"
            )
        source = revisions.get(source_frame_ref.asset_revision_id)
        if source is None:
            raise SourceRevisionMismatchError(
                f"Source revision mismatch for asset {source_frame_ref.asset_id}: "
                f"expected {source_frame_ref.asset_revision_id}, "
                f"registered {', '.join(revisions)}."
            )
        spec = source.spec
        path = self._resolve_path(spec, source_frame_ref)
        return ResolvedFrameSource(
            path=path,
            asset_revision_id=spec.asset_revision_id,
            source_kind=spec.kind,
            fps=spec.fps,
            timestamp_quality=source.timestamp_quality,
        )

    @staticmethod
    def _resolve_path(spec: MediaSourceSpec, ref: SourceFrameRef) -> Path:
        if spec.kind == SOURCE_KIND_IMAGE_FOLDER:
            ordinal = ref.source_frame_ordinal
            if ordinal is None:
                raise SourceResolutionError("Image-folder ref requires an ordinal.")
            if ordinal >= len(spec.resolved_frame_paths):
                raise SourceResolutionError(
                    f"Image-folder ordinal {ordinal} is outside the frozen member list."
                )
            return Path(spec.resolved_frame_paths[ordinal])
        if spec.kind == SOURCE_KIND_IMAGE_FILE:
            if ref.source_frame_ordinal not in {None, 0}:
                raise SourceResolutionError("Single-image source only supports ordinal 0.")
        return Path(spec.path)


class CaptureTemporalSourceService:
    """Freeze Capture timeline ranges and create explicit matching readers."""

    def __init__(self, frame_manager: object) -> None:
        self._frame_manager = frame_manager

    def revision_snapshot(self) -> dict[str, object]:
        """Cheap source identity for metadata reads; it does not verify pixels."""
        manager = self._frame_manager
        return {
            "timeline_id": manager.timeline_id,
            "timeline_revision": manager.timeline_revision,
            "source_generation": manager.external_source_generation,
        }

    def freeze_range(self, start_frame: int, end_frame: int) -> TemporalInputSnapshot:
        start = int(start_frame)
        end = int(end_frame)
        if start < 0 or end < start:
            raise ValueError("Temporal range must satisfy 0 <= start <= end.")
        mapping = self._frame_manager.timeline_mapping_service()
        entries = []
        for timeline_index in range(start, end + 1):
            placement = mapping.resolve_placement(timeline_index)
            timestamp_getter = getattr(self._frame_manager, "get_frame_timestamp", None)
            timestamp = timestamp_getter(timeline_index) if callable(timestamp_getter) else None
            if timestamp is not None and not self._frame_manager.has_external_source():
                ref = SourceFrameRef(
                    placement.source_frame_ref.asset_id,
                    placement.source_frame_ref.asset_revision_id,
                    source_frame_ordinal=placement.source_frame_ref.source_frame_ordinal,
                    pts_ns=round(timestamp.timestamp() * 1_000_000_000),
                )
                placement = TimelinePlacement(
                    placement.timeline_id,
                    placement.timeline_revision,
                    placement.clip_id,
                    placement.timeline_frame_index,
                    ref,
                )
            entries.append(
                TemporalInputEntry(
                    sequence_number=timeline_index - start,
                    source_frame_ref=placement.source_frame_ref,
                    timeline_placement=placement,
                )
            )
        return TemporalInputSnapshot(
            snapshot_id=f"snapshot_{uuid4().hex}",
            entries=tuple(entries),
            timeline_id=mapping.timeline_id,
            timeline_revision=mapping.timeline_revision,
        )

    def locate_frame(
        self,
        *,
        frame_index: int | None = None,
        clip_id: str = "",
        clip_frame: int = 0,
        source_frame_ref: SourceFrameRef | None = None,
    ) -> tuple[int, ...]:
        """Timeline indices of a frame named by its number, its clip or its exact source.

        Only a source frame can stand in several places; they come in timeline order.
        """
        manager = self._frame_manager
        if source_frame_ref is not None:
            found = tuple(row.timeline_frame_index for row in
                          manager.timeline_mapping_service().project_source_ref(source_frame_ref))
            if not found:
                raise FrameUnavailableError("frame_not_on_timeline")
            return found
        start, count, index = 0, manager.get_frame_count(), frame_index
        if clip_id:
            clip = next((row for row in manager.iter_placement_clips() if row["clip_id"] == clip_id), None)
            if clip is None:
                raise FrameUnavailableError("clip_not_found")
            start, count, index = clip["start_frame"], clip["frame_count"], clip_frame
        if type(index) is not int or not 0 <= index < count:
            raise FrameUnavailableError("frame_out_of_range", f"The frame number must be below {count}.")
        return (start + index,)

    def freeze_frame(
        self, timeline_frame_index: int, *, cancelled: Callable[[], bool] | None = None,
    ) -> FrozenFrame:
        """Prepare one read for a worker: nothing is decoded and the playhead stays.

        A recorded frame is read from its finished file, so the worker never
        reaches the live store. FrameUnavailableError names a frame which has no
        finished file; ValueError means the source has no reader.
        """
        manager = self._frame_manager
        index = int(timeline_frame_index)
        snapshot = self.freeze_range(index, index)
        clip = next(row for row in manager.iter_placement_clips()
                    if row["start_frame"] <= index <= row["end_frame"])
        clip_frame = index - clip["start_frame"]
        if manager.has_external_source():
            timing = manager.get_timeline_time_map().frame_timing(index)
            kind = next(spec.kind for spec in manager.get_timeline_media_source_specs()
                        if spec.asset_id == clip["asset_id"])
            return FrozenFrame(snapshot, self.create_reader(snapshot, cancelled=cancelled), clip_frame, kind,
                               timing.timeline_timestamp_ns, timing.duration_ns)
        stored = manager.get_frame_storage_state(index)
        path = Path(stored["path"])
        if stored["state"] != "written":
            raise FrameUnavailableError(
                "frame_saving" if stored["state"] == "pending" else "frame_not_saved",
                stored["error"].replace(str(path), path.name))
        captured_at = manager.get_frame_timestamp(index)
        elapsed = captured_at - manager.get_frame_timestamp(0)
        return FrozenFrame(
            snapshot,
            CapturedFrameTemporalReader(lambda _ordinal, color_space: read_image_file(path, color_space)),
            clip_frame, "recording", round(elapsed.total_seconds() * 1_000_000_000),
            manager.get_frame_duration_ns(index), captured_at,
        )

    def create_reader(
        self, snapshot: TemporalInputSnapshot, *, cancelled: Callable[[], bool] | None = None,
    ) -> TemporalFrameReader:
        """``cancelled`` stops the one long read, a video decoded up to its frame."""
        specs = tuple(self._frame_manager.get_timeline_media_source_specs())
        if not specs:
            identities = {
                (entry.source_frame_ref.asset_id, entry.source_frame_ref.asset_revision_id)
                for entry in snapshot.entries
            }
            if len(identities) != 1:
                raise SourceResolutionError("Captured input requires exactly one session revision.")
            asset_id, revision_id = next(iter(identities))
            return CapturedFrameTemporalReader(
                partial(
                    self._frame_manager.get_captured_frame_array,
                    asset_id=asset_id,
                    asset_revision_id=revision_id,
                )
            )
        registered = tuple(RegisteredTemporalSource.from_spec(spec) for spec in specs)
        resolver = CaptureSourceFrameResolver(registered)
        by_asset = {item.spec.asset_id: item.spec for item in registered}
        missing_assets = {
            entry.source_frame_ref.asset_id
            for entry in snapshot.entries
            if entry.source_frame_ref.asset_id not in by_asset
        }
        if missing_assets:
            raise SourceResolutionError(
                f"Frozen snapshot references unknown assets: {sorted(missing_assets)!r}."
            )
        kinds = {
            by_asset[entry.source_frame_ref.asset_id].kind
            for entry in snapshot.entries
        }
        if len(kinds) != 1:
            raise ValueError(
                "Initial temporal reader requires one source kind per range; "
                f"got {sorted(kinds)!r}."
            )
        kind = next(iter(kinds), "")
        if kind == "video_file":
            return PyAvVideoTemporalFrameReader(resolver, cancelled=cancelled)
        if kind in {SOURCE_KIND_IMAGE_FILE, SOURCE_KIND_IMAGE_FOLDER}:
            return ImageSequenceTemporalFrameReader(resolver)
        raise ValueError(f"Temporal reader does not support source kind: {kind!r}.")

    def freeze_replay_sources(self, snapshot, store, *, cancellation=None, deadline=None):
        """Pin verified file sources before execution; captured sessions are unsupported."""
        from .frozen_source_catalog import freeze_source_catalog
        return freeze_source_catalog(
            snapshot, self._frame_manager.get_timeline_media_source_specs(), store,
            cancellation=cancellation, deadline=deadline,
        )

    def verification_snapshot(self, snapshot: TemporalInputSnapshot) -> dict[str, object]:
        specs = {
            item.asset_id: item
            for item in self._frame_manager.get_timeline_media_source_specs()
        }
        assets = {}
        for asset_id in sorted({entry.source_frame_ref.asset_id for entry in snapshot.entries}):
            spec = specs.get(asset_id)
            if spec is None:
                assets[asset_id] = {"verification_level": "captured_session_identity"}
                continue
            if not spec.fingerprint_algorithm:
                assets[asset_id] = {
                    "asset_revision_id": spec.asset_revision_id,
                    "verification_level": "revision_identity_only",
                }
                continue
            assets[asset_id] = {
                "asset_revision_id": spec.asset_revision_id,
                "algorithm": spec.fingerprint_algorithm,
                "digest": spec.fingerprint_digest,
                "size_bytes": spec.fingerprint_size_bytes,
                "verification_level": spec.fingerprint_verification_level,
            }
        return {"assets": assets}

    def build_live_packet(
        self,
        timeline_frame_index: int,
        sequence_number: int,
        *,
        color_space: str = "BGR",
    ) -> DecodedFramePacket:
        snapshot = self.freeze_range(timeline_frame_index, timeline_frame_index)
        entry = snapshot.entries[0]
        image = self._frame_manager.get_frame_array(
            int(timeline_frame_index),
            str(color_space).lower(),
        )
        if image is None:
            raise RuntimeError(
                f"Live Capture frame {timeline_frame_index} is unavailable as an array."
            )
        return DecodedFramePacket(
            sequence_number=int(sequence_number),
            source_frame_ref=entry.source_frame_ref,
            timeline_placement=entry.timeline_placement,
            image=image,
            color_space=str(color_space).upper(),
            timestamp_ns=entry.source_frame_ref.pts_ns,
            duration_ns=entry.source_frame_ref.duration_ns,
            timestamp_quality=(
                TimestampQuality.CAPTURED_MONOTONIC
                if entry.source_frame_ref.pts_ns is not None
                else TimestampQuality.UNAVAILABLE
            ),
            source_generation=(
                int(self._frame_manager.external_source_generation)
                if self._frame_manager.has_external_source()
                else None
            ),
        )


def relink_registered_source(
    source: RegisteredTemporalSource,
    candidate_path: str | Path,
) -> RegisteredTemporalSource:
    """Preserve asset revision only after explicit content verification."""

    if source.fingerprint is None:
        raise ValueError("Verified relink requires a persisted source fingerprint.")
    if source.fingerprint.verification_level is not SourceVerificationLevel.CONTENT_SHA256:
        raise ValueError("Verified relink requires content_sha256 verification.")
    candidate = Path(candidate_path).resolve()
    relocated_members = source.spec.resolved_frame_paths
    if source.spec.kind == SOURCE_KIND_IMAGE_FOLDER:
        original_root = Path(source.spec.path).resolve()
        relocated_members = tuple(
            str(candidate / Path(member).resolve().relative_to(original_root))
            for member in source.spec.resolved_frame_paths
        )
        actual = fingerprint_folder_members(relocated_members, root=candidate)
        accepted = source.fingerprint.matches(actual)
    else:
        validation = validate_relink(source.fingerprint, candidate)
        actual = validation.fingerprint
        accepted = validation.accepted
    if not accepted:
        raise SourceRevisionMismatchError(
            f"Relink rejected for asset {source.spec.asset_id}: source_content_mismatch."
        )
    return RegisteredTemporalSource(
        spec=replace(
            source.spec,
            path=str(candidate),
            resolved_frame_paths=relocated_members,
            fingerprint_algorithm=actual.algorithm,
            fingerprint_digest=actual.digest,
            fingerprint_size_bytes=actual.size_bytes,
            fingerprint_modified_ns=actual.modified_ns,
            fingerprint_verification_level=actual.verification_level.value,
        ),
        fingerprint=actual,
        timestamp_quality=source.timestamp_quality,
    )


__all__ = [
    "CaptureSourceFrameResolver",
    "CaptureTemporalSourceService",
    "FingerprintCancelledError",
    "FrameUnavailableError",
    "FrozenFrame",
    "RegisteredTemporalSource",
    "SourceFingerprintJob",
    "SourceResolutionError",
    "SourceRevisionMismatchError",
    "relink_registered_source",
]
