"""Publish complete files, preserving existing outputs by default."""

from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager
from pathlib import Path
import tempfile
from time import sleep
from typing import Iterator, TextIO

logger = logging.getLogger(__name__)


def publish_staged_file(staging: Path, destination: Path, *, overwrite: bool = False) -> None:
    if overwrite:
        delays = iter((0.01, 0.02, 0.04, 0.08, 0.16, 0.32, 0.64))
        while True:
            try:
                os.replace(staging, destination)
                return
            except PermissionError as error:
                # Windows readers/scanners can temporarily deny deletion of
                # the destination. Retry only this atomic rename of the same
                # completed staging file; never remove the published target.
                if os.name != "nt" or getattr(error, "winerror", None) not in {5, 32, 33}:
                    raise
                delay = next(delays, None)
                if delay is None:
                    raise
                sleep(delay)
    # The existence check and publication must be one operation.
    os.link(staging, destination)
    try:
        staging.unlink()
    except OSError:
        logger.warning("Could not remove published staging file: %s", staging, exc_info=True)


@contextmanager
def _staged_text_writer(path: Path, *, overwrite: bool) -> Iterator[TextIO]:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        publish_staged_file(temporary, path, overwrite=overwrite)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove text staging file: %s", temporary, exc_info=True)


def write_json_atomic(path: Path, payload: dict, *, overwrite: bool = False) -> None:
    with _staged_text_writer(path, overwrite=overwrite) as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)


def write_text_atomic(path: Path, text: str, *, overwrite: bool = False) -> None:
    with _staged_text_writer(path, overwrite=overwrite) as stream:
        stream.write(text)
