"""Saved observations cannot become current readiness merely by being read."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from capability_registry.contracts import CapabilitySnapshot, CapabilityState


NOW = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)


def _snapshot(**changes):
    return replace(CapabilitySnapshot(
        capability_id="test.runtime", provider_id="test",
        state=CapabilityState.READY, checked_at=NOW.isoformat(),
        ttl_seconds=300,
    ), **changes)


@pytest.mark.parametrize("changes", [
    {"stale": True}, {"incomplete": True}, {"ttl_seconds": 0},
    {"checked_at": (NOW - timedelta(seconds=300)).isoformat()},
    {"checked_at": (NOW + timedelta(seconds=1)).isoformat()},
    {"checked_at": "invalid"}, {"checked_at": ""},
    {"checked_at": "2026-10-22T12:00:00"},
])
def test_unqualified_observation_is_unknown_without_mutating_evidence(changes):
    snapshot = _snapshot(**changes)
    before = snapshot.to_dict()
    assert snapshot.effective_state(at=NOW) is CapabilityState.UNKNOWN
    assert snapshot.to_dict() == before
    assert snapshot.state is CapabilityState.READY


@pytest.mark.parametrize("state", list(CapabilityState))
def test_fresh_complete_observation_preserves_owner_state(state):
    snapshot = _snapshot(state=state, checked_at="2026-10-22T13:59:59+02:00")
    assert snapshot.effective_state(at=NOW) is state
    assert snapshot.is_fresh(at=NOW)
    assert not snapshot.is_fresh(at=NOW.replace(tzinfo=None))


@pytest.mark.parametrize("changes", [
    {"checked_at": "2000-01-01T00:00:00Z"},
    {"checked_at": "2999-01-01T00:00:00Z"},
    {"stale": True}, {"incomplete": True},
])
def test_cv_required_readiness_rejects_old_or_incomplete_ready_snapshot(changes):
    from capability_registry.contracts import utc_now_iso
    from screen_selector.cv.task_catalog.contracts import (
        CatalogReadinessState, RecipeSupport, TaskMaturity,
    )
    from screen_selector.cv.task_catalog.readiness import evaluate_readiness

    task = SimpleNamespace(task_id="test.task", maturity=TaskMaturity.SUPPORTED,
        required_capability_ids=("test.runtime",), optional_capability_ids=())
    recipe = SimpleNamespace(recipe_id="test.recipe", support_state=RecipeSupport.SUPPORTED,
        required_capability_ids=(), optional_capability_ids=())
    good = _snapshot(checked_at=utc_now_iso())
    reader = SimpleNamespace(get_snapshot=lambda _: good)
    assert evaluate_readiness(task, recipe, reader).runnable
    reader.get_snapshot = lambda _: replace(good, **changes)
    result = evaluate_readiness(task, recipe, reader)
    assert result.state is CatalogReadinessState.UNKNOWN
    assert not result.runnable
    assert result.can_open_draft


@pytest.mark.parametrize("changes,code", [
    ({"checked_at": "2000-01-01T00:00:00Z"}, "readiness_stale"),
    ({"incomplete": True}, "readiness_incomplete"),
])
def test_voice_readiness_assesses_persisted_evidence_without_active_probe(monkeypatch, changes, code):
    from capability_registry.contracts import utc_now_iso
    from capability_registry.providers import voice_runtime as provider_module
    from voice_control.screph_integration import session_runtime as module

    snapshot = _snapshot(checked_at=utc_now_iso())
    snapshot = replace(snapshot, **changes)
    monkeypatch.setattr(provider_module.VoiceRuntimePassiveProvider, "probe",
        lambda self, request: (snapshot,))
    monkeypatch.setattr(provider_module.VoiceRuntimePassiveProvider, "__init__",
        lambda self: None)
    monkeypatch.setattr(module, "_apply_in_process_dependency_readiness", lambda values: values)
    monkeypatch.setattr(module, "_apply_selected_vosk_model_readiness",
        lambda values, **kwargs: values)
    runtime = module.ScrephVoiceSessionRuntime.__new__(module.ScrephVoiceSessionRuntime)
    descriptor = SimpleNamespace(provider_id="vosk", capability_id=snapshot.capability_id)
    runtime._provider_factories = (SimpleNamespace(capability_descriptors=(descriptor,)),)
    runtime.settings_adapter = SimpleNamespace(capture_snapshot=lambda: {})
    result, = runtime.probe_capability_readiness("vosk")
    assert not result.available
    assert result.code == code
    assert result.stale == (code == "readiness_stale")


def test_privacy_readiness_explains_expired_observation():
    from data_privacy_center.ui.window import _capability_reason_text

    snapshot = _snapshot(checked_at="2000-01-01T00:00:00Z")
    assert "capability_snapshot_stale" in _capability_reason_text(snapshot)
