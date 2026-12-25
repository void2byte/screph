"""Regression coverage for typed reads and atomic settings batches."""

from unittest.mock import Mock

import pytest

from settings_core import (
    FallbackPolicy,
    InMemorySettingsStore,
    SettingSpec,
    SettingsIssueReporter,
    SettingsRegistry,
    SettingsService,
    SettingsValidationError,
)


def test_expected_type_evaluates_default_factory_only_when_needed():
    factory = Mock(return_value=7)
    registry = SettingsRegistry()
    registry.register(SettingSpec("module.count", int, default_factory=factory))
    store = InMemorySettingsStore({"module": {"count": "42"}})
    service = SettingsService(registry, store, issue_reporter=SettingsIssueReporter())

    assert service.get("module.count", expected_type=int) == 42
    factory.assert_not_called()

    store.save({"module": {"count": "invalid"}})
    service.load()
    assert service.get("module.count", 3, expected_type=int) == 3
    factory.assert_not_called()
    assert service.get("module.count", expected_type=int) == 7
    factory.assert_called_once_with()

    factory.reset_mock()
    store.save({})
    service.load()
    assert service.get("module.count", 3, expected_type=int) == 3
    factory.assert_not_called()
    assert service.get("module.count", expected_type=int) == 7
    factory.assert_called_once_with()


@pytest.mark.parametrize("expected_type", [None, int])
def test_fail_closed_read_never_evaluates_a_fallback(expected_type):
    factory = Mock(side_effect=RuntimeError("default is unavailable"))
    registry = SettingsRegistry()
    registry.register(SettingSpec(
        "module.count", int, default_factory=factory,
        fallback_policy=FallbackPolicy.FAIL_CLOSED,
    ))
    service = SettingsService(
        registry, InMemorySettingsStore({"module": {"count": "invalid"}}),
    )

    with pytest.raises(SettingsValidationError, match="module.count"):
        service.get("module.count", expected_type=expected_type)
    factory.assert_not_called()


@pytest.mark.parametrize("unknown_key", ["typo", "module.typo"])
def test_strict_update_rejects_unknown_empty_dictionary_before_any_write(unknown_key):
    registry = SettingsRegistry()
    registry.register(SettingSpec("module.count", int, default=1))
    initial = {"module": {"count": 1}}
    store = InMemorySettingsStore(initial)
    store.save = Mock(wraps=store.save)
    service = SettingsService(registry, store)

    with pytest.raises(KeyError, match=unknown_key):
        service.update({"module": {"count": 2}, unknown_key: {}})
    assert service.get_all() == store.load() == initial
    store.save.assert_not_called()


def test_update_accepts_empty_registered_namespace_and_dictionary_value():
    registry = SettingsRegistry()
    registry.register(SettingSpec("module.count", int, default=1))
    registry.register(SettingSpec("options", dict, default_factory=dict))
    store = InMemorySettingsStore({"module": {"count": 1}, "options": {"enabled": True}})
    service = SettingsService(registry, store)

    service.update({"module": {}, "options": {}})

    assert service.get_all() == store.load() == {"module": {"count": 1}, "options": {}}


def test_non_strict_update_preserves_unknown_empty_dictionary():
    store = InMemorySettingsStore()
    service = SettingsService(SettingsRegistry(), store, strict_unknown_keys=False)

    service.update({"module": {"options": {}}})

    assert service.get_all() == store.load() == {"module": {"options": {}}}
