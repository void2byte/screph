"""Pull-based temporal runner with explicit cancellation and cleanup."""

from __future__ import annotations

from threading import Event, Lock
from time import perf_counter
from typing import Callable, Protocol, Iterable
from dataclasses import replace
import cv2
import numpy as np

from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket,
    TemporalFrameReader,
    TemporalReadSpec,
    TimestampQuality,
)

from .contracts import (
    TemporalExecutionCapability,
    TemporalExecutionContext,
    TemporalObservation,
    TemporalRunIssue,
    TemporalRunOutcome,
    TemporalRunSpec,
    TemporalRunStatus,
    TemporalRunBudgetExceeded,
)


class TemporalProcessor(Protocol):
    processor_id: str
    temporal_capability: TemporalExecutionCapability

    def open(self, context: TemporalExecutionContext) -> None: ...
    def process(self, packet: DecodedFramePacket) -> TemporalObservation | tuple[TemporalObservation, ...]: ...
    def flush(self) -> Iterable[TemporalObservation]: ...
    def reset(self, reason: str) -> None: ...
    def close(self, reason: str) -> None: ...


class _TemporalFlushContractError(ValueError):
    pass


class TemporalCancellationToken:
    def __init__(self) -> None:
        self._event = Event()
        self._lock = Lock()
        self._callbacks: list[Callable[[], None]] = []
        self._cancel_requested_at: float | None = None

    def cancel(self) -> None:
        with self._lock:
            if self._event.is_set():
                return
            self._cancel_requested_at = perf_counter()
            self._event.set()
            callbacks, self._callbacks = self._callbacks, []
        for callback in callbacks:
            callback()

    def register(self, callback: Callable[[], None]) -> None:
        with self._lock:
            cancelled = self._event.is_set()
            if not cancelled:
                self._callbacks.append(callback)
        if cancelled:
            callback()

    def unregister(self, callback: Callable[[], None]) -> None:
        with self._lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def cancel_requested_at(self) -> float | None:
        return self._cancel_requested_at


