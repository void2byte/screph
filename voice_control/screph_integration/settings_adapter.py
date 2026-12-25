"""Transactional Screph settings boundary for portable voice consumers."""

from __future__ import annotations

import copy
import hashlib
import json
import threading
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any

from settings_core.stores import MISSING, get_nested, set_nested
from voice_control.settings_schema import iter_voice_specs


class VoiceSettingsTransactionError(RuntimeError):
    """Raised when a voice settings candidate cannot be committed safely."""


@dataclass(frozen=True, slots=True)
class VoiceSettingsSnapshot:
    """Immutable settings revision used to materialize one session request."""

    data: Mapping[str, Any]
    revision: str
    captured_at: str

    def get_setting(
        self,
        key: str,
        default: Any = None,
        expected_type: type | None = None,
    ) -> Any:
        value = _get_mapping_value(self.data, str(key))
        if value is MISSING:
            return copy.deepcopy(default)
        thawed = _thaw(value)
        if expected_type is None or isinstance(thawed, expected_type):
            return thawed
        return _coerce_expected(thawed, expected_type)

    def get_all_settings(self) -> dict[str, Any]:
        return _thaw(self.data)

    def get_all(self) -> dict[str, Any]:
        return self.get_all_settings()


class ScrephVoiceSettingsAdapter:
    """Validate and persist a complete voice settings candidate atomically."""

    def __init__(self, backend: Any) -> None:
        backend = _unwrap_backend(backend)
        if backend is None:
            raise ValueError("ScrephVoiceSettingsAdapter requires a backend")
        if not callable(getattr(backend, "get_all_settings", None)):
            raise TypeError(
                "Screph voice settings backend must provide get_all_settings()."
            )
        if not callable(getattr(backend, "save_settings", None)):
            raise TypeError(
                "Screph voice settings backend must provide save_settings()."
            )
        self._backend = backend
        self._specs = {spec.key: spec for spec in iter_voice_specs()}
        self._lock = threading.RLock()
        self._candidate: dict[str, Any] | None = None
        self._before: dict[str, Any] | None = None
        self._transaction_depth = 0

    @property
    def backend(self) -> Any:
        return self._backend

    def get_setting(
        self,
        key: str,
        default: Any = None,
        expected_type: type | None = None,
    ) -> Any:
        with self._lock:
            if self._candidate is not None:
                value = get_nested(self._candidate, str(key), MISSING)
                if value is MISSING:
                    return copy.deepcopy(default)
                value = copy.deepcopy(value)
                if expected_type is None or isinstance(value, expected_type):
                    return value
                return _coerce_expected(value, expected_type)
            return self._backend.get_setting(
                key,
                default,
                expected_type=expected_type,
            )

    def get(self, key: str, default: Any = None) -> Any:
        return self.get_setting(key, default)

    def get_all_settings(self) -> dict[str, Any]:
        with self._lock:
            if self._candidate is not None:
                return copy.deepcopy(self._candidate)
            return copy.deepcopy(self._backend.get_all_settings())

    def get_all(self) -> dict[str, Any]:
        return self.get_all_settings()

    def set_setting(self, key: str, value: Any) -> bool:
        return self._apply({str(key): value}, dotted=True)

    def set(self, key: str, value: Any, source: str = "manual") -> None:
        del source
        if not self.set_setting(key, value):
            raise VoiceSettingsTransactionError(
                f"Failed to save voice setting: {key}"
            )

    def update_settings(self, payload: Mapping[str, Any]) -> bool:
        return self._apply(dict(payload), dotted=False)

    def update(
        self,
        payload: Mapping[str, Any],
        source: str = "bulk_update",
    ) -> None:
        del source
        if not self.update_settings(payload):
            raise VoiceSettingsTransactionError(
                "Failed to update voice settings"
            )

    @contextmanager
    def transaction(self):
        """Stage nested calls and commit them as one validated candidate."""

        with self._lock:
            outermost = self._transaction_depth == 0
            if outermost:
                self._before = self._read_all()
                self._candidate = copy.deepcopy(self._before)
            self._transaction_depth += 1
            try:
                yield self
            except Exception:
                self._transaction_depth -= 1
                if outermost:
                    self._clear_transaction()
                raise
            else:
                self._transaction_depth -= 1
                if outermost:
                    self._commit_staged()

    def capture_snapshot(self) -> VoiceSettingsSnapshot:
        with self._lock:
            data = (
                copy.deepcopy(self._candidate)
                if self._candidate is not None
                else self._read_all()
            )
        canonical = json.dumps(
            data,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return VoiceSettingsSnapshot(
            data=_freeze(data),
            revision=hashlib.sha256(canonical).hexdigest(),
            captured_at=datetime.now(timezone.utc).isoformat(),
        )

    def flush_pending_save(self) -> bool:
        flush = getattr(self._backend, "flush_pending_save", None)
        return bool(flush()) if callable(flush) else True

    def _apply(
        self,
        payload: Mapping[str, Any],
        *,
        dotted: bool,
    ) -> bool:
        with self._lock:
            if self._candidate is not None:
                self._stage(payload, dotted=dotted)
                return True
        try:
            with self._lock:
                self._before = self._read_all()
                self._candidate = copy.deepcopy(self._before)
                self._stage(payload, dotted=dotted)
                self._commit_staged()
            return True
        except Exception:
            with self._lock:
                self._clear_transaction()
            return False

    def _stage(
        self,
        payload: Mapping[str, Any],
        *,
        dotted: bool,
    ) -> None:
        if self._candidate is None:
            raise VoiceSettingsTransactionError(
                "Voice settings transaction is not active."
            )
        entries = (
            tuple((str(key), value) for key, value in payload.items())
            if dotted
            else tuple(_flatten(payload))
        )
        for key, value in entries:
            spec = self._specs.get(key)
            if spec is not None:
                try:
                    value = spec.validate(value)
                except Exception as exc:
                    raise VoiceSettingsTransactionError(
                        f"Invalid voice settings value: {key}"
                    ) from exc
            elif _is_voice_owned_key(key):
                raise VoiceSettingsTransactionError(
                    f"Unknown voice settings key: {key}"
                )
            set_nested(self._candidate, key, copy.deepcopy(value))

    def _commit_staged(self) -> None:
        before = self._before
        candidate = self._candidate
        if before is None or candidate is None:
            raise VoiceSettingsTransactionError(
                "Voice settings transaction has no candidate."
            )
        if candidate == before:
            self._clear_transaction()
            return
        try:
            saved = bool(
                self._backend.save_settings(copy.deepcopy(candidate))
            )
        except Exception as exc:
            self._restore(before)
            self._clear_transaction()
            raise VoiceSettingsTransactionError(
                "Voice settings persistence failed."
            ) from exc
        if not saved:
            self._restore(before)
            self._clear_transaction()
            raise VoiceSettingsTransactionError(
                "Voice settings backend declined the candidate."
            )
        self._clear_transaction()

    def _restore(self, before: dict[str, Any]) -> None:
        try:
            restored = bool(
                self._backend.save_settings(copy.deepcopy(before))
            )
        except Exception as exc:
            raise VoiceSettingsTransactionError(
                "Voice settings rollback failed."
            ) from exc
        if not restored:
            raise VoiceSettingsTransactionError(
                "Voice settings rollback was declined."
            )

    def _read_all(self) -> dict[str, Any]:
        data = self._backend.get_all_settings()
        if not isinstance(data, dict):
            raise VoiceSettingsTransactionError(
                "Voice settings backend returned a non-object snapshot."
            )
        return copy.deepcopy(data)

    def _clear_transaction(self) -> None:
        self._candidate = None
        self._before = None
        self._transaction_depth = 0


def ensure_screph_voice_settings_adapter(
    backend: Any,
) -> ScrephVoiceSettingsAdapter:
    if isinstance(backend, ScrephVoiceSettingsAdapter):
        return backend
    return ScrephVoiceSettingsAdapter(backend)


def _unwrap_backend(backend: Any) -> Any:
    seen: set[int] = set()
    while backend is not None and hasattr(backend, "backend"):
        identity = id(backend)
        if identity in seen:
            break
        seen.add(identity)
        candidate = getattr(backend, "backend")
        if candidate is backend:
            break
        backend = candidate
    return backend


def _flatten(
    payload: Mapping[str, Any],
    prefix: str = "",
):
    for key, value in payload.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, Mapping):
            yield from _flatten(value, dotted)
        else:
            yield dotted, value


def _get_mapping_value(data: Mapping[str, Any], key: str) -> Any:
    current: Any = data
    for part in str(key).split("."):
        if not isinstance(current, Mapping) or part not in current:
            return MISSING
        current = current[part]
    return current


def _is_voice_owned_key(key: str) -> bool:
    return key == "voice_recognition" or key.startswith(
        "voice_recognition."
    ) or key == "voice_annotation" or key.startswith(
        "voice_annotation."
    ) or key == "ui_behavior" or key.startswith("ui_behavior.")


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {str(key): _freeze(item) for key, item in value.items()}
        )
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_freeze(item) for item in value)
    return copy.deepcopy(value)


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    return copy.deepcopy(value)


def _coerce_expected(value: Any, expected_type: type) -> Any:
    if expected_type is bool:
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"1", "true", "yes", "on"}:
                return True
            if normalized in {"0", "false", "no", "off"}:
                return False
        if isinstance(value, (int, float)):
            return bool(value)
        raise ValueError(f"Cannot coerce {value!r} to bool")
    return expected_type(value)


__all__ = [
    "ScrephVoiceSettingsAdapter",
    "VoiceSettingsSnapshot",
    "VoiceSettingsTransactionError",
    "ensure_screph_voice_settings_adapter",
]
