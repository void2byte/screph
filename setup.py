#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Profile-aware setuptools entry point for Screph."""

from __future__ import annotations

import copy
import json
import os
import shutil
from fnmatch import fnmatchcase
from pathlib import Path

from setuptools import find_packages, setup
from setuptools.command.build_py import build_py as _build_py
from setuptools.command.sdist import sdist as _sdist

DEFAULT_BUILD_PROFILE = "full"
BUILD_PROFILE_ENV_NAMES = ("SCREPH_PACKAGE_PROFILE", "SCREPH_BUILD_PROFILE")
BUILD_PROFILE_MANIFEST_PATH = (
    Path(__file__).resolve().parent / "scripts" / "build_profile_manifest.json"
)
FALLBACK_BUILD_PROFILE_MANIFEST = {
    "default_profile": DEFAULT_BUILD_PROFILE,
    "profiles": {
        "full": {
            "python_package_excludes": [],
            "python_module_excludes": [],
            "runtime_entry_excludes": [],
            "nuitka_nofollow_imports": [],
            "nuitka_data_dir_excludes": [],
            "skip_protected_auth_build": False,
        },
        "public": {
            "python_package_excludes": [
                "auth",
                "auth.*",
                "auth_core",
                "auth_core.*",
                "ide_interaction.codegen",
                "ide_interaction.codegen.*",
            ],
            "python_module_excludes": [
                "llm.core.adapters.codegen",
                "pro_agent_main",
            ],
            "runtime_entry_excludes": [
                "langchain_core",
                "langgraph",
                "langsmith",
                "litellm",
                "markdown",
                "markdown_it",
                "mdurl",
                "pygments",
                "unidiff",
            ],
            "nuitka_nofollow_imports": [
                "auth",
                "auth_core",
                "ide_interaction.codegen",
                "llm.core.adapters.codegen",
            ],
            "nuitka_data_dir_excludes": ["ide_interaction\\codegen\\prompts"],
            "skip_protected_auth_build": True,
        },
    },
}


def load_build_profile_manifest(path: Path | None = None) -> dict:
    manifest_path = path or BUILD_PROFILE_MANIFEST_PATH
    if manifest_path.exists():
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    return copy.deepcopy(FALLBACK_BUILD_PROFILE_MANIFEST)


def resolve_build_profile(
    requested: str | None = None, *, manifest: dict | None = None
) -> str:
    manifest = manifest or load_build_profile_manifest()
    profiles = manifest.get("profiles", {})

    candidate = str(requested or "").strip().lower()
    if not candidate:
        for env_name in BUILD_PROFILE_ENV_NAMES:
            raw_value = str(os.environ.get(env_name, "") or "").strip().lower()
            if raw_value:
                candidate = raw_value
                break
    if not candidate:
        candidate = str(manifest.get("default_profile", DEFAULT_BUILD_PROFILE)).strip().lower()
    if candidate not in profiles:
        available = ", ".join(sorted(profiles))
        raise ValueError(f"Unknown build profile '{candidate}'. Available profiles: {available}")
    return candidate


def get_build_profile_config(
    profile: str | None = None, *, manifest: dict | None = None
) -> dict:
    manifest = manifest or load_build_profile_manifest()
    profile_name = resolve_build_profile(profile, manifest=manifest)
    return dict(manifest["profiles"][profile_name])


def get_package_excludes(profile: str | None = None) -> list[str]:
    config = get_build_profile_config(profile)
    excludes = ["tests", "tests.*"]
    excludes.extend(str(value) for value in config.get("python_package_excludes", []))
    return excludes


def get_module_excludes(profile: str | None = None) -> list[str]:
    config = get_build_profile_config(profile)
    return [str(value) for value in config.get("python_module_excludes", [])]


def module_matches_patterns(module_name: str, patterns: list[str] | tuple[str, ...]) -> bool:
    return any(fnmatchcase(module_name, pattern) for pattern in patterns)


def discover_packages(profile: str | None = None) -> list[str]:
    return find_packages(exclude=get_package_excludes(profile))


def get_sdist_path_excludes(profile: str | None = None) -> list[str]:
    config = get_build_profile_config(profile)
    excluded_paths: set[str] = set()

    for pattern in config.get("python_package_excludes", []):
        package_name = str(pattern)
        if package_name.endswith(".*"):
            package_name = package_name[:-2]
        if package_name:
            excluded_paths.add("/".join(package_name.split(".")))

    for module_name in config.get("python_module_excludes", []):
        excluded_paths.add("/".join(str(module_name).split(".")) + ".py")

    return sorted(excluded_paths)


class ProfileAwareBuildPy(_build_py):
    """Skip private-only package modules for the selected distribution profile."""

    def find_all_modules(self):
        modules = super().find_all_modules()
        excluded_modules = get_module_excludes()
        if not excluded_modules:
            return modules

        filtered = []
        for package, module, module_file in modules:
            module_name = f"{package}.{module}" if package else module
            if module_matches_patterns(module_name, excluded_modules):
                continue
            filtered.append((package, module, module_file))
        return filtered


class ProfileAwareSdist(_sdist):
    """Prune private-only sources from source distributions for public builds."""

    def make_release_tree(self, base_dir, files):
        super().make_release_tree(base_dir, files)
        excluded_paths = get_sdist_path_excludes()
        if not excluded_paths:
            return

        root = Path(base_dir)
        for relative_path in sorted(excluded_paths, key=len, reverse=True):
            target = root / relative_path
            if target.is_dir():
                shutil.rmtree(target)
            elif target.exists():
                target.unlink()


if __name__ == "__main__":
    setup(
        packages=discover_packages(),
        cmdclass={
            "build_py": ProfileAwareBuildPy,
            "sdist": ProfileAwareSdist,
        },
    )
