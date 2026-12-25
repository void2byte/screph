"""Keep the settings foundation independent of application composition and Qt."""

from __future__ import annotations

import ast
from importlib.util import resolve_name
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
ALLOWED_ROOTS = sys.stdlib_module_names | {"settings_core"}
# Qt-free translation of message texts; the rest of screph_process stays outside.
ALLOWED_MODULES = {"screph_process.messages"}


def _dependency_violations(source: str, package: str) -> list[str]:
    violations = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            name = "." * node.level + (node.module or "")
            try:
                modules = [resolve_name(name, package)]
            except ImportError:
                violations.append(f"{node.lineno}: invalid relative import {name}")
                continue
        else:
            continue
        for module in modules:
            if module in ALLOWED_MODULES:
                continue
            if module.split(".", 1)[0] not in ALLOWED_ROOTS:
                violations.append(f"{node.lineno}: {module}")
    return violations


def test_settings_core_depends_only_on_itself_and_stdlib() -> None:
    paths = sorted((ROOT / "settings_core").rglob("*.py"))
    assert paths, "settings_core source files were not found"
    violations = []
    for path in paths:
        package = ".".join(path.relative_to(ROOT).parent.parts)
        for violation in _dependency_violations(
            path.read_text(encoding="utf-8-sig"), package
        ):
            violations.append(f"{path.relative_to(ROOT).as_posix()}:{violation}")
    assert not violations, (
        "settings_core must remain Qt-free and domain-neutral; "
        "compose feature providers outside the core:\n" + "\n".join(violations)
    )


@pytest.mark.parametrize(
    ("source", "package", "rejected"),
    [
        ("from pathlib import Path\nfrom . import schema", "settings_core", False),
        ("from ..schema import SettingSpec", "settings_core.nested", False),
        ("import json, PySide6.QtCore as qt", "settings_core", True),
        ("from gui import app", "settings_core", True),
        ("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n import settings_modules", "settings_core", True),
        ("def load():\n from screen_selector import selector", "settings_core", True),
        ("from .. import gui", "settings_core", True),
        ("from screph_process.messages import translate", "settings_core", False),
        ("from screph_process import windows_job", "settings_core", True),
        ("import screph_process.windows_job", "settings_core", True),
    ],
)
def test_dependency_guard_checks_nested_and_relative_imports(
    source: str, package: str, rejected: bool
) -> None:
    assert bool(_dependency_violations(source, package)) is rejected


def test_all_settings_core_modules_import_without_site_packages() -> None:
    # A separate interpreter prevents pytest/Qt fixtures from hiding dependencies.
    script = """
import importlib
from pathlib import Path
import sys

sys.path.insert(0, str(Path.cwd()))
allowed = sys.stdlib_module_names | {'settings_core'}
allowed_modules = {'screph_process', 'screph_process.messages'}

class CoreDependencyGuard:
    def find_spec(self, fullname, path=None, target=None):
        if fullname not in allowed_modules and fullname.split('.', 1)[0] not in allowed:
            raise AssertionError('settings_core imported external module: ' + fullname)
        return None

sys.meta_path.insert(0, CoreDependencyGuard())
for path in sorted(Path('settings_core').rglob('*.py')):
    parts = path.with_suffix('').parts
    if parts[-1] == '__init__':
        parts = parts[:-1]
    importlib.import_module('.'.join(parts))
"""
    completed = subprocess.run(
        [sys.executable, "-I", "-S", "-c", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
