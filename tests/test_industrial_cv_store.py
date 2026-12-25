import json
from dataclasses import replace

import cv2
import numpy as np
import pytest

from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.industrial import run_repository as industrial_run_repository
from screen_selector.cv.industrial import atomic_publication
from screen_selector.cv.industrial.store import (
    IndustrialCvPersistenceError,
    IndustrialCvRunStore,
)


def _image() -> np.ndarray:
    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 10), (42, 34), (255, 255, 255), -1)
    return image


def _plan(*, threshold_method: str = "fixed") -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id="plan_store",
        actions=[
            IndustrialAction(
                action_id="action_1",
                action_type="measure_distance",
                source_ref="frame_1",
                steps=[
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": threshold_method, "threshold": 100},
                    ),
                    IndustrialActionStep(
                        id="contours",
                        step_type="find_contours",
                        params={"area_min": 10},
                    ),
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={"selection_policy": "largest"},
                    ),
                    IndustrialActionStep(id="emit", step_type="emit_result"),
                ],
            )
        ],
    )


def _run(plan: IndustrialCvPlan, *, run_id: str):
    inputs = IndustrialInputBundle.from_frames({"frame_1": _image()})
    return IndustrialCvPlanRunner().run_plan(plan, inputs, run_id=run_id)


def test_industrial_store_writes_manifest_trace_and_report(tmp_path):
    result = _run(_plan(), run_id="run_1")
    store = IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_1",
    )

    stored = store.persist(result)

    manifest = json.loads(store.layout.manifest_path.read_text(encoding="utf-8"))
    report = json.loads(
        (store.layout.root / stored.report_ref).read_text(encoding="utf-8")
    )
    run_payload = store.list_runs()[0]

    assert manifest["schema_version"] == "industrial-cv-session.v1"
    assert manifest["source"]["refs"] == ["frame_1"]
    assert manifest["plans"] == [stored.plan_ref]
    assert manifest["runs"] == [stored.run_ref]
    assert report["report_role"] == "industrial_cv_report"
    assert report["measurements"][0]["width_px"] == pytest.approx(31.0)
    assert run_payload["artifact_refs"]["trace"] == "trace.json"
    assert run_payload["inputs"][0]["artifact_kind"] == "source_image"
    assert run_payload["inputs"][0]["artifact_format"] == "png"
    source_ref = run_payload["inputs"][0]["artifact_ref"]
    assert source_ref.startswith("artifacts/sources/")
    assert (store.layout.root / stored.run_ref).parent.joinpath(source_ref).is_file()
    assert (store.layout.root / stored.trace_ref).exists()


def test_industrial_store_persists_failed_run_diagnostics(tmp_path):
    plan = _plan()
    action = plan.actions[0]
    # Use valid parameters with an impossible ROI at execution time; unknown
    # choice values are normalized before the immutable pipeline is compiled.
    roi = IndustrialActionStep(
        id="outside_roi", step_type="roi_extract",
        params={"x": 1000, "y": 1000, "width": 16, "height": 16},
    )
    plan = replace(plan, actions=(replace(action, steps=(roi, *action.steps)),))
    result = _run(plan, run_id="run_failed")
    store = IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_failed",
    )

    stored = store.persist(result)

    diagnostics = (store.layout.root / stored.diagnostics_ref).read_text(
        encoding="utf-8"
    )
    report = json.loads(
        (store.layout.root / stored.report_ref).read_text(encoding="utf-8")
    )
    assert result.run.status == "failed"
    assert "invalid_action_contract" in diagnostics
    assert report["diagnostics"][0]["code"] == "invalid_action_contract"


