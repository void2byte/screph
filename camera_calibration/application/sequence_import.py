"""Import a frozen bounded Capture range using Capture's own file decoders."""
import hashlib
from pathlib import Path

from .job_protocol import MAX_ITEMS, MAX_JOB_BYTES, MAX_PIXELS, workspace_bytes
from .autocapture import sequence_provenance


def _pin(path, directory, index, remaining):
    source = Path(path)
    before = source.stat()
    if not 0 < before.st_size <= min(512 * 1024 * 1024, remaining):
        raise ValueError("Frozen source exceeds the calibration workspace budget")
    target = directory / f"source-{index}{source.suffix.lower()}"
    digest = hashlib.sha256()
    count = 0
    created = False
    try:
        with source.open("rb") as src, target.open("xb") as dst:
            created = True
            while chunk := src.read(1024 * 1024):
                count += len(chunk)
                if count > before.st_size:
                    raise ValueError("Source changed while freezing")
                digest.update(chunk)
                dst.write(chunk)
        after = source.stat()
        if count != before.st_size or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("Source changed while freezing")
    except BaseException:
        if created:
            target.unlink(missing_ok=True)
        raise
    return target, digest.hexdigest(), count


def import_sequence(payload, directory):
    """Release all owned pins on every path; worker host bounds native runtime."""
    pins, intermediates = {}, []
    try:
        return _import_sequence(payload, Path(directory), pins, intermediates)
    finally:
        for pin, _digest in pins.values():
            pin.unlink(missing_ok=True)
        for path in intermediates:
            path.unlink(missing_ok=True)


