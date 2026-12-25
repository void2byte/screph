"""Three restart-separated journeys; the coordinator owns the managed process."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path

import psutil

from ..plugin_scenario import _connect, _manager
from . import authoring, processing
from .fixtures import EXPECTED_BASELINE_COUNT, EXPECTED_SELECTED_COUNT, snapshot_sources


def _receipt(ex, name, data):
    path = ex.output / (name + ".json")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence.update({name.replace("-", "_"): str(path),
                             name.replace("-", "_") + "_sha256": sha256(path.read_bytes()).hexdigest()})
    return path


def author(ex):
    yield from processing.source(ex)
    yield from processing.builtin(ex, "01")
    # Scene02 belongs to the film execution's existing explanation renderer.
    yield from ex.film_cue("02", window=ex.selector)
    yield from ex.film_barrier()
    root = yield from authoring.create_personal(ex)
    from application_plugins.manifest import read_manifest
    manifest = read_manifest(root)
    ex.parameters.update(plugin_path=str(root), plugin_id=manifest.id)
    yield from _connection(ex)
    ex.final_evidence.update(plugin_path=str(root), plugin_id=manifest.id, context_id=manifest.id,
                             model_requests=0 if ex.parameters.get("agent_recording") else 1, restart_required=True)
    yield from ex.film_barrier()


def _connection(ex):
    """Preserve the existing trust/chooser checks and its close lifecycle."""
    flow, introduced = _connect(ex), False
    try:
        while True:
            try:
                step = next(flow)
            except StopIteration:
                break
            manager = _manager()
            if manager is not None and not introduced:
                introduced = True
                yield from ex.film_cue("06a", window=manager, target=manager.connect_button)
            if getattr(step, "label", "").startswith("Owned window drained:"):
                # _drain's predicate requests close; finish narration and stop
                # recording this host before that predicate first executes.
                yield from ex.film_barrier()
                ex.set_host(ex.selector)
            yield step
    finally:
        flow.close()


def exercise_and_refine(ex):
    manifest, panel = yield from processing.context(ex)
    yield from processing.source(ex)
    yield from ex.film_cue("06b", window=ex.selector, target=panel)
    yield from ex.film_barrier()
    yield from ex.film_cue("07a", window=ex.selector, target=panel)
    yield from processing.prepare(ex, panel, refined=False)
    baseline = yield from processing.run(ex, phase="baseline")
    yield from ex.film_barrier()
    yield from ex.film_cue("07b", window=ex.selector, target=ex.panel.preview)
    yield from ex.film_barrier()
    refined = yield from authoring.refine_personal(ex, manifest.root)
    data = {"format": "screph.plugin-authoring-film.baseline.v1", "plugin_path": str(manifest.root),
            "plugin_id": manifest.id, "manifest_sha256": manifest.sha256,
            "process_id": os.getpid(), "process_create_time": psutil.Process().create_time(),
            "input": ex.final_evidence["training_input"], "baseline": baseline,
            "refinement": refined, "restart_required": True}
    _receipt(ex, "baseline-receipt", data)
    ex.final_evidence.update(model_requests=0 if ex.parameters.get("agent_recording") else 1, restart_required=True,
                             plugin_path=str(manifest.root), plugin_id=manifest.id)


def _baseline(ex, manifest):
    path = Path(str(ex.parameters.get("baseline_receipt", "")))
    expected = str(ex.parameters.get("baseline_receipt_sha256", ""))
    if not path.is_absolute() or len(expected) != 64:
        raise ValueError("Select the exact baseline receipt and its SHA-256")
    raw = path.read_bytes()
    if len(raw) > 4 * 1024 * 1024 or sha256(raw).hexdigest() != expected:
        raise ValueError("Baseline evidence integrity mismatch")
    data = json.loads(raw)
    if (data.get("format") != "screph.plugin-authoring-film.baseline.v1"
            or data.get("plugin_path") != str(manifest.root) or data.get("plugin_id") != manifest.id
            or data.get("manifest_sha256") != manifest.sha256 or not data.get("restart_required")):
        raise ValueError("Baseline does not identify this exact connected plugin")
    if (data.get("process_id"), data.get("process_create_time")) == (os.getpid(), psutil.Process().create_time()):
        raise ValueError("Refined plugin must be checked in a fresh managed process")
    actual = snapshot_sources(manifest.root, ex.output, "v2-verified")
    if actual["source_tree_sha256"] != data["refinement"]["source_snapshot"]["source_tree_sha256"]:
        raise ValueError("Plugin sources changed after the observed refinement turn")
    ex.final_evidence["verified_source_snapshot"] = actual
    return data


def exercise_final(ex):
    manifest, panel = yield from processing.context(ex)
    baseline = _baseline(ex, manifest)
    fixture = yield from processing.source(ex)
    if fixture["pixels_sha256"] != baseline["input"]["pixels_sha256"]:
        raise AssertionError("Comparison input differs from the first version")
    yield from ex.film_cue("09a", window=ex.selector, target=panel)
    yield from processing.prepare(ex, panel, refined=True)
    final = yield from processing.run(ex, phase="refined")
    if final["receipt"]["job_id"] == baseline["baseline"]["receipt"]["job_id"]:
        raise AssertionError("Comparison reused a previous CV job")
    if (baseline["baseline"]["checks"]["component_count"] != EXPECTED_BASELINE_COUNT
            or final["checks"]["component_count"] != EXPECTED_BASELINE_COUNT):
        raise AssertionError("Size selection must preserve the actual CV result")
    yield from ex.film_barrier()
    from .size_inspection import inspect_sizes
    selection = yield from inspect_sizes(ex, panel, final)
    if len(selection["selected_indices"]) != EXPECTED_SELECTED_COUNT:
        raise AssertionError("Both size boundaries must leave two suitable objects")
    _receipt(ex, "comparison-receipt", {"format": "screph.plugin-authoring-film.comparison.v2",
        "plugin_path": str(manifest.root), "plugin_id": manifest.id, "manifest_sha256": manifest.sha256,
        "source_snapshot": ex.final_evidence["verified_source_snapshot"],
        "input": fixture, "baseline": baseline["baseline"], "refined": final,
        "size_selection": selection, "same_input": True, "cv_contours_preserved": True,
        "small_and_large_excluded_from_selection": True})
    yield from processing.builtin(ex, "10")
    # The final actual teaching panel/result stays alive through the last speech
    # barrier. Standard LiveJourney/Canvas/Capture owners restore it afterwards.
    # Switching context unmounts the old QWidget. Resolve the new contribution
    # from its owner after returning, never reveal the destroyed wrapper.
    _manifest, panel = yield from processing.context(ex)
    yield from processing._reveal(ex, panel)
    yield from ex.film_barrier()
    ex.final_evidence.update(model_requests=0, plugin_path=str(manifest.root), plugin_id=manifest.id,
                             qualification="authoring_restart_cv_size_sort_and_two_sided_range")
