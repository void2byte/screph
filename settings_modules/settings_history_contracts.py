"""Explicit settings attribution and safe exact value projection, without Qt."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
import json
from uuid import uuid4

from settings_core.stores import MISSING, get_nested
from .agent_settings import _contains_credentials, _credential_name, is_sensitive

MAX_HISTORY_BYTES = 32 * 1024 * 1024
MAX_RECORD_BYTES = 1024 * 1024
MAX_VALUE_BYTES = 131072
ACTORS = frozenset({"user", "agent", "system", "unknown"})
STORE_IDS = frozenset({"central", "input", "timeline"})
# These legacy GUI fields are still registered as USER preferences, but record
# navigation/update observations and must not be replayed by a checkpoint.
OBSERVATION_KEYS = frozenset({
    "ui.last_settings_page", "updates.last_auto_check_at", "updates.last_prompted_version",
})


class SettingsHistoryError(ValueError):
    pass


def exact_json(value, *, limit=MAX_RECORD_BYTES):
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                             allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError) as exc:
        raise SettingsHistoryError("settings.history.value_not_json") from exc
    if len(encoded.encode("utf-8")) > limit:
        raise SettingsHistoryError("settings.history.value_too_large")
    return encoded


def _text(value, *, limit=256):
    if not isinstance(value, str) or len(value) > limit:
        raise SettingsHistoryError("settings.history.invalid_metadata")
    return value


def safe_key(key):
    if not isinstance(key, str) or not key or len(key) > 256:
        return False
    return _safe_key_text(key)


@lru_cache(maxsize=16384)
def _safe_key_text(key):
    # Pure per-text verdict: one settings write repeats it for every nested
    # key of the persisted and the new tree.
    if key in OBSERVATION_KEYS:
        return False
    segments = key.lower().replace("-", "_").split(".")
    return not any(_credential_name(part) or part in {
        "permission_mode", "permissions", "trusted_code", "generated", "secure",
    } for part in segments)


def safe_flat_values(values):
    """Validate explicitly supplied snapshots; never silently omit unsafe input."""
    if not isinstance(values, dict):
        raise SettingsHistoryError("settings.history.invalid_snapshot")
    result = {}
    for key, value in values.items():
        if not safe_key(key) or unsafe_nested_value(value) or _contains_credentials(value, key):
            raise SettingsHistoryError("settings.history.unsafe_value")
        result[key] = json.loads(exact_json(value, limit=MAX_VALUE_BYTES))
    exact_json(result)
    return result


def unsafe_nested_value(value):
    if isinstance(value, dict):
        return any(not safe_key(key) or unsafe_nested_value(item) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(unsafe_nested_value(item) for item in value)
    return False


def _history_specs(registry):
    """Registered ordinary USER settings, deepest keys first."""
    specs = sorted(registry.specs(), key=lambda spec: (-spec.key.count("."), spec.key))
    return [spec for spec in specs
            if str(spec.scope) == "user" and not is_sensitive(spec, registry) and safe_key(spec.key)]


def safe_settings_values(snapshot, registry):
    """Project only registered ordinary USER values, without overlapping paths."""
    return _project_specs(snapshot, _history_specs(registry), registry)


def _same_persisted_value(left, right):
    """Equality under which both values have the same exact JSON projection."""
    if left is right:
        return True
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _same_persisted_value(value, right[key]) for key, value in left.items())
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(
            _same_persisted_value(a, b) for a, b in zip(left, right))
    if isinstance(left, float):
        return repr(left) == repr(right)  # 0.0 and -0.0 are different JSON texts
    return left == right


def changed_settings_values(before, after, registry):
    """``safe_settings_values`` of two revisions, limited to settings that can differ.

    One write changes a few keys, while a full projection inspects every
    registered value of both revisions. The verdict for a setting depends only
    on its own value and on the settings nested below its key, so a setting
    whose stored value is the same in both revisions is projected identically
    and cannot produce a change. Settings whose values differ are projected
    together with every setting registered below them, which keeps the rule
    that a nested setting replaces its parent. For every key returned here the
    result equals the full projection; every other key is equal in both.
    """
    specs = _history_specs(registry)
    differing = {
        spec.key for spec in specs
        if not _same_persisted_value(get_nested(before, spec.key, MISSING),
                                     get_nested(after, spec.key, MISSING))
    }
    if not differing:
        return {}, {}
    below = tuple(key + "." for key in differing)
    scope = [spec for spec in specs if spec.key in differing or spec.key.startswith(below)]
    return _project_specs(before, scope, registry), _project_specs(after, scope, registry)


def _project_specs(snapshot, specs, registry):
    selected = {}
    selected_parents = set()
    for spec in specs:
        if spec.key in selected_parents:
            continue
        value = get_nested(snapshot, spec.key, MISSING)
        if value is MISSING or unsafe_nested_value(value) or _contains_credentials(value, spec.key, registry):
            continue
        # Unsupported or overlarge persisted values are not eligible for exact
        # history/snapshots; this projection is the public exclusion boundary.
        try:
            selected[spec.key] = json.loads(exact_json(value, limit=MAX_VALUE_BYTES))
        except SettingsHistoryError:
            continue
        parent = spec.key
        while "." in parent:
            parent = parent.rsplit(".", 1)[0]
            selected_parents.add(parent)
    return selected


@dataclass
class SettingsChangeAttribution:
    actor: str = "unknown"
    label: str = ""
    session_id: str = ""
    task_id: str = ""
    turn_id: str = ""
    action_id: str = ""
    model: str = ""
    backend: str = ""
    operation_id: str = field(default_factory=lambda: uuid4().hex)
    history: object = None
    row_ids: list[int] = field(default_factory=list)

    def metadata(self):
        return {key: getattr(self, key) for key in (
            "session_id", "task_id", "turn_id", "action_id", "model", "backend",
        ) if getattr(self, key)}


_CURRENT = ContextVar("settings_change_attribution", default=None)


def current_settings_change():
    return _CURRENT.get()


@contextmanager
def restored_settings_change(attribution):
    """Re-enter an attribution captured earlier (same object, same operation)."""
    token = _CURRENT.set(attribution)
    try:
        yield attribution
    finally:
        _CURRENT.reset(token)


@contextmanager
def settings_change(actor="unknown", label="", session_id="", task_id="", turn_id="",
                    action_id="", model="", backend="", operation_id=None, history=None):
    if actor not in ACTORS:
        raise SettingsHistoryError("settings.history.invalid_actor")
    attribution = SettingsChangeAttribution(
        actor=actor, label=_text(label), session_id=_text(session_id),
        task_id=_text(task_id),
        turn_id=_text(turn_id), action_id=_text(action_id), model=_text(model),
        backend=_text(backend), operation_id=_text(operation_id or uuid4().hex),
        history=history,
    )
    token = _CURRENT.set(attribution)
    try:
        yield attribution
    finally:
        _CURRENT.reset(token)


@contextmanager
def user_settings_change(label="", *, history=None):
    """An ordinary manual scope preserves an explicit enclosing origin."""
    current = current_settings_change()
    if current is not None:
        yield current
    else:
        with settings_change(actor="user", label=label, history=history) as attribution:
            yield attribution
