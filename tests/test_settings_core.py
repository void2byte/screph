import json
import threading
import time
from pathlib import Path

import pytest

from settings_core import (
    InMemorySettingsStore,
    JsonSettingsStore,
    SettingSpec,
    SettingsAccessBoundary,
    get_settings_issue_reporter,
    SettingsIssueReporter,
    SettingsMigration,
    SettingsMigrationRunner,
    SettingsProvider,
    SettingsRegistry,
    SettingsService,
    SettingsValidationError,
)
from settings_core import stores as settings_stores
from settings_modules.settings_manager import SettingsManager


class _BrokenSettingsBackend:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("read failed")


class _DecliningSettingsBackend:
    def set_setting(self, *_args, **_kwargs):
        return False


def test_registry_rejects_duplicate_keys():
    registry = SettingsRegistry()
    registry.register(
        SettingSpec("logging.level", str, default="INFO", owner="a")
    )

    with pytest.raises(ValueError):
        registry.register(
            SettingSpec("logging.level", str, default="DEBUG", owner="b")
        )


def test_service_reads_defaults_and_persists_json(tmp_path):
    registry = SettingsRegistry()
    registry.register_provider(
        SettingsProvider(
            owner="logging",
            specs=(
                SettingSpec(
                    "logging.level",
                    str,
                    default="INFO",
                    choices=("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
                    owner="logging",
                ),
                SettingSpec(
                    "logging.to_file",
                    bool,
                    default=False,
                    owner="logging",
                ),
            ),
        )
    )
    settings_path = tmp_path / "settings.json"
    service = SettingsService(registry, JsonSettingsStore(settings_path))

    assert service.get("logging.level") == "INFO"

    service.set("logging.level", "DEBUG")
    service.set("logging.to_file", "yes")

    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    assert saved["logging"]["level"] == "DEBUG"
    assert saved["logging"]["to_file"] is True


def test_json_store_recovers_from_transient_windows_replace_denial(monkeypatch, tmp_path):
    path = tmp_path / "settings.json"
    store = JsonSettingsStore(path)
    store.save({"ui": {"theme": "before"}})
    replace = settings_stores.os.replace
    attempts = 0

    def briefly_denied(source, target):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            error = PermissionError(13, "temporary sharing denial")
            error.winerror = 5
            raise error
        replace(source, target)

    monkeypatch.setattr(settings_stores.os, "replace", briefly_denied)
    monkeypatch.setattr(settings_stores.time, "sleep", lambda _seconds: None)
    store.save({"ui": {"theme": "after"}})

    assert attempts == 3
    assert json.loads(path.read_text(encoding="utf-8")) == {"ui": {"theme": "after"}}
    assert not list(tmp_path.glob("settings_*.json"))


def test_json_store_does_not_retry_over_external_change(monkeypatch, tmp_path):
    path = tmp_path / "settings.json"
    store = JsonSettingsStore(path)
    store.save({"ui": {"theme": "before"}})
    attempts = 0

    def denied_after_foreign_write(_source, _target):
        nonlocal attempts
        attempts += 1
        path.write_text('{"foreign": true}', encoding="utf-8")
        error = PermissionError(13, "temporary sharing denial")
        error.winerror = 32
        raise error

    monkeypatch.setattr(settings_stores.os, "replace", denied_after_foreign_write)
    monkeypatch.setattr(settings_stores.time, "sleep", lambda _seconds: None)
    with pytest.raises(settings_stores.SettingsStoreError, match="changed during replace retry"):
        store.save({"ui": {"theme": "after"}})

    assert attempts == 1
    assert json.loads(path.read_text(encoding="utf-8")) == {"foreign": True}
    assert not list(tmp_path.glob("settings_*.json"))


def test_json_store_preserves_replacement_of_its_temp_file(monkeypatch, tmp_path):
    path = tmp_path / "settings.json"
    store = JsonSettingsStore(path)
    store.save({"ui": {"theme": "before"}})
    replacement = None

    def denied_after_temp_replacement(source, _target):
        nonlocal replacement
        replacement = Path(source)
        replacement.unlink()
        replacement.write_text('{"foreign": true}', encoding="utf-8")
        error = PermissionError(13, "temporary sharing denial")
        error.winerror = 5
        raise error

    monkeypatch.setattr(settings_stores.os, "replace", denied_after_temp_replacement)
    monkeypatch.setattr(settings_stores.time, "sleep", lambda _seconds: None)
    with pytest.raises(settings_stores.SettingsStoreError, match="changed during replace retry"):
        store.save({"ui": {"theme": "after"}})

    assert json.loads(path.read_text(encoding="utf-8")) == {"ui": {"theme": "before"}}
    assert replacement is not None
    assert json.loads(replacement.read_text(encoding="utf-8")) == {"foreign": True}


def test_json_store_permanent_sharing_denial_leaves_existing_file(monkeypatch, tmp_path):
    path = tmp_path / "settings.json"
    store = JsonSettingsStore(path)
    store.save({"ui": {"theme": "before"}})
    attempts = 0

    def denied(_source, _target):
        nonlocal attempts
        attempts += 1
        error = PermissionError(13, "persistent sharing denial")
        error.winerror = 5
        raise error

    monkeypatch.setattr(settings_stores.os, "replace", denied)
    monkeypatch.setattr(settings_stores.time, "sleep", lambda _seconds: None)
    with pytest.raises(PermissionError, match="persistent sharing denial"):
        store.save({"ui": {"theme": "after"}})

    assert attempts == 11
    assert json.loads(path.read_text(encoding="utf-8")) == {"ui": {"theme": "before"}}
    assert not list(tmp_path.glob("settings_*.json"))


def test_service_reports_invalid_values_before_default_fallback():
    reporter = SettingsIssueReporter()
    registry = SettingsRegistry()
    registry.register(
        SettingSpec(
            "logging.level",
            str,
            default="INFO",
            choices=("DEBUG", "INFO"),
            owner="logging",
        )
    )
    service = SettingsService(
        registry,
        InMemorySettingsStore({"logging": {"level": "TRACE"}}),
        issue_reporter=reporter,
    )

    assert service.get("logging.level") == "INFO"
    issues = reporter.issues()
    assert len(issues) == 1
    assert issues[0].key == "logging.level"
    assert issues[0].fallback_value == "INFO"


def test_service_reports_corrupt_json_load_before_defaults(tmp_path):
    reporter = SettingsIssueReporter()
    settings_path = tmp_path / "settings.json"
    settings_path.write_text("{ broken json", encoding="utf-8")
    registry = SettingsRegistry()
    registry.register(
        SettingSpec("ui.theme", str, default="system", owner="gui")
    )

    service = SettingsService(
        registry,
        JsonSettingsStore(settings_path),
        issue_reporter=reporter,
    )

    assert service.get("ui.theme") == "system"
    issues = reporter.issues()
    assert len(issues) == 1
    assert issues[0].key == "settings.load"
    assert str(settings_path) in issues[0].details


def test_migration_runner_applies_ordered_migration_and_reports_issue():
    reporter = SettingsIssueReporter()

    def migrate(data):
        data["new"] = data.pop("old")
        return True

    runner = SettingsMigrationRunner(
        [
            SettingsMigration(
                owner="demo",
                from_version=1,
                to_version=2,
                description="old -> new",
                apply=migrate,
            )
        ],
        issue_reporter=reporter,
    )
    data = {"old": 42}

    assert runner.run(data, current_version=1) == 2
    assert data == {"new": 42}
    assert reporter.issues()[0].owner == "demo"


def test_settings_access_boundary_reports_read_and_save_failures():
    reporter = get_settings_issue_reporter()
    reporter.clear()
    boundary = SettingsAccessBoundary(
        store="UnitStore",
        owner="unit.settings",
        in_memory_path="<in-memory:unit>",
        user_action="Fix unit settings.",
    )

    try:
        assert boundary.load_value(
            _BrokenSettingsBackend(),
            key="unit.flag",
            default=True,
            context="unit-read",
        ) is True
        assert not boundary.save_value(
            _DecliningSettingsBackend(),
            key="unit.flag",
            value=False,
            context="unit-save",
        )

        issues = reporter.issues()
        assert [issue.reason for issue in issues] == [
            "default_fallback",
            "save_failed",
        ]
        assert {issue.owner for issue in issues} == {"unit.settings"}
        assert {issue.store for issue in issues} == {"UnitStore"}
    finally:
        reporter.clear()


def test_settings_manager_keeps_provider_value_in_session_when_disk_save_fails(
    monkeypatch, tmp_path
):
    manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))

    def fail_save(_settings):
        raise PermissionError("blocked replace")

    monkeypatch.setattr(manager._settings_service.store, "save", fail_save)

    # An unchanged value has nothing to publish; edit the registered default.
    assert manager.set_setting("ide.send_to_ide_enabled", True) is False
    assert manager.get_setting(
        "ide.send_to_ide_enabled",
        False,
        expected_type=bool,
    ) is True


