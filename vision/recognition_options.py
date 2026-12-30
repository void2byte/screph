"""Shared recognition reuse preferences for the server and desktop settings."""

REUSE_DEFAULTS = {
    "reuse_position": True,
    "reuse_misses": True,
    "reuse_text": True,
    "send_tracked_crop": True,
    "tracked_crop_percent": 25,
    "reuse_ttl_s": 30,
    "reuse_entries": 1024,
    "reuse_mib": 8,
}

REUSE_RANGES = {
    "tracked_crop_percent": (1, 100),
    "reuse_ttl_s": (1, 600),
    "reuse_entries": (1, 16384),
    "reuse_mib": (1, 128),
}


def is_valid_reuse_value(name: str, value: object) -> bool:
    """Validate a single unprefixed field, rejecting booleans in integer fields."""
    if name not in REUSE_DEFAULTS or type(value) is not type(REUSE_DEFAULTS[name]):
        return False
    if name in REUSE_RANGES:
        low, high = REUSE_RANGES[name]
        return low <= value <= high
    return True
