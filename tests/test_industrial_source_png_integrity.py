"""A persisted source PNG must match the pixels described by run provenance."""

from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from screen_selector.cv.industrial.domain.actions import IndustrialAction, IndustrialActionStep
from screen_selector.cv.industrial.domain.inputs import IndustrialFrameInput, IndustrialInputBundle
from screen_selector.cv.industrial.domain.manifests import IndustrialCvArtifactLayout
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.domain.runs import IndustrialCvRun
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunResult
from screen_selector.cv.industrial.run_repository import IndustrialRunRepository
from screen_selector.cv.industrial.store_contracts import IndustrialCvPersistenceError


def _result(image, reference=None, *, run_id="run"):
    # Typed persistence fixture, not a claim that the CV pipeline was executed.
    inputs = IndustrialInputBundle(tuple(
        IndustrialFrameInput(ref, pixels, metadata={"capture": {"role": ref}})
        for ref, pixels in (("source", image), ("reference", image if reference is None else reference))
    ))
    source, reference_input = (frame.provenance() for frame in inputs.frames)
    plan = IndustrialCvPlan("plan", (IndustrialAction(
        "inspect", "reference_check", "source", steps=(IndustrialActionStep(
            "compare", "reference_diff", {"reference_ref": "reference", "alignment": "none"},
        ),),
    ),))
    run = IndustrialCvRun(
        run_id, plan.plan_id, "completed", inputs=(source, reference_input),
        outputs={"inspect": {"source": source, "data": {"industrial": {"source": source}}}},
        traces=({"action_id": "inspect", "source": source, "references": [reference_input]},),
    )
    return IndustrialCvPlanRunResult(plan, run, inputs)


def _repo(root):
    return IndustrialRunRepository(IndustrialCvArtifactLayout(root), "session")


def _assert_sources(repo, result, stored):
    run_path = repo.layout.root / stored.run_ref
    payload = json.loads(run_path.read_text(encoding="utf-8"))
    assert payload["outputs"] == result.run.to_dict()["outputs"]
    assert len(payload["inputs"]) == 2
    for saved, original in zip(payload["inputs"], result.inputs.frames, strict=True):
        path = run_path.parent / saved["artifact_ref"]
        decoded = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        assert decoded is not None
        assert decoded.dtype == original.image.dtype
        assert decoded.shape == original.image.shape
        np.testing.assert_array_equal(decoded, original.image)
        restored = IndustrialFrameInput(saved["source_ref"], decoded, metadata=saved["metadata"])
        assert restored.provenance() == original.provenance()
        assert saved["content_hash"] == restored.content_hash
    return payload


@pytest.mark.parametrize("dtype", [np.uint8, np.uint16], ids=["uint8", "uint16"])
@pytest.mark.parametrize("shape", [(3, 4), (3, 4, 3), (3, 4, 4)], ids=["gray", "bgr", "bgra"])
def test_persisted_source_png_preserves_dtype_shape_values_and_provenance(tmp_path, dtype, shape):
    image = (np.arange(np.prod(shape)).reshape(shape) * 31 + 7).astype(dtype)
    result = _result(image, np.flip(image, axis=1))
    before = json.dumps(result.to_dict(), sort_keys=True)
    repo = _repo(tmp_path)

    stored = repo.persist(result)

    payload = _assert_sources(repo, result, stored)
    assert json.dumps(result.to_dict(), sort_keys=True) == before
    assert _repo(tmp_path).list_runs() == (payload,)


@pytest.mark.parametrize("role", ["source", "reference"])
@pytest.mark.parametrize("image", [
    np.array([[0.25, 1.5], [256.0, 500.75]], dtype=np.float32),
    np.array([[0, 1], [2, 3]], dtype=np.float32),  # Values alone would compare equal.
    np.arange(4, dtype=np.uint8).reshape(2, 2, 1),  # PNG loses the singleton axis.
], ids=["float-loss", "float-same-values", "singleton-channel"])
def test_lossy_source_encoding_is_not_published_and_corrected_retry_is_possible(tmp_path, role, image):
    good = np.arange(4, dtype=np.uint8).reshape(2, 2)
    repo = _repo(tmp_path)
    repo.persist(_result(good, run_id="kept"))
    manifest_before = repo.layout.manifest_path.read_bytes()
    history = repo.list_runs()
    result = _result(image if role == "source" else good, image if role == "reference" else good)
    before = json.dumps(result.to_dict(), sort_keys=True)

    with pytest.raises(IndustrialCvPersistenceError, match="source_artifact_write_failed") as error:
        repo.persist(result)

    assert "cannot be preserved exactly as PNG" in error.value.diagnostic.found["error"]
    assert repr(role) in error.value.diagnostic.found["error"]
    assert error.value.diagnostic.details["persistence_stage"] == "source_artifacts"
    assert repo.layout.manifest_path.read_bytes() == manifest_before
    assert not repo.layout.run_dir("run").exists()
    assert not repo.layout.run_dir("run").with_name(".run.tmp").exists()
    assert json.dumps(result.to_dict(), sort_keys=True) == before
    reopened = _repo(tmp_path)
    assert reopened.list_runs() == history
    corrected = _result(good)
    stored = reopened.persist(corrected)
    _assert_sources(reopened, corrected, stored)
    assert reopened.read_manifest().run_refs.count(stored.run_ref) == 1
    assert reopened.list_runs()[:-1] == history


@pytest.mark.parametrize("corruption", ["wrong-pixels", "undecodable"])
def test_successful_encoder_return_is_not_sufficient_for_source_publication(tmp_path, monkeypatch, corruption):
    result = _result(np.arange(4, dtype=np.uint8).reshape(2, 2))
    repo = _repo(tmp_path)
    encode = cv2.imencode

    def corrupt_encode(extension, image):
        if corruption == "undecodable":
            return True, np.frombuffer(b"not a PNG", dtype=np.uint8)
        return encode(extension, np.full_like(image, 99))

    monkeypatch.setattr(cv2, "imencode", corrupt_encode)
    with pytest.raises(IndustrialCvPersistenceError, match="source_artifact_write_failed"):
        repo.persist(result)
    assert not repo.read_manifest().run_refs
    assert not repo.layout.run_dir("run").exists()
    assert not repo.layout.run_dir("run").with_name(".run.tmp").exists()