def test_integer_setting_rejects_boolean_value():
    spec = SettingSpec("updates.startup_delay_ms", int, default=4000)

    with pytest.raises(SettingsValidationError, match="got bool"):
        spec.validate(True)


def test_settings_manager_serializes_concurrent_persists(monkeypatch, tmp_path):
    manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    first_entered = threading.Event()
    release_first = threading.Event()
    persisted: list[int] = []
    original_persist = manager._persist

    def controlled_persist(payload):
        value = int(payload["test"]["generation"])
        if value == 1:
            first_entered.set()
            assert release_first.wait(timeout=5)
        original_persist(payload)
        persisted.append(value)

    monkeypatch.setattr(manager, "_persist", controlled_persist)
    results: list[bool] = []
    first = threading.Thread(
        target=lambda: results.append(
            manager.save_settings({"test": {"generation": 1}})
        )
    )
    second = threading.Thread(
        target=lambda: results.append(
            manager.save_settings({"test": {"generation": 2}})
        )
    )

    first.start()
    assert first_entered.wait(timeout=5)
    second.start()
    time.sleep(0.05)
    assert persisted == []
    release_first.set()
    first.join(timeout=5)
    second.join(timeout=5)

    assert results == [True, True]
    assert persisted == [1, 2]
    assert manager._persisted_generation == manager._save_generation == 2


