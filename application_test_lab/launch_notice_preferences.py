"""Local counter for the first four demonstration launch explanations."""

from __future__ import annotations

import logging
from pathlib import Path

from settings_core.stores import JsonSettingsStore, SettingsStoreError
from utils.app_paths import get_runtime_file


logger = logging.getLogger(__name__)

NOTICE_LIMIT = 4
_FORMAT = "screph.demo-launch-notice.v1"


def get_launch_notice_preferences_path() -> Path:
    return get_runtime_file("local_state", "application_test_lab_launch_notice.json")


class LaunchNoticePreferences:
    """Count actual popup presentations across application restarts."""

    def __init__(self, path: Path | None = None) -> None:
        self.store = JsonSettingsStore(path or get_launch_notice_preferences_path())

    def _count(self) -> int:
        try:
            document = self.store.load()
        except (SettingsStoreError, OSError) as error:
            logger.warning("Could not read demonstration launch notice count: %s", error)
            return 0
        if not document:
            return 0
        count = document.get("shown")
        if document.get("format") != _FORMAT or type(count) is not int or count < 0:
            logger.warning("Invalid demonstration launch notice count in %s", self.store.path)
            return 0
        return min(count, NOTICE_LIMIT)

    def should_show(self) -> bool:
        return self._count() < NOTICE_LIMIT

    def record_shown(self) -> None:
        count = self._count()
        if count >= NOTICE_LIMIT:
            return
        try:
            self.store.save({"format": _FORMAT, "shown": count + 1})
        except (OSError, SettingsStoreError) as error:
            logger.warning("Could not save demonstration launch notice count: %s", error)
