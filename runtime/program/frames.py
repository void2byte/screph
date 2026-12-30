"""Application view of immutable camera pixels. No device discovery or native window types."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from runtime.sources import SourceFrame, SourceReadError


class FrameInvalidated(SourceReadError):
    """The source has revoked a borrowed pixel allocation."""

    def __init__(self):
        super().__init__("frame.invalidated")


@dataclass(frozen=True, slots=True, eq=False)
class FrameView:
    """One read-only BGR view. The packet owns its bytes and source identity."""

    packet: SourceFrame = field(repr=False)
    _image: np.ndarray = field(init=False, repr=False)

    def __post_init__(self):
        packet = self.packet
        if not isinstance(packet, SourceFrame):
            raise TypeError("frame.expected_packet")
        self.check_pixels()
        channels = {"bgr8": 3, "bgra8": 4}.get(packet.pixel_format)
        if (channels is None or packet.stride < channels * packet.width
                or len(packet.pixels) != packet.stride * packet.height):
            raise ValueError("frame.invalid_bgr_layout")
        # NumPy pins the view. A native owner can still invalidate its allocation.
        rows = np.frombuffer(packet.pixels, np.uint8).reshape(packet.height, packet.stride)
        color = rows[:, :packet.width * channels].reshape(packet.height, packet.width, channels)
        image = color[:, :, :3]
        if image.flags.writeable:
            raise ValueError("frame.mutable_pixels")
        object.__setattr__(self, "_image", image)

    def check_pixels(self):
        if not self.packet.pixels_valid:
            raise FrameInvalidated()

    @property
    def image(self) -> np.ndarray:
        self.check_pixels()
        return self._image

    @property
    def frame_ref(self):
        return self.packet.frame_ref

    @property
    def captured_at_ns(self):
        return self.frame_ref.captured_at_ns

    @property
    def sequence(self):
        return self.frame_ref.sequence

    def evidence(self):
        """Identify the original packet, including its stride, not a crop or encoded preview."""
        self.check_pixels()
        ref, packet = self.frame_ref, self.packet
        timing = {k: ref.metadata[k] for k in ("node", "clock", "timestamp_origin") if k in ref.metadata}
        return dict(session_id=ref.session_id, source_id=ref.source_id, frame_id=ref.frame_id,
                    captured_at_ns=ref.captured_at_ns, sequence=ref.sequence,
                    geometry=ref.coordinate_space_revision, frame_size=[packet.width, packet.height],
                    stride=packet.stride, pixel_format=packet.pixel_format,
                    coordinate_space="source_image_px", xxh3_128=packet.pixel_checksum,
                    **timing)
