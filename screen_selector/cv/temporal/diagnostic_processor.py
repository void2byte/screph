"""Deterministic test/diagnostic processor for foundation verification."""

from __future__ import annotations

import hashlib

from screen_selector.capture.application.temporal_reader import DecodedFramePacket

from .contracts import (
    TemporalExecutionCapability,
    TemporalExecutionContext,
    TemporalObservation,
)


class FrameDigestDiagnosticProcessor:
    processor_id = "screph.diagnostic.frame_digest.v1"
    temporal_capability = TemporalExecutionCapability.STATELESS_FRAME

    def __init__(self) -> None:
        self._open = False

    def open(self, context: TemporalExecutionContext) -> None:
        del context
        if self._open:
            raise RuntimeError("Diagnostic processor is already open.")
        self._open = True

    def process(self, packet: DecodedFramePacket) -> TemporalObservation:
        if not self._open or packet.image is None:
            raise RuntimeError("Diagnostic processor requires an open image packet.")
        return TemporalObservation(
            sequence_number=packet.sequence_number,
            source_frame_ref=packet.source_frame_ref,
            output_kind="frame_diagnostic",
            payload={
                "shape": list(packet.image.shape),
                "sha256": hashlib.sha256(packet.image.tobytes()).hexdigest(),
                "mean_luma": float(packet.image.mean()),
            },
        )

    def reset(self, reason: str) -> None:
        del reason

    def close(self, reason: str) -> None:
        del reason
        self._open = False

    def flush(self) -> tuple[TemporalObservation, ...]:
        return ()


__all__ = ["FrameDigestDiagnosticProcessor"]
