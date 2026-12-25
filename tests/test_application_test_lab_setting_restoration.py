"""Multi-stage live journeys retain one original setting and one exact owner."""

from types import SimpleNamespace

import pytest

from application_test_lab.journeys.base import LiveJourneyExecution


class Settings:
    def __init__(self):
        self.values = {"runtime": {"path": "original"}}
        self.writes = []
        self.accept = True

    def get_setting(self, key):
        return self.values[key]

    def set_setting(self, key, value):
        self.writes.append((key, value))
        if self.accept:
            self.values[key] = value
        return self.accept


@pytest.fixture
def journey(qapp, tmp_path):
    context = SimpleNamespace(workspace_root=tmp_path)
    execution = LiveJourneyExecution(context, scenario_id="owner-test", parameters={}, journey=lambda ex: iter(()))
    execution.selector = SimpleNamespace(settings_manager=Settings())
    yield execution
    execution.cleanup.close()
    execution.deleteLater()


def test_repeated_stages_restore_first_value_once_after_later_cleanup(journey):
    settings = journey.selector.settings_manager
    original_reference = settings.values["runtime"]
    journey.preserve_setting("runtime", {"path": "construction"})
    original_reference["path"] = "external mutation"
    journey.preserve_setting("runtime", {"path": "withheld"})
    seen = []
    journey.defer(lambda: seen.append(settings.get_setting("runtime")["path"]))
    journey.cleanup.close()
    assert seen == ["withheld"]
    assert settings.values["runtime"] == {"path": "original"}
    assert len(settings.writes) == 3
    assert journey.audit.verify() == [{"name": "runtime", "expected": {"path": "original"},
        "actual": {"path": "original"}, "passed": True}]


def test_repeated_setting_cannot_switch_its_restoration_owner(journey):
    first = journey.selector.settings_manager
    journey.preserve_setting("runtime", {"path": "construction"})
    replacement = Settings()
    journey.selector.settings_manager = replacement
    with pytest.raises(RuntimeError, match="restoration owner changed"):
        journey.preserve_setting("runtime", {"path": "foreign"})
    journey.cleanup.close()
    assert replacement.writes == []
    assert first.values["runtime"] == {"path": "original"}
    assert all(row["passed"] for row in journey.audit.verify())


def test_separate_audit_owner_is_still_rejected_before_mutation(journey):
    settings = journey.selector.settings_manager
    journey.audit.watch("runtime", lambda: settings.get_setting("runtime"))
    with pytest.raises(ValueError, match="Duplicate restoration owner"):
        journey.preserve_setting("runtime", {"path": "conflict"})
    assert settings.writes == []


def test_failed_later_write_keeps_original_restoration(journey):
    settings = journey.selector.settings_manager
    journey.preserve_setting("runtime", {"path": "construction"})
    settings.accept = False
    with pytest.raises(RuntimeError, match="Cannot configure"):
        journey.preserve_setting("runtime", {"path": "withheld"})
    settings.accept = True
    journey.cleanup.close()
    assert settings.values["runtime"] == {"path": "original"}
    assert all(row["passed"] for row in journey.audit.verify())