def test_settings_manager_reports_synchronous_persist_failure(
    monkeypatch, tmp_path
):
    reporter = get_settings_issue_reporter()
    reporter.clear()
    manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))

    def fail_persist(_payload):
        raise PermissionError("read-only settings directory")

    monkeypatch.setattr(manager, "_persist", fail_persist)
    try:
        assert manager.save_settings({"test": {"value": 1}}) is False
        issue = reporter.issues()[-1]
        assert issue.key == "settings.save"
        assert issue.reason == "persistence_failure"
        assert "read-only settings directory" in issue.details
    finally:
        reporter.clear()


@pytest.mark.parametrize("failure", ["duplicate", "owner"])
def test_provider_registration_is_all_or_nothing_and_can_be_retried(failure):
    registry = SettingsRegistry()
    existing = SettingSpec("existing", owner="base")
    registry.register_provider(SettingsProvider("base", (existing,)))
    new = SettingSpec("new.value", owner="new")
    bad = SettingSpec("existing", owner="new") if failure == "duplicate" else SettingSpec("new.other", owner="foreign")
    with pytest.raises(ValueError):
        registry.register_provider(SettingsProvider("new", (new, bad)))
    assert registry.specs() == (existing,)
    assert registry.descendants("new") == ()
    assert [provider.owner for provider in registry.providers()] == ["base"]
    registry.register_provider(SettingsProvider("new", (new,)))
    assert registry.get("new.value") is new
    assert registry.descendants("new") == (new,)