def _import_sequence(payload, directory, pins, intermediates):
    from screen_selector.capture.application.temporal_reader import (
        PyAvVideoTemporalFrameReader, ImageSequenceTemporalFrameReader, ResolvedFrameSource,
        TemporalInputEntry, TemporalInputSnapshot, TemporalReadSpec,
    )
    from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
    from .worker import _Images, _checked_image, _detect
    from vision.calibration import TargetSpec
    from vision.calibration.contracts import checked_text
    TargetSpec(**payload["target"])
    checked_text(payload["snapshot_id"], "input snapshot")
    checked_text(payload["timeline_id"], "timeline identity")
    if type(payload["timeline_revision"]) is not int or not 0 <= payload["timeline_revision"] <= 2**63-1:
        raise ValueError("Invalid timeline revision")
    rows = payload.get("entries")
    specs = payload.get("sources")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ITEMS or not isinstance(specs, list) or not 1 <= len(specs) <= MAX_ITEMS:
        raise ValueError("Select 1–200 frames from frozen file sources")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid frozen frame entry")
        sequence_provenance({"snapshot_id": payload["snapshot_id"], "source_frame_ref":row["source_frame_ref"],
            "timeline_placement":row.get("timeline_placement"),"source_file_sha256":"0"*64,
            "identity_basis":"frozen_file_bytes_not_physical_camera"})
    def placement(row):
        values = dict(row)
        values["source_frame_ref"] = SourceFrameRef.from_dict(values["source_frame_ref"])
        return TimelinePlacement(**values)
    entries = tuple(TemporalInputEntry(i, SourceFrameRef.from_dict(row["source_frame_ref"]),
                    placement(row["timeline_placement"]) if row.get("timeline_placement") else None)
                    for i, row in enumerate(rows))
    snapshot = TemporalInputSnapshot(payload["snapshot_id"], entries, payload["timeline_id"], payload["timeline_revision"])
    for entry in entries:
        if entry.timeline_placement and (entry.timeline_placement.timeline_id != snapshot.timeline_id
                or entry.timeline_placement.timeline_revision != snapshot.timeline_revision):
            raise ValueError("Timeline placement does not match the frozen snapshot")
    by_asset = {spec["asset_id"]: spec for spec in specs}
    if len(by_asset) != len(specs):
        raise ValueError("Duplicate source identity")
    kinds = {by_asset[e.source_frame_ref.asset_id]["kind"] for e in entries}
    if len(kinds) != 1 or not kinds <= {"image_folder", "image_file", "video_file"}:
        raise ValueError("Choose one source kind; export RAM capture to images first")
    resolved = {}
    budget = MAX_JOB_BYTES - workspace_bytes(directory.parent)
    for entry in entries:
        ref = entry.source_frame_ref
        spec = by_asset[ref.asset_id]
        if spec.get("processing_chain") or spec.get("camera_correction") or spec.get("calibration_recipe"):
            raise ValueError("Corrected sources cannot be imported as raw calibration frames")
        if spec["asset_revision_id"] != ref.asset_revision_id:
            raise ValueError("Frozen source revision mismatch")
        ordinal = ref.source_frame_ordinal
        if type(ordinal) is not int or ordinal < 0:
            raise ValueError("Frozen frame ordinal is required")
        if spec["kind"] == "image_folder":
            members = spec.get("resolved_frame_paths", [])
            if not isinstance(members, (tuple,list)) or len(members) > 100000:
                raise ValueError("Invalid frozen source member list")
            if ordinal >= len(members):
                raise ValueError("Frozen frame is outside the source member list")
            source_path = members[ordinal]
        else:
            if spec["kind"] == "image_file" and ordinal != 0:
                raise ValueError("Single-image source only supports ordinal 0")
            source_path = spec["path"]
        if not isinstance(source_path, str) or not source_path or len(source_path) > 32768 or "\x00" in source_path:
            raise ValueError("Invalid frozen source path")
        source_path = str(Path(source_path).resolve(strict=True))
        if source_path not in pins:
            pin, digest, count = _pin(source_path, directory, len(pins), budget)
            budget -= count
            pins[source_path] = pin, digest
        if spec.get("fingerprint_algorithm") == "sha256" and spec.get("fingerprint_digest") != pins[source_path][1]:
            raise ValueError("Source bytes no longer match Capture's frozen fingerprint")
        resolved[ref] = (pins[source_path], spec)

    # Reject corrected or oversized source images before the shared decoder
    # allocates them. Native video decode remains process/time bounded.
    if kinds != {"video_file"}:
        from PIL import Image
        for path, _digest in pins.values():
            with Image.open(path) as header:
                if not 0 < header.width * header.height <= MAX_PIXELS:
                    raise ValueError("Image exceeds 32 megapixels")
                if "screph.calibration.recipe" in header.info:
                    raise ValueError("Corrected images cannot be imported as raw calibration frames")
    else:
        import av
        for path, _digest in pins.values():
            with av.open(str(path)) as container:
                if any(key.lower() == "screph.calibration.recipe" for key in container.metadata):
                    raise ValueError("Corrected video cannot be imported as raw calibration frames")
                stream = next(iter(container.streams.video), None)
                if stream is None or not 0 < stream.codec_context.width * stream.codec_context.height <= MAX_PIXELS:
                    raise ValueError("Video dimensions exceed the calibration pixel limit")

    class Resolver:
        def resolve(self, ref):
            (path, _digest), spec = resolved[ref]
            return ResolvedFrameSource(path, ref.asset_revision_id, spec["kind"], spec.get("fps", 0))

    video = kinds == {"video_file"}
    reader = PyAvVideoTemporalFrameReader(Resolver(), max_pixels=MAX_PIXELS) if video else ImageSequenceTemporalFrameReader(Resolver())
    items, proofs = [], []
    try:
        reader.open(TemporalReadSpec(snapshot, reader.implementation_id))
        images = _Images(directory)
        for index, entry in enumerate(entries):
            packet = reader.read_next()
            if packet is None or not packet.has_image:
                raise ValueError(f"Frame {index} could not be decoded: {packet.gap if packet else 'missing'}")
            if packet.source_frame_ref != entry.source_frame_ref or packet.sequence_number != index or packet.timeline_placement != entry.timeline_placement:
                raise ValueError("Decoded frame identity mismatch")
            if video and entry.source_frame_ref.pts_ns is not None and packet.timestamp_ns != entry.source_frame_ref.pts_ns:
                raise ValueError("Decoded video timestamp differs from the frozen frame reference")
            if video and entry.source_frame_ref.duration_ns is not None and packet.duration_ns != entry.source_frame_ref.duration_ns:
                raise ValueError("Decoded video duration differs from the frozen frame reference")
            image = _checked_image(packet.image)
            path = images.write(f"frame-{index}.png", image)
            intermediates.append(path)
            items.append({"uid": f"sequence-{hashlib.sha256(snapshot.snapshot_id.encode()).hexdigest()[:24]}-{index}", "name": f"Frame {entry.source_frame_ref.source_frame_ordinal}",
                          "path": str(path)})
            (_pin_path, digest), spec = resolved[entry.source_frame_ref]
            proof = {"snapshot_id": snapshot.snapshot_id, "source_frame_ref": entry.source_frame_ref.to_dict(),
                "timeline_placement": entry.timeline_placement.to_dict() if entry.timeline_placement else None,
                "source_file_sha256": digest, "identity_basis": "frozen_file_bytes_not_physical_camera",
                "decoded_timestamp_ns": packet.timestamp_ns, "decoded_duration_ns":packet.duration_ns,
                "timestamp_quality": packet.timestamp_quality.value if video else ("declared_source_pts" if packet.timestamp_ns is not None else "unavailable"),
                "capture_revision_verification": "sha256_match" if spec.get("fingerprint_algorithm") == "sha256" else "selected_bytes_hashed_unverified_catalog_revision"}
            sequence_provenance(proof)
            proofs.append(proof)
    finally:
        reader.close("calibration_import_finished")
    detected = _detect({"items": items, "target": payload["target"]}, directory)
    for row, proof in zip(detected["items"], proofs):
        row["sequence_provenance"] = proof
    return detected
