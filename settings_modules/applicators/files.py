"""Files namespace applicator."""

from __future__ import annotations

import datetime
import os
from pathlib import Path
from dataclasses import dataclass
from typing import TypedDict

from .settings_access import load_applicator_setting


class ImageSaveOptions(TypedDict):
    format: str
    png_compression: int


@dataclass(frozen=True)
class FileNamingConfig:
    add_timestamp: bool
    timestamp_format: str
    image_format: str
    create_subdirs_by_date: bool

    def build_file_name(self, base_name: str) -> str:
        if self.add_timestamp:
            timestamp = datetime.datetime.now().strftime(self.timestamp_format)
            file_name = f"{base_name}_{timestamp}.{self.image_format}"
        else:
            file_name = f"{base_name}.{self.image_format}"
        if self.create_subdirs_by_date:
            date_dir = datetime.datetime.now().strftime("%Y-%m-%d")
            file_name = os.path.join(date_dir, file_name)
            if not os.path.exists(date_dir):
                os.makedirs(date_dir)
        return file_name


class FileSettingsApplicator:
    def __init__(self, settings_manager):
        self.settings_manager = settings_manager

    def _get(self, key: str, default, expected_type=None):
        return load_applicator_setting(
            self.settings_manager,
            key,
            default,
            expected_type=expected_type,
            context="FileSettingsApplicator",
        )

    def naming_config(self, extension: str | None = None) -> FileNamingConfig:
        return FileNamingConfig(
            add_timestamp=self._get(
                "files.add_timestamp",
                True,
                bool,
            ),
            timestamp_format=self._get(
                "files.timestamp_format",
                "%Y%m%d_%H%M%S",
                str,
            ),
            image_format=extension
            or self._get("files.image_format", "png", str),
            create_subdirs_by_date=self._get(
                "files.create_subdirs_by_date",
                False,
                bool,
            ),
        )

    def build_file_name(self, base_name: str, extension: str | None = None) -> str:
        return self.naming_config(extension).build_file_name(base_name)

    def image_save_options(self) -> ImageSaveOptions:
        png_compression = int(self._get("files.png_compression", 6, int))
        return {"format": "png", "png_compression": png_compression}

    def initial_save_directory(self, fallback: str | None = None) -> str:
        """Read the next manual-save destination; never change autosave policy."""
        value = self._get("files.initial_save_dir", "", str)
        if value:
            return os.fspath(Path(value).expanduser().resolve(strict=False))
        if fallback:
            return os.fspath(fallback)
        from project_core.paths import ProjectPathService
        from utils.app_paths import get_runtime_file

        return os.fspath(ProjectPathService(get_runtime_file()).managed_projects_root)