def test_register_many_does_not_publish_a_partially_consumed_generator():
    registry = SettingsRegistry()
    def broken_specs():
        yield SettingSpec("first")
        raise RuntimeError("provider generation failed")
    with pytest.raises(RuntimeError, match="generation failed"):
        registry.register_many(broken_specs())
    assert registry.specs() == ()
    with pytest.raises(ValueError):
        registry.register_many((SettingSpec("same"), SettingSpec("same")))
    assert registry.specs() == ()


def test_registered_provider_is_a_snapshot_of_its_input_collections():
    specs = [SettingSpec("first", owner="owner")]
    registry = SettingsRegistry()
    registry.register_provider(SettingsProvider("owner", specs))
    specs.append(SettingSpec("unregistered", owner="owner"))
    assert registry.providers()[0].specs == registry.specs()
    assert registry.get("unregistered") is None


def test_competing_providers_cannot_publish_the_losing_providers_partial_keys():
    from concurrent.futures import ThreadPoolExecutor
    registry = SettingsRegistry()
    start = threading.Barrier(2)
    def register(owner):
        start.wait(timeout=3)
        try:
            registry.register_provider(SettingsProvider(owner, (
                SettingSpec(owner + ".unique", owner=owner),
                SettingSpec("shared", owner=owner),
            )))
        except ValueError:
            return None
        return owner
    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(register, ("one", "two")))
    winners = [owner for owner in outcomes if owner is not None]
    assert len(winners) == 1
    assert {spec.key for spec in registry.specs()} == {"shared", winners[0] + ".unique"}
    assert [provider.owner for provider in registry.providers()] == winners


def test_settings_diagnostics_follow_path_backend_recovery_and_clear(tmp_path):
    reporter = get_settings_issue_reporter()
    reporter.clear()
    class Backend:
        failed = True
        def __init__(self, path):
            self.settings_path = str(path)
        def get_setting(self, *args):
            if self.failed:
                raise RuntimeError("blocked")
            return False
    boundary = SettingsAccessBoundary(store="Unit", owner="unit")
    first = Backend(tmp_path / "first.json")
    second = Backend(tmp_path / "second.json")
    def load(backend):
        return boundary.load_value(backend, key="flag", default=True, context="read")
    try:
        load(first)
        load(first)
        assert len(reporter.issues()) == 1
        first.settings_path = second.settings_path
        load(first)
        load(second)
        assert len(reporter.issues()) == 3
        assert [issue.path for issue in reporter.issues()] == [str(tmp_path / "first.json"), second.settings_path, second.settings_path]
        reporter.clear()
        load(second)
        assert len(reporter.issues()) == 1
        second.failed = False
        assert load(second) is False
        second.failed = True
        load(second)
        assert len(reporter.issues()) == 2
    finally:
        reporter.clear()


def test_settings_diagnostics_do_not_keep_replaced_backends_alive():
    import weakref
    reporter = get_settings_issue_reporter()
    reporter.clear()
    boundary = SettingsAccessBoundary(store="Unit", owner="unit")
    backend = _BrokenSettingsBackend()
    reference = weakref.ref(backend)
    try:
        boundary.load_value(backend, key="flag", default=True, context="read")
        del backend
        assert reference() is None
    finally:
        reporter.clear()


def test_missing_backend_is_reported_again_after_backend_was_restored():
    reporter = get_settings_issue_reporter()
    reporter.clear()
    boundary = SettingsAccessBoundary(store="Unit", owner="unit")
    class Backend:
        def get_setting(self, *args):
            return True
    try:
        for backend in (None, None, Backend(), None):
            boundary.load_value(backend, key="flag", default=False, context="read")
        assert [issue.reason for issue in reporter.issues()] == [
            "settings_backend_missing", "settings_backend_missing",
        ]
    finally:
        reporter.clear()


