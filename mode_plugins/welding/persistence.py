"""Bounded strict JSON persistence, without images, code, external paths or pickle."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from .model import Review, from_dict

MAX_BYTES = 512_000


def _object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate JSON field")
        value[key] = item
    return value


def load(path: str | Path) -> Review:
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Welding review exceeds 512 KB")
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Nonfinite JSON")))
        return from_dict(data)
    except (UnicodeError, RecursionError, TypeError, KeyError) as exc:
        raise ValueError("Invalid welding review JSON") from exc


def save(path: str | Path, review: Review) -> None:
    # Validate our own serializer through the same public reader before publication.
    raw = json.dumps(review.to_dict(), ensure_ascii=False, allow_nan=False,
                     separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise ValueError("Welding review exceeds 512 KB")
    from_dict(json.loads(raw))
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".welding-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        # Verify the staged bytes before the sole publication boundary.
        if temporary.read_bytes() != raw:
            raise OSError("Welding review staging verification failed")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
