"""Independent WAV duration and explicit playback qualification."""
from pathlib import Path
import hashlib
import json
from math import isfinite
import wave

from PySide6.QtCore import QObject
from shiboken6 import isValid


def duration_expectation(path):
    """Read the clip independently of the playback position being checked."""
    path = Path(path)
    try:
        with wave.open(str(path), "rb") as source:
            return dict(duration_s=source.getnframes() / source.getframerate(), source="wav_frames")
    except (OSError, EOFError, wave.Error, ZeroDivisionError):
        pass
    # MP3 delivery may include encoder padding. The authored manifest duration
    # is accepted only for this exact file and content digest, never by text.
    try:
        clips = json.loads((path.parent / "manifest.json").read_text(encoding="utf-8"))["clips"]
        for entry in clips.values():
            seconds = entry.get("duration_seconds")
            if (entry.get("file") == path.name and type(seconds) in (int, float)
                    and isfinite(seconds) and seconds > 0
                    and entry.get("sha256") == hashlib.sha256(path.read_bytes()).hexdigest()):
                return dict(duration_s=float(seconds), source="verified_manifest")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return dict(duration_s=None, source="unavailable")


def playback_snapshot(audio):
    player = getattr(audio, "player", None)
    if isinstance(player, QObject) and not isValid(player):
        return {"player_available": False}
    def read(owner, name, default=None):
        method = getattr(owner, name, None)
        value = method() if callable(method) else default
        return getattr(value, "name", value)
    output = getattr(audio, "output", None)
    if isinstance(output, QObject) and not isValid(output):
        output = None
    return dict(player_available=player is not None,
                position_s=(read(player, "position", 0) or 0) / 1000,
                duration_s=(read(player, "duration", 0) or 0) / 1000,
                playback_state=read(player, "playbackState"),
                media_status=read(player, "mediaStatus"),
                muted=read(output, "isMuted"), volume=read(output, "volume"),
                started=bool(getattr(audio, "_started", False)),
                error=getattr(audio, "error", ""))


def qualify_playback(expected_s, snapshot, *, expected_source="wav_frames"):
    actual = snapshot.get("position_s", 0)
    tolerance = max(0.25, expected_s * 0.02) if expected_s is not None else None
    duration_matches = (abs(actual - expected_s) <= tolerance
                        if expected_s is not None else None)
    output_enabled = (not snapshot.get("muted") and (snapshot.get("volume") or 0) > 0)
    completed = (snapshot.get("started") and snapshot.get("media_status") == "EndOfMedia"
                 and not snapshot.get("error") and output_enabled)
    return dict(expected_duration_s=expected_s, actual_duration_s=actual,
                duration_delta_s=actual - expected_s if expected_s is not None else None,
                duration_tolerance_s=tolerance, duration_matches=duration_matches,
                output_enabled=output_enabled, played_to_end=bool(completed),
                passed=bool(duration_matches) if completed and expected_s is not None else False if not completed else None,
                expected_duration_source=expected_source if expected_s is not None else "unavailable")