class SequentialTemporalRunner:
    def validate(self, run_spec: TemporalRunSpec, processor: TemporalProcessor) -> None:
        if processor.processor_id != run_spec.processor_id:
            raise ValueError(
                f"Temporal processor mismatch: requested={run_spec.processor_id!r} "
                f"actual={processor.processor_id!r}."
            )
        if processor.temporal_capability not in {
            TemporalExecutionCapability.STATELESS_FRAME,
            TemporalExecutionCapability.STATEFUL_SEQUENCE,
        }:
            raise ValueError("Processor does not declare a temporal capability.")

    def run(
        self,
        *,
        run_spec: TemporalRunSpec,
        reader: TemporalFrameReader,
        read_spec: TemporalReadSpec,
        processor: TemporalProcessor,
        cancellation: TemporalCancellationToken | None = None,
        observation_sink: Callable[[TemporalObservation], None] | None = None,
        retain_observations: bool = True,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> TemporalRunOutcome:
        started_at = perf_counter()
        self.validate(run_spec, processor)
        if read_spec.input_snapshot is not run_spec.input_snapshot:
            raise ValueError("Reader and run must use the same frozen input snapshot.")
        token = cancellation or TemporalCancellationToken()
        observations: list[TemporalObservation] = []
        issues: list[TemporalRunIssue] = []
        visited = 0
        succeeded = 0
        decoded_bytes = 0
        mask_bytes = 0
        reader_open = False
        reader_closed = False
        reader_close_lock = Lock()
        interrupt_reader = None
        interrupt_processor = None
        flush_observations = None
        processor_open = False
        terminal_reason = "failed"
        status = TemporalRunStatus.FAILED
        previous_timestamp_ns: int | None = None
        previous_timestamp_ref = None
        live_source_identity: tuple[str, str, str, str, int | None] | None = None
        flush_source_refs = {
            entry.sequence_number: entry.source_frame_ref
            for entry in run_spec.input_snapshot.entries
        }
        source_image_sizes: dict[int, tuple[int, int]] = {}
        try:
            request_stop = getattr(processor, "request_stop", None)
            if callable(request_stop):
                def interrupt_processor():
                    request_stop("cancelled")
                token.register(interrupt_processor)
            if token.is_cancelled:
                raise RuntimeError("Temporal run cancelled before processor open")
            processor_open = True
            processor.open(
                TemporalExecutionContext(
                    run_id=run_spec.run_id,
                    params={**dict(run_spec.params), "_processing_scale": run_spec.processing_scale},
                )
            )
            reader.open(read_spec)
            reader_open = True

            def interrupt_reader() -> None:
                nonlocal reader_closed
                with reader_close_lock:
                    if reader_open and not reader_closed:
                        reader.close("cancelled")
                        reader_closed = True

            token.register(interrupt_reader)
            while not token.is_cancelled:
                packet = reader.read_next()
                if token.is_cancelled:
                    status = TemporalRunStatus.CANCELLED
                    terminal_reason = "cancelled"
                    break
                if packet is None:
                    if token.is_cancelled:
                        status = TemporalRunStatus.CANCELLED
                        terminal_reason = "cancelled"
                    elif (
                        run_spec.scope != "live"
                        and visited < len(run_spec.input_snapshot.entries)
                    ):
                        issues.append(
                            TemporalRunIssue(
                                code="input_ended_early",
                                message=(
                                    "Temporal reader ended before the frozen input "
                                    f"snapshot: visited={visited}, "
                                    f"requested={len(run_spec.input_snapshot.entries)}."
                                ),
                                sequence_number=visited,
                            )
                        )
                        status = (
                            TemporalRunStatus.PARTIAL
                            if succeeded
                            else TemporalRunStatus.FAILED
                        )
                        terminal_reason = "input_incomplete"
                    else:
                        status = TemporalRunStatus.COMPLETED
                        terminal_reason = "completed"
                    break
                input_issue = _offline_input_contract_issue(
                    run_spec,
                    packet,
                    entry_index=visited,
                )
                if input_issue is not None:
                    issues.append(input_issue)
                    status = (
                        TemporalRunStatus.PARTIAL
                        if succeeded
                        else TemporalRunStatus.FAILED
                    )
                    terminal_reason = "input_contract_failed"
                    break
                flush_source_refs[packet.sequence_number] = (
                    packet.source_frame_ref
                )
                if (
                    packet.image is not None
                    and len(getattr(packet.image, "shape", ())) >= 2
                ):
                    source_image_sizes[packet.sequence_number] = (
                        int(packet.image.shape[1]),
                        int(packet.image.shape[0]),
                    )
                visited += 1
                if visited > run_spec.budget.max_frame_count:
                    issues.append(
                        TemporalRunIssue(
                            code="temporal_frame_count_budget_exceeded",
                            message=(
                                "Temporal frame-count budget exceeded: "
                                f"{visited} > "
                                f"{run_spec.budget.max_frame_count}."
                            ),
                            sequence_number=packet.sequence_number,
                        )
                    )
                    status = (
                        TemporalRunStatus.PARTIAL
                        if succeeded
                        else TemporalRunStatus.FAILED
                    )
                    terminal_reason = "frame_count_budget_exceeded"
                    break
                packet_bytes = int(
                    getattr(packet.image, "nbytes", 0) or 0
                )
                decoded_bytes += packet_bytes
                if decoded_bytes > run_spec.budget.max_decoded_bytes:
                    issues.append(
                        TemporalRunIssue(
                            code="temporal_decoded_byte_budget_exceeded",
                            message=(
                                "Temporal decoded-byte budget exceeded: "
                                f"{decoded_bytes} > "
                                f"{run_spec.budget.max_decoded_bytes}."
                            ),
                            sequence_number=packet.sequence_number,
                        )
                    )
                    status = (
                        TemporalRunStatus.PARTIAL
                        if succeeded
                        else TemporalRunStatus.FAILED
                    )
                    terminal_reason = "decoded_byte_budget_exceeded"
                    break
                source_issue, current_live_source_identity = (
                    _live_source_identity_issue(
                        run_spec,
                        packet,
                        previous_identity=live_source_identity,
                    )
                )
                if current_live_source_identity is not None:
                    live_source_identity = current_live_source_identity
                if source_issue is not None:
                    issues.append(source_issue)
                    if run_spec.gap_policy != "reset":
                        status = (
                            TemporalRunStatus.PARTIAL
                            if succeeded
                            else TemporalRunStatus.FAILED
                        )
                        terminal_reason = "gap_failed"
                        break
                    processor.reset(source_issue.code)
                    previous_timestamp_ns = None
                    previous_timestamp_ref = None
                if packet.gap is not None:
                    issues.append(
                        TemporalRunIssue(
                            code=packet.gap.reason.value,
                            message=packet.gap.message,
                            sequence_number=packet.sequence_number,
                        )
                    )
                    if run_spec.gap_policy == "fail":
                        status = TemporalRunStatus.PARTIAL if succeeded else TemporalRunStatus.FAILED
                        terminal_reason = "gap_failed"
                        break
                    if run_spec.gap_policy == "reset":
                        processor.reset(packet.gap.reason.value)
                    if (
                        packet.timestamp_ns is not None
                        and packet.timestamp_quality is not TimestampQuality.UNAVAILABLE
                    ):
                        previous_timestamp_ns = packet.timestamp_ns
                        previous_timestamp_ref = packet.source_frame_ref
                    if progress_callback is not None:
                        progress_callback(
                            visited,
                            0 if run_spec.scope == "live" else len(run_spec.input_snapshot.entries),
                        )
                    continue
                timestamp_issue = _timestamp_order_issue(
                    run_spec,
                    packet,
                    previous_timestamp_ns=previous_timestamp_ns,
                    previous_timestamp_ref=previous_timestamp_ref,
                )
                if (
                    packet.timestamp_ns is not None
                    and packet.timestamp_quality is not TimestampQuality.UNAVAILABLE
                ):
                    previous_timestamp_ns = packet.timestamp_ns
                    previous_timestamp_ref = packet.source_frame_ref
                if timestamp_issue is not None:
                    issues.append(timestamp_issue)
                    if run_spec.gap_policy == "fail":
                        status = (
                            TemporalRunStatus.PARTIAL
                            if succeeded
                            else TemporalRunStatus.FAILED
                        )
                        terminal_reason = "gap_failed"
                        break
                    if run_spec.gap_policy == "reset":
                        processor.reset(timestamp_issue.code)
                    if progress_callback is not None:
                        progress_callback(
                            visited,
                            0
                            if run_spec.scope == "live"
                            else len(run_spec.input_snapshot.entries),
                        )
                    continue
                try:
                    processing_packet = _scaled_packet(packet, run_spec.processing_scale)
                    produced = processor.process(processing_packet)
                    if token.is_cancelled:
                        status = TemporalRunStatus.CANCELLED
                        terminal_reason = "cancelled"
                        break
                except Exception as exc:
                    if token.is_cancelled:
                        status = TemporalRunStatus.CANCELLED
                        terminal_reason = "cancelled"
                        break
                    issues.append(
                        TemporalRunIssue(
                            code="method_execution_failed",
                            message=f"{type(exc).__name__}: {exc}",
                            sequence_number=packet.sequence_number,
                        )
                    )
                    status = TemporalRunStatus.PARTIAL if succeeded else TemporalRunStatus.FAILED
                    terminal_reason = "method_failed"
                    break
                packet_observations = produced if isinstance(produced, tuple) else (produced,)
                if run_spec.processing_scale != 1.0:
                    packet_observations = tuple(
                        _normalize_observation_coordinates(item, run_spec.processing_scale)
                        for item in packet_observations
                    )
                packet_observations = tuple(
                    _attach_source_coordinate_contract(item, packet)
                    for item in packet_observations
                )
                if not packet_observations:
                    raise ValueError("Processor returned no explicit observation for a visited frame.")
                for observation in packet_observations:
                    if token.is_cancelled:
                        break
                    if observation.sequence_number != packet.sequence_number:
                        raise ValueError("Processor returned an observation for another sequence.")
                    if observation.source_frame_ref != packet.source_frame_ref:
                        raise ValueError("Processor changed the source frame identity.")
                    observation_mask_bytes = _mask_observation_bytes(
                        observation
                    )
                    mask_bytes += observation_mask_bytes
                    if mask_bytes > run_spec.budget.max_mask_bytes:
                        issues.append(
                            TemporalRunIssue(
                                code="temporal_mask_byte_budget_exceeded",
                                message=(
                                    "Temporal mask-byte budget exceeded: "
                                    f"{mask_bytes} > "
                                    f"{run_spec.budget.max_mask_bytes}."
                                ),
                                sequence_number=packet.sequence_number,
                            )
                        )
                        status = (
                            TemporalRunStatus.PARTIAL
                            if succeeded
                            else TemporalRunStatus.FAILED
                        )
                        terminal_reason = "mask_byte_budget_exceeded"
                        break
                    if observation_sink is not None:
                        observation_sink(observation)
                    if retain_observations:
                        observations.append(observation)
                if token.is_cancelled:
                    status = TemporalRunStatus.CANCELLED
                    terminal_reason = "cancelled"
                    break
                if terminal_reason == "mask_byte_budget_exceeded":
                    break
                if any(not item.pending for item in packet_observations):
                    succeeded += 1
                if progress_callback is not None:
                    progress_callback(
                        visited,
                        0 if run_spec.scope == "live" else len(run_spec.input_snapshot.entries),
                    )
            else:
                status = TemporalRunStatus.CANCELLED
                terminal_reason = "cancelled"
            if token.is_cancelled and status is TemporalRunStatus.FAILED:
                status = TemporalRunStatus.CANCELLED
                terminal_reason = "cancelled"
            if status is TemporalRunStatus.COMPLETED:
                flush = getattr(processor, "flush", None)
                if not callable(flush):
                    raise TypeError("Temporal processor must implement flush().")
                flush_observations = iter(flush() or ())
                if token.is_cancelled:
                    status = TemporalRunStatus.CANCELLED
                    terminal_reason = "cancelled"
                while not token.is_cancelled:
                    try:
                        observation = next(flush_observations)
                    except StopIteration:
                        break
                    if token.is_cancelled:
                        break
                    if not isinstance(observation, TemporalObservation):
                        raise _TemporalFlushContractError(
                            "Processor flush returned an invalid observation."
                        )
                    expected_ref = flush_source_refs.get(
                        observation.sequence_number
                    )
                    if (
                        expected_ref is None
                        or observation.source_frame_ref != expected_ref
                    ):
                        raise _TemporalFlushContractError(
                            "Processor flush returned an observation outside "
                            "the frozen input/source identity."
                        )
                    source_size = source_image_sizes.get(
                        observation.sequence_number
                    )
                    if source_size is not None:
                        observation = (
                            _attach_source_coordinate_contract_for_size(
                                observation,
                                width=source_size[0],
                                height=source_size[1],
                            )
                        )
                    if run_spec.processing_scale != 1.0:
                        observation = _normalize_observation_coordinates(observation, run_spec.processing_scale)
                    try:
                        mask_bytes += _mask_observation_bytes(observation)
                    except ValueError as exc:
                        raise _TemporalFlushContractError(str(exc)) from exc
                    if mask_bytes > run_spec.budget.max_mask_bytes:
                        issues.append(TemporalRunIssue(
                            code="temporal_mask_byte_budget_exceeded",
                            message=(
                                f"Temporal mask-byte budget exceeded: {mask_bytes} > "
                                f"{run_spec.budget.max_mask_bytes}."
                            ),
                            sequence_number=observation.sequence_number,
                        ))
                        status = TemporalRunStatus.PARTIAL if succeeded else TemporalRunStatus.FAILED
                        terminal_reason = "mask_byte_budget_exceeded"
                        break
                    if observation_sink is not None:
                        observation_sink(observation)
                    if retain_observations:
                        observations.append(observation)
                    if not observation.pending:
                        succeeded += 1
                if token.is_cancelled:
                    status = TemporalRunStatus.CANCELLED
                    terminal_reason = "cancelled"
        except Exception as exc:
            if token.is_cancelled:
                status = TemporalRunStatus.CANCELLED
                terminal_reason = "cancelled"
            else:
                issues.append(
                    TemporalRunIssue(
                        code=(
                            exc.code.value if isinstance(exc, TemporalRunBudgetExceeded) else
                            "flush_contract_failed"
                            if isinstance(exc, _TemporalFlushContractError)
                            else "run_execution_failed"
                        ),
                        message=f"{type(exc).__name__}: {exc}",
                        sequence_number=visited - 1 if visited else None,
                    )
                )
                status = TemporalRunStatus.PARTIAL if succeeded else TemporalRunStatus.FAILED
                if terminal_reason == "completed":
                    terminal_reason = "run_failed"
        finally:
            close_flush = getattr(flush_observations, "close", None)
            if callable(close_flush):
                try:
                    close_flush()
                except Exception as exc:
                    issues.append(TemporalRunIssue("method_flush_close_failed", str(exc)))
                    if status is TemporalRunStatus.COMPLETED:
                        status = TemporalRunStatus.FAILED
            if interrupt_processor is not None:
                token.unregister(interrupt_processor)
            if interrupt_reader is not None:
                token.unregister(interrupt_reader)
            if reader_open:
                try:
                    with reader_close_lock:
                        if not reader_closed:
                            reader.close(terminal_reason)
                            reader_closed = True
                except Exception as exc:
                    issues.append(
                        TemporalRunIssue("frame_reader_close_failed", f"{type(exc).__name__}: {exc}")
                    )
            if processor_open:
                try:
                    processor.close(terminal_reason)
                except Exception as exc:
                    issues.append(
                        TemporalRunIssue("method_close_failed", f"{type(exc).__name__}: {exc}")
                    )
                    if status is TemporalRunStatus.COMPLETED:
                        status = TemporalRunStatus.FAILED
        if token.cancel_requested_at is not None:
            cancellation_latency_ms = (
                perf_counter() - token.cancel_requested_at
            ) * 1000.0
            if cancellation_latency_ms > run_spec.budget.cancellation_latency_ms:
                issues.append(
                    TemporalRunIssue(
                        "temporal_cancellation_latency_budget_exceeded",
                        "Temporal cancellation latency budget exceeded: "
                        f"{cancellation_latency_ms:.3f} ms > "
                        f"{run_spec.budget.cancellation_latency_ms} ms.",
                    )
                )
        return TemporalRunOutcome(
            run_id=run_spec.run_id,
            status=status,
            requested_count=(
                visited
                if run_spec.scope == "live"
                else len(run_spec.input_snapshot.entries)
            ),
            visited_count=visited,
            observations=tuple(observations),
            issues=tuple(issues),
            duration_ms=(perf_counter() - started_at) * 1000.0,
            decoded_bytes=decoded_bytes,
            mask_bytes=mask_bytes,
        )


def _mask_observation_bytes(observation: TemporalObservation) -> int:
    if observation.output_kind != "track_mask_observation":
        return 0
    raw = observation.payload.get("mask_byte_count")
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise ValueError(
            "track_mask_observation requires non-negative mask_byte_count."
        )
    thumbnail_bytes = observation.payload.get("thumbnail_byte_count", 0)
    if type(thumbnail_bytes) is not int or thumbnail_bytes < 0:
        raise ValueError("track_mask_observation thumbnail_byte_count must be non-negative")
    return raw + thumbnail_bytes


def _live_source_identity_issue(
    run_spec: TemporalRunSpec,
    packet: DecodedFramePacket,
    *,
    previous_identity: tuple[str, str, str, str, int | None] | None,
) -> tuple[
    TemporalRunIssue | None,
    tuple[str, str, str, str, int | None] | None,
]:
    if run_spec.scope != "live" or packet.gap is not None:
        return None, previous_identity
    ref = packet.source_frame_ref
    current = (
        ref.asset_id,
        ref.asset_revision_id,
        str(ref.member_revision_id or ""),
        str(
            packet.timeline_placement.timeline_id
            if packet.timeline_placement is not None
            else ""
        ),
        packet.source_generation,
    )
    if previous_identity is None or current == previous_identity:
        return None, current
    return (
        TemporalRunIssue(
            code="source_identity_changed",
            message=(
                "Live temporal source identity changed without an explicit "
                "processor boundary; reset policy is required to continue. "
                f"Previous generation={previous_identity[4]!r}, "
                f"current generation={current[4]!r}."
            ),
            sequence_number=packet.sequence_number,
        ),
        current,
    )


def _timestamp_order_issue(
    run_spec: TemporalRunSpec,
    packet: DecodedFramePacket,
    *,
    previous_timestamp_ns: int | None,
    previous_timestamp_ref,
) -> TemporalRunIssue | None:
    current = packet.timestamp_ns
    if (
        current is None
        or packet.timestamp_quality is TimestampQuality.UNAVAILABLE
        or previous_timestamp_ns is None
    ):
        return None
    repeated_identity = packet.source_frame_ref == previous_timestamp_ref
    if run_spec.direction == "backward":
        invalid = current > previous_timestamp_ns or (
            current == previous_timestamp_ns and not repeated_identity
        )
    else:
        invalid = current < previous_timestamp_ns or (
            current == previous_timestamp_ns and not repeated_identity
        )
    if not invalid:
        return None
    return TemporalRunIssue(
        code="non_monotonic_timestamp",
        message=(
            "Temporal packet timestamp violates declared "
            f"{run_spec.direction} ordering: "
            f"previous={previous_timestamp_ns}, current={current}."
        ),
        sequence_number=packet.sequence_number,
    )


def _offline_input_contract_issue(
    run_spec: TemporalRunSpec,
    packet: DecodedFramePacket,
    *,
    entry_index: int,
) -> TemporalRunIssue | None:
    if run_spec.scope == "live":
        return None
    entries = run_spec.input_snapshot.entries
    if entry_index >= len(entries):
        return TemporalRunIssue(
            code="input_snapshot_mismatch",
            message=(
                "Temporal reader returned a packet beyond the frozen input snapshot: "
                f"sequence={packet.sequence_number}, requested={len(entries)}."
            ),
            sequence_number=packet.sequence_number,
        )
    expected = entries[entry_index]
    mismatches = []
    if packet.sequence_number != expected.sequence_number:
        mismatches.append(
            "sequence_number "
            f"expected={expected.sequence_number} actual={packet.sequence_number}"
        )
    if packet.source_frame_ref != expected.source_frame_ref:
        mismatches.append("source_frame_ref")
    if packet.timeline_placement != expected.timeline_placement:
        mismatches.append("timeline_placement")
    if not mismatches:
        return None
    return TemporalRunIssue(
        code="input_snapshot_mismatch",
        message=(
            "Temporal reader packet does not match the frozen input snapshot: "
            + ", ".join(mismatches)
            + "."
        ),
        sequence_number=expected.sequence_number,
    )


def _scaled_packet(packet: DecodedFramePacket, scale: float) -> DecodedFramePacket:
    if scale == 1.0 or packet.image is None:
        return packet
    width = max(1, round(packet.image.shape[1] * scale))
    height = max(1, round(packet.image.shape[0] * scale))
    return replace(packet, image=cv2.resize(packet.image, (width, height), interpolation=cv2.INTER_AREA))


def _normalize_observation_coordinates(observation: TemporalObservation, scale: float) -> TemporalObservation:
    payload = dict(observation.payload)
    if observation.output_kind == "optical_flow_metric":
        for name in ("mean_magnitude", "max_magnitude"):
            if name in payload:
                payload[name] = float(payload[name]) / scale
    if isinstance(payload.get("bbox"), (list, tuple)) and len(payload["bbox"]) == 4:
        payload["bbox"] = [float(value) / scale for value in payload["bbox"]]
    regions = []
    for region in payload.get("regions") or ():
        normalized = dict(region)
        bbox = normalized.get("bbox")
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            normalized["bbox"] = [float(value) / scale for value in bbox]
        outline = normalized.get("outline")
        if isinstance(outline, (list, tuple)):
            normalized["outline"] = [
                [float(point[0]) / scale, float(point[1]) / scale]
                for point in outline
                if isinstance(point, (list, tuple)) and len(point) >= 2
            ]
        regions.append(normalized)
    if "regions" in payload:
        payload["regions"] = regions
    vectors = []
    for vector in payload.get("vectors") or ():
        if not isinstance(vector, dict):
            continue
        vectors.append(
            {
                **vector,
                "x": float(vector.get("x", 0.0)) / scale,
                "y": float(vector.get("y", 0.0)) / scale,
                "dx": float(vector.get("dx", 0.0)) / scale,
                "dy": float(vector.get("dy", 0.0)) / scale,
            }
        )
    if "vectors" in payload:
        payload["vectors"] = vectors
    for key in (
        "interframe_transform",
        "raw_path_transform",
        "smoothed_path_transform",
        "correction_transform",
    ):
        value = payload.get(key)
        if isinstance(value, dict):
            payload[key] = _normalize_transform_payload(value, scale)
    trajectory_sample = payload.get("image_trajectory_sample")
    if isinstance(trajectory_sample, dict):
        payload["image_trajectory_sample"] = {
            **trajectory_sample,
            "x": float(trajectory_sample.get("x", 0.0)) / scale,
            "y": float(trajectory_sample.get("y", 0.0)) / scale,
        }
    valid_rect = payload.get("valid_rect")
    if isinstance(valid_rect, dict):
        payload["valid_rect"] = {
            name: float(valid_rect.get(name, 0.0)) / scale
            for name in ("x", "y", "width", "height")
        }
    tracks = payload.get("tracks")
    if isinstance(tracks, dict):
        summary = dict(tracks)
        normalized_sample = []
        for item in summary.get("sample") or ():
            if not isinstance(item, dict):
                continue
            normalized = dict(item)
            for key in ("source", "target"):
                point = normalized.get(key)
                if isinstance(point, (list, tuple)) and len(point) == 2:
                    normalized[key] = [float(point[0]) / scale, float(point[1]) / scale]
            # lk_error is a patch intensity difference; only fb_error is a distance.
            if isinstance(normalized.get("fb_error"), (int, float)):
                normalized["fb_error"] = float(normalized["fb_error"]) / scale
            normalized_sample.append(normalized)
        summary["sample"] = normalized_sample
        payload["tracks"] = summary
    if payload.get("schema_version") == "screph.feature_track_set_2d.v1":
        for key in ("source_points", "target_points"):
            payload[key] = [
                [float(point[0]) / scale, float(point[1]) / scale]
                for point in payload.get(key) or ()
            ]
        for key in ("source_size", "target_size"):
            size = payload.get(key)
            if isinstance(size, (list, tuple)) and len(size) == 2:
                payload[key] = [round(float(size[0]) / scale), round(float(size[1]) / scale)]
        if isinstance(payload.get("fb_error"), list):
            payload["fb_error"] = [
                None if value is None else float(value) / scale
                for value in payload["fb_error"]
            ]
    quality = payload.get("quality")
    if isinstance(quality, dict):
        quality = dict(quality)
        # The pose residual is in normalized camera coordinates, not in pixels.
        pixel_keys = ("median_fb_error",) if observation.output_kind == "camera_pose_se3" else ("median_fb_error", "residual")
        for key in pixel_keys:
            if isinstance(quality.get(key), (int, float)):
                quality[key] = float(quality[key]) / scale
        payload["quality"] = quality
    payload["processing_scale"] = scale
    return TemporalObservation(
        observation.sequence_number, observation.source_frame_ref,
        observation.output_kind, payload, observation.empty,
    )


def _attach_source_coordinate_contract(
    observation: TemporalObservation,
    packet: DecodedFramePacket,
) -> TemporalObservation:
    """Tag spatial payloads with the exact decoded source-image geometry."""

    payload = dict(observation.payload)
    has_bbox = (
        isinstance(payload.get("bbox"), (list, tuple))
        and len(payload["bbox"]) == 4
    )
    has_spatial_collection = any(
        isinstance(payload.get(key), (list, tuple))
        and bool(payload.get(key))
        for key in ("regions", "vectors")
    )
    if not has_bbox and not has_spatial_collection:
        return observation
    image = packet.image
    if image is None or len(getattr(image, "shape", ())) < 2:
        return observation
    height, width = int(image.shape[0]), int(image.shape[1])
    if width <= 0 or height <= 0:
        return observation
    return _attach_source_coordinate_contract_for_size(
        observation,
        width=width,
        height=height,
    )


def _attach_source_coordinate_contract_for_size(
    observation: TemporalObservation,
    *,
    width: int,
    height: int,
) -> TemporalObservation:
    payload = dict(observation.payload)
    has_bbox = (
        isinstance(payload.get("bbox"), (list, tuple))
        and len(payload["bbox"]) == 4
    )
    has_spatial_collection = any(
        isinstance(payload.get(key), (list, tuple))
        and bool(payload.get(key))
        for key in ("regions", "vectors")
    )
    if (
        (not has_bbox and not has_spatial_collection)
        or width <= 0
        or height <= 0
    ):
        return observation
    contract = {
        "space": "source_image_px",
        "units": "px",
        "origin": "top_left",
        "image_size_px": {
            "width": width,
            "height": height,
        },
    }
    if has_bbox:
        payload.setdefault("bbox_coordinate_contract", contract)
    payload.setdefault("spatial_coordinate_contract", contract)
    return TemporalObservation(
        observation.sequence_number,
        observation.source_frame_ref,
        observation.output_kind,
        payload,
        observation.empty,
    )


def _normalize_transform_payload(value: dict, scale: float) -> dict:
    payload = dict(value)
    matrix = np.asarray(payload.get("matrix"), dtype=np.float64)
    if matrix.shape != (3, 3) or not np.all(np.isfinite(matrix)):
        raise ValueError("Temporal transform payload must contain a finite 3x3 matrix")
    processing_to_source = np.diag((1.0 / scale, 1.0 / scale, 1.0))
    source_to_processing = np.diag((scale, scale, 1.0))
    payload["matrix"] = (
        processing_to_source @ matrix @ source_to_processing
    ).tolist()
    for key in ("source_size", "target_size"):
        size = payload.get(key)
        if isinstance(size, (list, tuple)) and len(size) == 2:
            payload[key] = [
                round(float(size[0]) / scale),
                round(float(size[1]) / scale),
            ]
    if isinstance(payload.get("residual"), (int, float)):
        payload["residual"] = float(payload["residual"]) / scale
    return payload


__all__ = [
    "SequentialTemporalRunner",
    "TemporalCancellationToken",
    "TemporalProcessor",
]
