from __future__ import annotations

import os
from pathlib import Path
import time


_WINDOWS_PUBLICATION_ATTEMPTS = 5


def publish_directory_without_overwrite(source: Path, target: Path) -> None:
    """Publish a staged run while tolerating only short-lived scanner locks."""

    for attempt in range(_WINDOWS_PUBLICATION_ATTEMPTS):
        if target.exists():
            raise FileExistsError(
                f"Industrial run directory already exists: {target}"
            )
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if target.exists():
                raise FileExistsError(
                    f"Industrial run directory already exists: {target}"
                )
            if attempt + 1 >= _WINDOWS_PUBLICATION_ATTEMPTS:
                raise
            time.sleep(0.02 * (attempt + 1))
