from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

import screen_selector.cv.industrial.canonical_apply_service as service


class _Canvas:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.added: list[object] = []

    def add_element(self, value: object) -> None:
        self.added.append(value)
        if self.fail:
            raise RuntimeError("mutation failed")

    def update_element(self, value: object) -> None:
        self.add_element(value)

    def add_feature(self, value: object) -> None:
        self.add_element(value)

    def update_feature(self, value: object) -> None:
        self.add_element(value)


def _install_common(monkeypatch, *, persist) -> list[object]:
    rollbacks: list[object] = []
    monkeypatch.setattr(
        service,
        "prepare_candidate_to_markup_apply",
        lambda *args, **kwargs: SimpleNamespace(
            target_kind="element",
            target_ref="element-1",
            target={"id": "element-1"},
            operation="create",
            expected_target_revision="",
            actual_target_revision="revision-1",
        ),
    )
    monkeypatch.setattr(service, "build_applied_promotion_audit", lambda **kwargs: {"status": "applied"})
    monkeypatch.setattr(service, "build_failed_promotion_audit", lambda **kwargs: {"status": "failed", "rollback": kwargs["rollback"]})
    monkeypatch.setattr(service, "preflight_promotion_apply_audit_persistence", lambda *args, **kwargs: None)
    monkeypatch.setattr(service, "persist_promotion_apply_audit", persist)
    monkeypatch.setattr(service, "canonical_markup_apply_transaction", lambda canvas: nullcontext())
    monkeypatch.setattr(service, "rollback_candidate_to_markup_apply", lambda *args, **kwargs: rollbacks.append("rollback") or {"success": True})
    monkeypatch.setattr(service, "raise_for_candidate_to_markup_rollback_failure", lambda *args, **kwargs: None)
    return rollbacks


def _execute(canvas, *, refresh=lambda *_: None, publish=lambda *_: None):
    return service.execute_industrial_canonical_apply(
        patch={"schema_version": "industrial-markup-promotion.v2"},
        review={"run_id": "run"},
        audit_context={"run_id": "run"},
        workflow_status={"canonical_markup_apply_ready": True},
        current_run_id="run",
        markup_refs_ref="runs/run/artifacts/markup_refs.json",
        canvas=canvas,
        apply_preview={"state": "ready"},
        audit_store_config=None,
        refresh_target=refresh,
        publish_audit=publish,
    )


def test_apply_service_success(monkeypatch) -> None:
    _install_common(monkeypatch, persist=lambda config, payload, **kwargs: dict(payload, persistence={"status": "persisted"}))
    refreshed: list[tuple[str, str]] = []

    result = _execute(_Canvas(), refresh=lambda kind, ref: refreshed.append((kind, ref)))

    assert result["applied"] is True
    assert refreshed == [("element", "element-1")]
    assert result["audit"]["persistence"]["status"] == "persisted"


def test_apply_service_rolls_back_mutation_failure(monkeypatch) -> None:
    rollbacks = _install_common(monkeypatch, persist=lambda config, payload, **kwargs: payload)
    published: list[dict] = []

    with pytest.raises(RuntimeError, match="mutation failed"):
        _execute(_Canvas(fail=True), publish=published.append)

    assert rollbacks == ["rollback"]
    assert published[0]["status"] == "failed"


def test_apply_service_rolls_back_required_audit_failure(monkeypatch) -> None:
    def persist(config, payload, *, required_after_mutation):
        if required_after_mutation:
            raise OSError("audit failed")
        return payload

    rollbacks = _install_common(monkeypatch, persist=persist)

    with pytest.raises(OSError, match="audit failed"):
        _execute(_Canvas())

    assert rollbacks == ["rollback"]


def test_apply_service_surfaces_critical_rollback_failure(monkeypatch) -> None:
    _install_common(monkeypatch, persist=lambda config, payload, **kwargs: payload)
    monkeypatch.setattr(
        service,
        "raise_for_candidate_to_markup_rollback_failure",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("rollback failed")),
    )

    with pytest.raises(RuntimeError, match="rollback failed"):
        _execute(_Canvas(fail=True))
