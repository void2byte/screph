"""Typed service over settings stores and schema."""

from __future__ import annotations

import copy
from dataclasses import replace
from typing import Any, MutableMapping

from .issues import (
    SettingsIssue,
    SettingsIssueReporter,
    SettingsIssueSeverity,
    get_settings_issue_reporter,
)
from .registry import SettingsRegistry
from .schema import FallbackPolicy, SettingSpec, SettingsValidationError
from .stores import MISSING, get_nested, set_nested


UNSET = object()


class SettingsService:
    def __init__(
        self,
        registry: SettingsRegistry,
        store,
        *,
        issue_reporter: SettingsIssueReporter | None = None,
        auto_load: bool = True,
        strict_unknown_keys: bool = True,
    ) -> None:
        self.registry = registry
        self.store = store
        self.issue_reporter = issue_reporter or get_settings_issue_reporter()
        self.strict_unknown_keys = strict_unknown_keys
        self._data: dict[str, Any] = {}
        self._load_error: str | None = None
        self._has_accepted_load = False
        if auto_load:
            self.load()

    @property
    def has_accepted_load(self) -> bool:
        return self._has_accepted_load

    @property
    def load_error(self) -> str | None:
        return self._load_error

    def accept_loaded(self, data: MutableMapping[str, Any]) -> None:
        """Accept an owner-verified snapshot, including a deliberately empty store."""
        self._data = copy.deepcopy(dict(data))
        self._load_error = None
        self._has_accepted_load = True

    def mark_load_failed(self, error: Exception) -> None:
        """Retain the last accepted values without treating defaults as loaded."""
        self._load_error = str(error)

    def ensure_writable(self) -> None:
        if self._load_error is not None:
            raise SettingsValidationError(
                "Settings store is unavailable; reload or explicitly reset it"
            )

    def load(self) -> bool:
        try:
            loaded = self.store.load()
            self.accept_loaded(loaded)
        except Exception as exc:
            self.mark_load_failed(exc)
            self._report_issue(
                key="settings.load",
                message="Failed to load settings. Last accepted values or defaults remain in use.",
                reason=type(exc).__name__,
                details=str(exc),
                severity=SettingsIssueSeverity.ERROR,
            )
            return False
        return True

    def save(self) -> None:
        self.ensure_writable()
        self.store.save(self._data)

    def get(
        self,
        key: str,
        default: Any = UNSET,
        expected_type: type | None = None,
    ) -> Any:
        spec = self._resolve_spec(
            key,
            default=default,
            expected_type=expected_type,
        )
        if (
            self._load_error is not None
            and not self._has_accepted_load
            and spec.fallback_policy == FallbackPolicy.FAIL_CLOSED.value
        ):
            raise SettingsValidationError(
                f"{spec.key} is unavailable because settings could not be loaded"
            )
        raw_value = get_nested(self._data, spec.key, MISSING)
        if raw_value is MISSING:
            return self._default_for(spec, default)

        try:
            return copy.deepcopy(spec.validate(raw_value))
        except SettingsValidationError as exc:
            if spec.fallback_policy == FallbackPolicy.FAIL_CLOSED.value:
                raise
            fallback = self._default_for(spec, default)
            self._report_issue(
                key=spec.key,
                owner=spec.owner,
                message="Invalid setting value. Default value is in use.",
                reason=type(exc).__name__,
                details="Invalid redacted setting value." if spec.redact else str(exc),
                fallback_value="***" if spec.redact else copy.deepcopy(fallback),
                severity=SettingsIssueSeverity.ERROR,
            )
            return fallback

    def set(self, key: str, value: Any) -> None:
        spec = self._resolve_spec(key)
        validated = copy.deepcopy(spec.validate(value))
        set_nested(self._data, spec.key, validated)
        self.save()

    def update(self, payload: MutableMapping[str, Any]) -> None:
        candidate = copy.deepcopy(self._data)
        for key, value in self._flatten(payload):
            spec = self._resolve_spec(key)
            set_nested(candidate, spec.key, copy.deepcopy(spec.validate(value)))
        # Validation must finish before any value is applied or written.
        # As with set(), a failed save leaves the change active in this session.
        self._data.clear()
        self._data.update(candidate)
        self.save()

    def _flatten(self, payload: MutableMapping[str, Any], prefix: str = ""):
        for key, value in payload.items():
            dotted = f"{prefix}.{key}" if prefix else str(key)
            if (
                isinstance(value, dict)
                and self.registry.get(dotted) is None
                and (value or self.registry.descendants(dotted))
            ):
                yield from self._flatten(value, dotted)
            else:
                yield dotted, value

    def get_all(self, *, redact: bool = False) -> dict[str, Any]:
        data = copy.deepcopy(self._data)
        if not redact:
            return data
        for spec in self.registry.specs():
            if (
                spec.redact
                and get_nested(data, spec.key, MISSING) is not MISSING
            ):
                set_nested(data, spec.key, "***")
        return data

    def _resolve_spec(
        self,
        key: str,
        *,
        default: Any = UNSET,
        expected_type: type | None = None,
    ) -> SettingSpec:
        spec = self.registry.get(key)
        if spec is not None and expected_type is None:
            return spec
        if spec is not None and expected_type is not None:
            return replace(spec, value_type=expected_type)
        if self.strict_unknown_keys and default is UNSET:
            raise KeyError(f"Unknown setting key: {key}")
        if expected_type is None and default is not UNSET:
            expected_type = type(default) if default is not None else object
        return SettingSpec(
            key=key,
            value_type=expected_type or object,
            default=None if default is UNSET else default,
            owner="compat",
        )

    def _default_for(self, spec: SettingSpec, override: Any) -> Any:
        if override is not UNSET:
            return copy.deepcopy(override)
        return spec.default_value()

    def _report_issue(
        self,
        *,
        key: str,
        message: str,
        severity: SettingsIssueSeverity | str,
        owner: str = "",
        reason: str = "",
        details: str = "",
        fallback_value: Any = None,
    ) -> None:
        path = str(getattr(self.store, "path", "") or "")
        self.issue_reporter.report(
            SettingsIssue(
                key=key,
                owner=owner,
                store=type(self.store).__name__,
                path=path,
                reason=reason,
                message=message,
                details=details,
                fallback_value=fallback_value,
                severity=severity,
            )
        )
