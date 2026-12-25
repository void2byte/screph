from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from utils import webengine_privacy


REPO_ROOT = Path(__file__).resolve().parents[1]
DIRECT_LOCATION_API = re.compile(
    r"navigator\s*\.\s*geolocation|"
    r"Windows\.Devices\.Geolocation|"
    r"(?:from|import)\s+PySide6\.QtPositioning",
    re.IGNORECASE,
)
PRODUCTION_SOURCE_ROOTS = (
    "gui",
    "ide_interaction",
    "llm",
    "runtime",
    "screen_selector",
    "utils",
    "vision",
    "voice_control",
)
IGNORED_SOURCE_DIRS = {
    ".build",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
    "ScrephData",
}
IGNORED_LOCATION_AUDIT_FILE_PREFIXES = (
    # Monaco's TypeScript language worker embeds lib.dom.d.ts declarations,
    # including Navigator.geolocation, but does not execute that API.
    "ts.worker-",
)


class _Signal:
    def __init__(self) -> None:
        self.callbacks = []

    def connect(self, callback) -> None:
        self.callbacks.append(callback)

    def emit(self, *args) -> None:
        for callback in self.callbacks:
            callback(*args)


class _EnumValue:
    def __init__(self, name: str) -> None:
        self.name = name


class _Origin:
    def __init__(self, scheme: str, host: str, port: int, path: str) -> None:
        self._scheme = scheme
        self._host = host
        self._port = port
        self.path = path

    def scheme(self) -> str:
        return self._scheme

    def host(self) -> str:
        return self._host

    def port(self) -> int:
        return self._port


class _ModernPermission:
    def __init__(self, permission_type: str, origin: _Origin) -> None:
        self._permission_type = _EnumValue(permission_type)
        self._origin = origin
        self.denied = False

    def permissionType(self):
        return self._permission_type

    def origin(self):
        return self._origin

    def deny(self) -> None:
        self.denied = True


class _ModernPage:
    def __init__(self) -> None:
        self.permissionRequested = _Signal()
        self.featurePermissionRequested = _Signal()


class _LegacyPage:
    def __init__(self) -> None:
        self.featurePermissionRequested = _Signal()
        self.decisions = []

    def setFeaturePermission(self, origin, feature, policy) -> None:
        self.decisions.append((origin, feature, policy))


def test_modern_policy_denies_only_geolocation_and_logs_origin(caplog):
    page = _ModernPage()
    origin = _Origin("https", "example.test", 8443, "/private?token=secret")
    location = _ModernPermission("Geolocation", origin)
    camera = _ModernPermission("MediaVideoCapture", origin)

    with caplog.at_level(logging.INFO, logger=webengine_privacy.__name__):
        api = webengine_privacy.install_webengine_geolocation_policy(
            page,
            surface="test.surface",
        )
        page.permissionRequested.emit(camera)
        page.permissionRequested.emit(location)

    assert api == "permissionRequested"
    assert camera.denied is False
    assert location.denied is True
    assert "origin=https://example.test:8443" in caplog.text
    assert "private" not in caplog.text
    assert "secret" not in caplog.text
    assert page.featurePermissionRequested.callbacks == []


def test_legacy_policy_denies_only_geolocation(monkeypatch):
    denied_policy = object()
    monkeypatch.setattr(
        webengine_privacy,
        "_legacy_denied_policy",
        lambda: denied_policy,
    )
    page = _LegacyPage()
    origin = _Origin("http", "127.0.0.1", 3210, "/index.html")

    api = webengine_privacy.install_webengine_geolocation_policy(
        page,
        surface="test.legacy",
    )
    page.featurePermissionRequested.emit(origin, _EnumValue("Notifications"))
    page.featurePermissionRequested.emit(origin, _EnumValue("Geolocation"))

    assert api == "featurePermissionRequested"
    assert len(page.decisions) == 1
    assert page.decisions[0][0] is origin
    assert page.decisions[0][1].name == "Geolocation"
    assert page.decisions[0][2] is denied_policy


def test_policy_installation_is_idempotent():
    page = _ModernPage()

    first = webengine_privacy.install_webengine_geolocation_policy(
        page,
        surface="test.first",
    )
    second = webengine_privacy.install_webengine_geolocation_policy(
        page,
        surface="test.second",
    )

    assert first == second == "permissionRequested"
    assert len(page.permissionRequested.callbacks) == 1


def test_production_sources_do_not_call_location_apis_directly():
    violations = []
    for root_name in PRODUCTION_SOURCE_ROOTS:
        root = REPO_ROOT / root_name
        for current_dir, dir_names, file_names in os.walk(root):
            dir_names[:] = [
                name for name in dir_names if name not in IGNORED_SOURCE_DIRS
            ]
            current_path = Path(current_dir)
            for file_name in file_names:
                if file_name.startswith(IGNORED_LOCATION_AUDIT_FILE_PREFIXES):
                    continue
                path = current_path / file_name
                if path.suffix.casefold() not in {".html", ".js", ".py"}:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                if DIRECT_LOCATION_API.search(text):
                    violations.append(path.relative_to(REPO_ROOT).as_posix())

    assert violations == []
