"""Pure validation and revision merging for central settings publications."""

from __future__ import annotations

import copy

from settings_core import FallbackPolicy, SettingsScope, SettingsValidationError
from settings_core.stores import MISSING, get_nested, set_nested
from utils.json_tree import clone_json_tree


class SettingsPatchConflictError(ValueError):
    """The draft overlaps a newer edit; values are deliberately not disclosed."""

    def __init__(self, keys):
        self.keys = tuple(sorted(set(keys)))
        super().__init__("Settings changed elsewhere: " + ", ".join(self.keys))


# Each write clones the complete settings tree several times; values outside
# the JSON domain keep the ordinary deep copy.
clone_settings_value = clone_json_tree


def settings_values_equal(left, right):
    """JSON-domain equality must not equate booleans with numeric values."""
    if left is right:
        return True
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            settings_values_equal(value, right[key]) for key, value in left.items()
        )
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(
            settings_values_equal(a, b) for a, b in zip(left, right)
        )
    return left == right


def merge_settings_revisions(registry, baseline, current, persisted):
    """Preserve unrelated disk and session edits at registered-setting granularity."""
    conflicts = []

    def clone(value):
        return MISSING if value is MISSING else clone_settings_value(value)

    def merge(before, local, remote, key):
        if settings_values_equal(local, before):
            return clone(remote)
        if settings_values_equal(remote, before) or settings_values_equal(local, remote):
            return clone(local)
        if (
            registry.get(key) is None
            and isinstance(local, dict)
            and isinstance(remote, dict)
            and (before is MISSING or isinstance(before, dict))
        ):
            before = {} if before is MISSING else before
            result = {}
            for part in sorted(set(before) | set(local) | set(remote)):
                path = f"{key}.{part}" if key else part
                value = merge(before.get(part, MISSING), local.get(part, MISSING),
                              remote.get(part, MISSING), path)
                if value is not MISSING:
                    result[part] = value
            return result
        conflicts.append(key)
        return clone(local)

    candidate = merge(baseline, current, persisted, "")
    if conflicts:
        raise SettingsPatchConflictError(conflicts)
    return candidate


def validate_settings_changes(registry, baseline, candidate):
    """Validate edited registered values without reinterpreting untouched data."""
    result = clone_settings_value(candidate)
    for spec in registry.specs():
        value = get_nested(result, spec.key, MISSING)
        if value is not MISSING and not settings_values_equal(
            value, get_nested(baseline, spec.key, MISSING),
        ):
            set_nested(result, spec.key, clone_settings_value(spec.validate(value)))
    return result


def prepare_settings_write(registry, baseline, current, persisted, *, explicit_keys=()):
    """Merge pending local edits; an explicit setter alone wins its own keys.

    ``persisted`` is only read: the caller records the change against it.
    """
    local = validate_settings_changes(registry, baseline, current)
    if explicit_keys:
        baseline = clone_settings_value(baseline)
        persisted = clone_settings_value(persisted)
        for key in explicit_keys:
            value = get_nested(local, key)
            set_nested(baseline, key, clone_settings_value(value))
            set_nested(persisted, key, clone_settings_value(value))
    return merge_settings_revisions(registry, baseline, local, persisted)


def prepare_settings_patch(registry, candidate, patch, expected_values):
    """Validate the entire flat patch before modifying the private candidate."""
    if set(patch) != set(expected_values):
        raise ValueError("Every patched setting requires exactly one expected value")
    validated = {}
    conflicts = []
    for key, value in patch.items():
        spec = registry.get(key)
        if spec is None:
            raise KeyError(f"Unknown setting key: {key}")
        if spec.scope != SettingsScope.USER.value or spec.redact:
            raise SettingsValidationError(f"{key} is not a public user preference")
        validated[key] = copy.deepcopy(spec.validate(value))
        actual = get_nested(candidate, key, MISSING)
        if actual is MISSING:
            actual = spec.default_value()
        try:
            actual = spec.validate(actual)
        except SettingsValidationError:
            if spec.fallback_policy == FallbackPolicy.FAIL_CLOSED.value:
                raise
            # Compare the value that the typed reader showed in the draft.
            # A valid explicit edit can repair an invalid persisted preference.
            actual = spec.validate(spec.default_value())
        expected = spec.validate(expected_values[key])
        if (not settings_values_equal(actual, expected)
                and not settings_values_equal(actual, validated[key])):
            conflicts.append(key)
    if conflicts:
        raise SettingsPatchConflictError(conflicts)
    for key, value in validated.items():
        set_nested(candidate, key, value)
    return candidate
