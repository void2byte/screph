"""Owner-side bounded settings access and exact compare-and-set for Agent."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from contextlib import ExitStack, nullcontext
from functools import lru_cache

from settings_core.stores import set_nested, get_nested

MAX_VALUE_BYTES = 131072
MAX_PATCH_KEYS = 32
_CREDENTIAL_SEGMENTS = frozenset(
    {
        "api_key",
        "apikey",
        "access_token",
        "auth_token",
        "bearer_token",
        "client_secret",
        "password",
        "private_key",
        "secret",
        "token",
        "user_token",
        "refresh_token",
        "id_token",
        "session_token",
        "credential",
        "credentials",
    }
)


class AgentSettingError(ValueError):
    def __init__(self, code):
        self.code = "agent.settings." + code
        super().__init__(self.code)


def is_sensitive(spec, registry=None):
    segments = spec.key.lower().replace("-", "_").split(".")
    direct = (
        bool(spec.redact)
        or str(spec.scope) == "secret"
        or (
            not _is_ordinary_credential_path(spec)
            and any(_credential_name(segment) for segment in segments)
        )
    )
    if direct:
        return True
    if registry is not None:
        return any(
            is_sensitive(child) or str(child.scope) != "user"
            for child in registry.descendants(spec.key)
        )
    return False


def _is_ordinary_credential_path(spec):
    return (
        spec.key == "training.execution.ray.auth_token_path"
        and spec.owner == "training_execution"
        and not spec.redact
        and str(spec.scope) == "user"
    )


_CREDENTIAL_NAMES = _CREDENTIAL_SEGMENTS | {"authorization"}
_CREDENTIAL_MARKERS = (
    "api_key",
    "apikey",
    "password",
    "client_secret",
    "private_key",
    "access_token",
    "auth_token",
    "bearer_token",
    "user_token",
)


@lru_cache(maxsize=16384)
def _credential_text(name):
    # Every settings write classifies each key of the whole tree several
    # times; the verdict is a pure function of the text.
    name = name.lower().replace("-", "_")
    return name in _CREDENTIAL_NAMES or any(
        marker in name for marker in _CREDENTIAL_MARKERS
    )


def _credential_name(name):
    return _credential_text(str(name))


def exact_json(value, *, limit=MAX_VALUE_BYTES):
    try:
        encoded = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (ValueError, TypeError, RecursionError) as exc:
        raise AgentSettingError("value_not_json") from exc
    if len(encoded) > limit:
        raise AgentSettingError("value_too_large")
    return encoded


def value_revision(value):
    return hashlib.sha256(exact_json(value)).hexdigest()


def is_user_permission_setting(key):
    # Use the resolved SettingSpec key, including parent-object writes. An
    # Agent cannot lift a user restriction through a spelling/parent alias.
    protected = ("codex_agent.permission_mode", "ai_agent.policy", "ai_agent.competencies",
                 "ai_agent.enabled", "ai_agent.connected_agents")
    return any(key == item or key.startswith(item + ".") or item.startswith(key + ".")
               for item in protected)


class AgentSettingsService:
    max_patch_keys = MAX_PATCH_KEYS
    max_patch_bytes = MAX_VALUE_BYTES
    def __init__(self, manager, registry):
        self.manager = manager
        self.registry = registry

    def _spec(self, key):
        spec = self.registry.get(key)
        if spec is None:
            raise AgentSettingError("key_unknown")
        if is_sensitive(spec, self.registry):
            raise AgentSettingError("secret_mutation_blocked")
        if str(spec.scope) != "user":
            raise AgentSettingError("scope_read_only")
        return spec

    def read(self, key):
        spec = self._spec(key)
        # The getter is never called for credentials or generated/local state.
        value = self.manager.get_setting(spec.key, spec.default_value())
        if _contains_credentials(value, spec.key, self.registry):
            raise AgentSettingError("secret_mutation_blocked")
        from .agent_settings_structured import validate_structured_settings

        validate_structured_settings(self, {spec.key: value})
        snapshot = getattr(self.manager, "settings", None)
        raw_value = (
            get_nested(snapshot, spec.key, spec.default_value())
            if isinstance(snapshot, dict)
            else value
        )
        from .agent_settings_coherence import coherence_metadata, mutation_metadata

        return {
            **coherence_metadata(spec.key, self.registry),
            **mutation_metadata(spec.key, self.registry),
            **({"editable": False, "editability_reason": "permission_preference_requires_user_ui"}
               if is_user_permission_setting(spec.key) else {}),
            "key": spec.key,
            "value": copy.deepcopy(value),
            "revision": value_revision(raw_value),
            "owner": spec.owner,
            "scope": str(spec.scope),
            "value_type": _type_name(spec.value_type),
            "choices": copy.deepcopy(list(spec.choices or ())),
            "has_default": spec.has_default,
            "description": spec.description,
            "apply_boundary": apply_boundary(spec.key),
        }

    def catalog(self, *, offset=0, limit=25, query="", owner=""):
        if (
            isinstance(offset, bool)
            or not isinstance(offset, int)
            or offset < 0
            or isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 100
        ):
            raise AgentSettingError("pagination_invalid")
        if (
            not isinstance(query, str)
            or len(query) > 200
            or not isinstance(owner, str)
            or len(owner) > 96
        ):
            raise AgentSettingError("catalog_filter_invalid")
        query = query.casefold()
        specs = sorted(
            (
                s
                for s in self.registry.specs()
                if str(s.scope) == "user"
                and not is_sensitive(s, self.registry)
                and (not owner or s.owner == owner)
                and (not query or query in (s.key + " " + s.description).casefold())
            ),
            key=lambda s: s.key,
        )
        selected = specs[offset : offset + limit]
        entries, byte_count = [], 0
        for spec in selected:
            try:
                entry = self.read(spec.key)
                entry_size = len(exact_json(entry))
                if byte_count + entry_size > MAX_VALUE_BYTES:
                    entry.pop("value", None)
                    entry["value_omitted"] = True
                    entry_size = len(exact_json(entry))
                byte_count += entry_size
                entries.append(entry)
            except AgentSettingError as exc:
                entries.append(
                    {
                        "key": spec.key,
                        "owner": spec.owner,
                        "available": False,
                        "error_code": exc.code,
                    }
                )
            except Exception:
                entries.append(
                    {
                        "key": spec.key,
                        "owner": spec.owner,
                        "available": False,
                        "error_code": "agent.settings.value_read_failed",
                    }
                )
        return {
            "settings": entries,
            "total": len(specs),
            "offset": offset,
            "next_offset": (
                offset + len(selected) if offset + len(selected) < len(specs) else None
            ),
        }

    def prepare(self, patch, expected_revisions):
        if not isinstance(patch, dict) or not 1 <= len(patch) <= self.max_patch_keys:
            raise AgentSettingError("patch_invalid")
        if not isinstance(expected_revisions, dict) or set(expected_revisions) != set(
            patch
        ):
            raise AgentSettingError("revision_required")
        if any(not isinstance(key, str) for key in patch):
            raise AgentSettingError("patch_invalid")
        if any(
            other.startswith(key + ".")
            for key in patch
            for other in patch
            if other != key
        ):
            raise AgentSettingError("patch_overlapping_keys")
        exact_json(patch, limit=self.max_patch_bytes)
        from .agent_settings_coherence import validate_owner_controlled_settings

        validate_owner_controlled_settings(self, patch)
        before, after = {}, {}
        for key, value in patch.items():
            spec = self._spec(key)
            if is_user_permission_setting(spec.key):
                raise AgentSettingError("permission_preference_requires_user_ui")
            expected = expected_revisions[key]
            if not isinstance(expected, str) or not re.fullmatch(
                "[a-f0-9]{64}", expected
            ):
                raise AgentSettingError("revision_required")
            current = self.read(key)
            if current["revision"] != expected:
                raise AgentSettingError("revision_stale")
            try:
                validated = spec.validate(value)
            except Exception as exc:
                raise AgentSettingError("value_invalid") from exc
            exact_json(validated)
            if _contains_credentials(validated, key, self.registry):
                raise AgentSettingError("secret_mutation_blocked")
            if isinstance(validated, dict):
                for child in self.registry.specs():
                    if child.key.startswith(key + "."):
                        relative = child.key[len(key) + 1 :]
                        missing = object()
                        child_value = get_nested(validated, relative, missing)
                        if child_value is not missing:
                            if is_user_permission_setting(child.key):
                                raise AgentSettingError(
                                    "permission_preference_requires_user_ui"
                                )
                            try:
                                normalized_child = child.validate(child_value)
                                set_nested(validated, relative, normalized_child)
                            except Exception as exc:
                                raise AgentSettingError("value_invalid") from exc
            before[key], after[key] = current["value"], copy.deepcopy(validated)
        self._validate_autotune_coherence(after)
        from .agent_settings_structured import validate_structured_settings

        validate_structured_settings(self, after)
        return before, after

    def _validate_autotune_coherence(self, after):
        from .agent_settings_coherence import validate_autotune_coherence

        validate_autotune_coherence(self, after)

    def apply(self, patch, expected_revisions):
        # The facade serializes its own UI writes with this same owner lock.
        with getattr(self.manager, "_save_lock", nullcontext()), ExitStack() as guards:
            store = getattr(getattr(self.manager, "_settings_service", None), "store", None)
            checked_write = getattr(store, "checked_write", None)
            if callable(checked_write):
                try:
                    guards.enter_context(checked_write(self.manager.get_all_settings()))
                except ValueError as exc:
                    raise AgentSettingError("revision_stale") from exc
            before, after = self.prepare(patch, expected_revisions)
            if len(after) == 1:
                key, value = next(iter(after.items()))
                saved = self.manager.set_setting(key, value)
            else:
                candidate = self.manager.get_all_settings()
                for key, value in after.items():
                    set_nested(candidate, key, value)
                saved = self.manager.save_settings(candidate)
            return {
                "before": before,
                "after": after,
                "persisted": saved is True,
                "revisions": {key: self.read(key)["revision"] for key in after},
                "apply_boundaries": {key: apply_boundary(key) for key in after},
            }


def apply_boundary(key):
    if key.startswith("voice_recognition."):
        return "next_voice_session"
    if key.startswith(("llm.", "cv.autotune.llm.")):
        return "next_request"
    if key.startswith(("codex_agent.", "codex_cli.", "ai_agent.llm.")):
        return "next_request"
    if key.startswith("logging.crash"):
        return "restart_required"
    return "owner_notification"


def _type_name(value_type):
    return (
        " | ".join(t.__name__ for t in value_type)
        if isinstance(value_type, tuple)
        else value_type.__name__
    )


def _contains_credentials(value, prefix="", registry=None):
    if isinstance(value, dict):
        for key, item in value.items():
            child = prefix + "." + key if prefix else key
            spec = registry.get(child) if registry else None
            if _credential_name(key) and not (
                spec and _is_ordinary_credential_path(spec)
            ):
                return True
            if _contains_credentials(item, child, registry):
                return True
    return isinstance(value, (list, tuple)) and any(
        _contains_credentials(item, prefix, registry) for item in value
    )
