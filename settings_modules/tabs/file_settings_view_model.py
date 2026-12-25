"""Typed view-model for selector file settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from screen_selector.settings_schema import SELECTOR_USER_DEFAULTS
from settings_core.stores import get_nested


def _default(key: str) -> Any:
    return get_nested(SELECTOR_USER_DEFAULTS, key)


@dataclass(frozen=True)
class FileSettingsViewModel:
    add_timestamp: bool = _default("files.add_timestamp")
    timestamp_format: str = _default("files.timestamp_format")
    create_subdirs_by_date: bool = _default("files.create_subdirs_by_date")
    image_format: str = _default("files.image_format")
    jpg_quality: int = _default("files.jpg_quality")
    initial_save_dir: str = _default("files.initial_save_dir")

    @classmethod
    def load(cls, settings_manager) -> "FileSettingsViewModel":
        return cls(
            initial_save_dir=settings_manager.get_setting(
                "files.initial_save_dir", _default("files.initial_save_dir"), expected_type=str,
            ),
            add_timestamp=settings_manager.get_setting(
                "files.add_timestamp",
                _default("files.add_timestamp"),
                expected_type=bool,
            ),
            timestamp_format=settings_manager.get_setting(
                "files.timestamp_format",
                _default("files.timestamp_format"),
                expected_type=str,
            ),
            create_subdirs_by_date=settings_manager.get_setting(
                "files.create_subdirs_by_date",
                _default("files.create_subdirs_by_date"),
                expected_type=bool,
            ),
            image_format=settings_manager.get_setting(
                "files.image_format",
                _default("files.image_format"),
                expected_type=str,
            ),
            jpg_quality=settings_manager.get_setting(
                "files.jpg_quality",
                _default("files.jpg_quality"),
                expected_type=int,
            ),
        )

    def to_settings_dict(self) -> dict[str, dict[str, Any]]:
        return {
            "files": {
                "initial_save_dir": self.initial_save_dir,
                "add_timestamp": self.add_timestamp,
                "timestamp_format": self.timestamp_format,
                "create_subdirs_by_date": self.create_subdirs_by_date,
                "image_format": self.image_format,
                "jpg_quality": self.jpg_quality,
            }
        }
