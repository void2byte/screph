from __future__ import annotations

import logging
from typing import Any


logger = logging.getLogger(__name__)


def _read_member(value: Any, name: str) -> Any:
    member = getattr(value, name, None)
    return member() if callable(member) else member


def _enum_name(value: Any) -> str:
    name = getattr(value, "name", None)
    if name:
        return str(name)
    return str(value or "").rsplit(".", 1)[-1]


def _is_geolocation(value: Any) -> bool:
    return _enum_name(value).casefold() == "geolocation"


def _origin_for_log(origin: Any) -> str:
    scheme = str(_read_member(origin, "scheme") or "").casefold()
    host = str(_read_member(origin, "host") or "")
    port = _read_member(origin, "port")
    try:
        port_number = int(port)
    except (TypeError, ValueError):
        port_number = -1

    if host:
        suffix = f":{port_number}" if port_number >= 0 else ""
        return f"{scheme or 'unknown'}://{host}{suffix}"
    if scheme:
        return f"{scheme}://"
    return "<opaque>"


def _legacy_denied_policy() -> Any:
    from PySide6.QtWebEngineCore import QWebEnginePage

    return QWebEnginePage.PermissionPolicy.PermissionDeniedByUser


def install_webengine_geolocation_policy(
    page: Any,
    *,
    surface: str,
    policy_logger: logging.Logger | None = None,
) -> str:
    """Deny WebEngine geolocation without exposing page paths or query data.

    PySide 6.6 uses ``featurePermissionRequested``. Qt 6.8 replaced it with
    ``permissionRequested``; both APIs are supported so upgrading Qt cannot
    silently remove the privacy boundary.
    """

    existing_api = str(getattr(page, "_screph_geolocation_policy_api", "") or "")
    if existing_api:
        return existing_api

    log = policy_logger or logger
    modern_signal = getattr(page, "permissionRequested", None)
    if callable(getattr(modern_signal, "connect", None)):

        def deny_modern(permission: Any) -> None:
            permission_type = _read_member(permission, "permissionType")
            if not _is_geolocation(permission_type):
                return
            deny = getattr(permission, "deny", None)
            if not callable(deny):
                log.error(
                    "Cannot deny WebEngine geolocation permission: surface=%s api=permissionRequested",
                    surface,
                )
                return
            deny()
            log.info(
                "Denied WebEngine geolocation permission: surface=%s origin=%s",
                surface,
                _origin_for_log(_read_member(permission, "origin")),
            )

        modern_signal.connect(deny_modern)
        callbacks = [deny_modern]
        api = "permissionRequested"
    else:
        legacy_signal = getattr(page, "featurePermissionRequested", None)
        if not callable(getattr(legacy_signal, "connect", None)):
            log.warning(
                "WebEngine geolocation policy could not be installed: surface=%s",
                surface,
            )
            return "unsupported"

        def deny_legacy(origin: Any, feature: Any) -> None:
            if not _is_geolocation(feature):
                return
            page.setFeaturePermission(origin, feature, _legacy_denied_policy())
            log.info(
                "Denied WebEngine geolocation permission: surface=%s origin=%s",
                surface,
                _origin_for_log(origin),
            )

        legacy_signal.connect(deny_legacy)
        callbacks = [deny_legacy]
        api = "featurePermissionRequested"

    # Keep Python callbacks alive for the lifetime of the wrapped Qt object.
    setattr(page, "_screph_geolocation_policy_callbacks", callbacks)
    setattr(page, "_screph_geolocation_policy_api", api)
    return api
