"""Non-destructive display transform for the selector base image."""

from __future__ import annotations

from dataclasses import dataclass


DISPLAY_CHANNELS = {"rgb", "red", "green", "blue", "gray"}


@dataclass(frozen=True)
class DisplayTransform:
    """Levels/LUT state applied only to presentation, never to source data."""

    channel: str = "rgb"
    low: float = 0.0
    high: float = 255.0
    lookup_table: tuple[tuple[int, int, int, int], ...] = ()

    def normalized(self) -> "DisplayTransform":
        channel = str(self.channel or "").strip().lower()
        if channel not in DISPLAY_CHANNELS:
            raise ValueError(f"Unsupported display channel: {self.channel!r}")
        low = max(0.0, min(255.0, float(self.low)))
        high = max(0.0, min(255.0, float(self.high)))
        if high <= low:
            raise ValueError(
                f"Display level range must be increasing: {low}..{high}"
            )
        table = tuple(
            tuple(max(0, min(255, int(value))) for value in row)
            for row in self.lookup_table
        )
        if table and (
            len(table) != 256
            or any(len(row) != 4 for row in table)
        ):
            raise ValueError(
                "Display lookup table must contain 256 RGBA rows."
            )
        return DisplayTransform(
            channel=channel,
            low=low,
            high=high,
            lookup_table=table,
        )

    @property
    def active(self) -> bool:
        normalized = self.normalized()
        return (
            normalized.channel != "rgb"
            or abs(normalized.low) > 1e-6
            or abs(normalized.high - 255.0) > 1e-6
        )


RAW_DISPLAY_TRANSFORM = DisplayTransform()