def test_service_batch_preserves_dictionary_settings_and_validates_before_saving():
    registry = SettingsRegistry()
    registry.register_many((
        SettingSpec("module.options", dict, default_factory=dict),
        SettingSpec("module.count", int, default=1),
    ))
    class Store(InMemorySettingsStore):
        saves = 0
        def save(self, data):
            self.saves += 1
            super().save(data)
    store = Store({"module": {"count": 1}})
    service = SettingsService(registry, store)
    with pytest.raises(SettingsValidationError):
        service.update({"module": {"options": {"color": "red"}, "count": "invalid"}})
    assert service.get_all() == store.load() == {"module": {"count": 1}}
    assert store.saves == 0
    options = {"color": ["red"]}
    service.update({"module": {"options": options, "count": "2"}})
    options["color"].append("blue")
    service.get("module.options")["color"].append("green")
    assert service.get_all() == store.load() == {
        "module": {"options": {"color": ["red"]}, "count": 2},
    }
    assert store.saves == 1
    service.update({"module.options": {}})
    assert service.get("module.options") == {}


def test_redacted_setting_validation_does_not_disclose_value_or_default(caplog):
    registry = SettingsRegistry()
    registry.register(SettingSpec(
        "private.value", str, default="private-default", choices=("allowed",), redact=True,
    ))
    reporter = SettingsIssueReporter()
    service = SettingsService(
        registry, InMemorySettingsStore({"private": {"value": "private-input"}}),
        issue_reporter=reporter,
    )
    assert service.get("private.value") == "private-default"
    diagnostics = caplog.text + repr([issue.as_dict() for issue in reporter.issues()])
    assert "private-input" not in diagnostics
    assert "private-default" not in diagnostics


def test_settings_manager_keeps_loaded_preferences_if_publication_fails(monkeypatch, tmp_path):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text('{"ide": {"send_to_ide_enabled": false}}', encoding="utf-8")
    def fail_persist(self, payload):
        raise PermissionError("read-only directory")
    monkeypatch.setattr(SettingsManager, "_persist", fail_persist)
    manager = SettingsManager(str(settings_path))
    assert manager.get_setting("ide.send_to_ide_enabled") is False
    assert json.loads(settings_path.read_text(encoding="utf-8")) == {
        "ide": {"send_to_ide_enabled": False},
    }


def test_settings_manager_can_persist_to_a_relative_filename(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    manager = SettingsManager("settings.json")
    assert manager.set_setting("test.value", 42)
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))["test"]["value"] == 42


def test_settings_manager_serializes_provider_writes_with_snapshot_writes(monkeypatch, tmp_path):
    manager = SettingsManager(str(tmp_path / "settings.json"))
    assert manager.set_setting("ide.send_to_ide_enabled", True)
    entered = threading.Event()
    release = threading.Event()
    persisted = []
    real_save = manager._settings_service.store.save
    def save(payload):
        if not persisted:
            entered.set()
            assert release.wait(timeout=5)
        real_save(payload)
        persisted.append(payload["ide"]["send_to_ide_enabled"])
    monkeypatch.setattr(manager._settings_service.store, "save", save)
    results = []
    first = threading.Thread(target=lambda: results.append(manager.save_settings()))
    second = threading.Thread(target=lambda: results.append(manager.set_setting("ide.send_to_ide_enabled", False)))
    first.start()
    try:
        assert entered.wait(timeout=5)
        second.start()
        time.sleep(0.05)
    finally:
        release.set()
        first.join(timeout=5)
        if second.ident is not None:
            second.join(timeout=5)
    assert results == [True, True]
    assert persisted == [True, False]
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))["ide"]["send_to_ide_enabled"] is False