def test_industrial_store_source_artifact_failure_is_explicit_and_cleans_staging(
    monkeypatch,
    tmp_path,
):
    result = _run(_plan(), run_id="run_source_write_failed")
    store = IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_source_write_failed",
    )

    def fail_encode(*_args, **_kwargs):
        raise RuntimeError("png encoder unavailable")

    monkeypatch.setattr(cv2, "imencode", fail_encode)

    with pytest.raises(
        IndustrialCvPersistenceError,
        match="source_artifact_write_failed",
    ) as error:
        store.persist(result)

    assert error.value.diagnostic.code == "source_artifact_write_failed"
    assert error.value.diagnostic.found["error"] == "png encoder unavailable"
    assert not store.layout.run_dir("run_source_write_failed").exists()
    assert not store.layout.run_dir("run_source_write_failed").with_name(
        ".run_source_write_failed.tmp"
    ).exists()


def test_industrial_store_never_overwrites_existing_run(tmp_path):
    result = _run(_plan(), run_id="run_unique")
    store = IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_unique",
    )
    store.persist(result)

    with pytest.raises(FileExistsError, match="already exists"):
        store.persist(result)


def test_industrial_run_publication_retries_transient_scanner_lock(
    monkeypatch,
    tmp_path,
):
    source = tmp_path / ".run.tmp"
    target = tmp_path / "run"
    source.mkdir()
    real_replace = atomic_publication.os.replace
    attempts = 0

    def transient_replace(raw_source, raw_target):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError("transient scanner lock")
        return real_replace(raw_source, raw_target)

    monkeypatch.setattr(atomic_publication.os, "replace", transient_replace)
    monkeypatch.setattr(atomic_publication.time, "sleep", lambda _seconds: None)

    atomic_publication.publish_directory_without_overwrite(source, target)

    assert attempts == 3
    assert target.is_dir()
    assert not source.exists()


def test_industrial_run_publication_never_replaces_existing_target(tmp_path):
    source = tmp_path / ".run.tmp"
    target = tmp_path / "run"
    source.mkdir()
    target.mkdir()
    (target / "marker.txt").write_text("keep", encoding="utf-8")

    with pytest.raises(FileExistsError, match="already exists"):
        atomic_publication.publish_directory_without_overwrite(source, target)

    assert source.is_dir()
    assert (target / "marker.txt").read_text(encoding="utf-8") == "keep"


def test_industrial_store_trace_write_failure_is_structured_and_retryable(
    monkeypatch,
    tmp_path,
    caplog,
):
    result = _run(_plan(), run_id="run_trace_write_failed")
    store = IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_trace_write_failed",
    )
    original_write = industrial_run_repository._write_json_atomic

    def fail_trace_write(path, payload):
        if path.name == "trace.json":
            raise OSError("trace storage is unavailable")
        return original_write(path, payload)

    monkeypatch.setattr(
        industrial_run_repository,
        "_write_json_atomic",
        fail_trace_write,
    )
    caplog.set_level(
        "ERROR",
        logger="screen_selector.cv.industrial.run_repository",
    )

    with pytest.raises(IndustrialCvPersistenceError) as exc_info:
        store.persist(result)

    diagnostic = exc_info.value.diagnostic
    assert diagnostic.code == "trace_write_failed"
    assert diagnostic.plan_id == "plan_store"
    assert diagnostic.run_id == "run_trace_write_failed"
    assert diagnostic.required == {
        "trace_artifact": "complete JSON trace before run persistence",
    }
    assert diagnostic.found["error_type"] == "OSError"
    assert diagnostic.found["error"] == "trace storage is unavailable"
    assert "Do not review or export this run" in diagnostic.safe_action
    assert diagnostic.details == {"persistence_stage": "trace_write"}
    assert "industrial.store.trace_write_failed" in caplog.text
    assert not store.layout.run_dir("run_trace_write_failed").exists()
    assert not (
        store.layout.run_dir("run_trace_write_failed").with_name(
            ".run_trace_write_failed.tmp"
        )
    ).exists()

    monkeypatch.setattr(
        industrial_run_repository,
        "_write_json_atomic",
        original_write,
    )
    stored = store.persist(result)
    assert (store.layout.root / stored.trace_ref).exists()
