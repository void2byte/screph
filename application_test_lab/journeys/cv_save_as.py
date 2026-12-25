"""A real CV result through Save As and reopen of the copy, without recomputation."""

import json
from pathlib import Path

import numpy as np

from . import cv


def _saved_frame(path, element_id):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for item in data.get("gui_elements", []):
        if str(item.get("id")) == str(element_id):
            return data, item
    raise AssertionError(f"Saved project omitted frame {element_id}")


def _lifecycle(properties):
    lifecycle = dict((properties or {}).get("cv_compute_lifecycle") or {})
    binding = dict((properties or {}).get("cv_compute_binding") or {})
    return {"state": lifecycle.get("state"), "message": lifecycle.get("message"),
            "result_saved": lifecycle.get("result_saved"),
            "run_id": dict(lifecycle.get("result") or {}).get("run_id"),
            "binding_source_ref": binding.get("source_ref")}


def _ready(facts, run_id):
    return facts["state"] == "ready" and bool(facts["result_saved"]) and facts["run_id"] == run_id


def save_as_reopen(ex):
    from screen_selector.cv.auto_tune.background_saved import restore_element_saved_result

    manager = ex.canvas.data_manager
    root = ex.context.workspace_root / "save-as"
    original = root / "original" / "project.json"
    # Another file name gives the copy another artifact folder, so the
    # source is published under a new reference (relocation, same bytes).
    copy = root / "copy" / "save-as-copy.json"
    original.parent.mkdir(parents=True)
    copy.parent.mkdir(parents=True)
    yield from cv.configure(ex)
    cv.source(ex)
    yield ex.settle()
    # A run computed on a never-saved image is stale once that image is first
    # written as a file (another representation). Publish the source first.
    ok = manager.save_annotations(str(original), project_name="Save As original")
    ex.check("First save publishes the source", True, ok, matches=ok)
    ex.scene.tool("select")
    subject = ex.scene.add("ordinary", (10, 10, 620, 340), name="Save As subject")
    ex.scene.click(300, 170)
    yield ex.settle()
    runs = yield from cv.apply(ex, subject)
    ex.check("One real CV run was saved", 1, len(runs), matches=len(runs) == 1)
    run_id = next(iter(runs))
    mask = np.array(ex.panel.last_mask, copy=True)
    ex.check("The result has edges", "nonempty mask", int(np.count_nonzero(mask)),
             matches=bool(np.count_nonzero(mask)))
    with ex.performance.measure("project.save"):
        ok = manager.save_annotations(str(original), project_name="Save As original")
    ex.check("Save writes the computed result", True, ok, matches=ok)
    _, saved = _saved_frame(original, subject.id)
    facts = _lifecycle(saved.get("properties"))
    ex.check("Saved processing is ready with its run", {"state": "ready", "run_id": run_id}, facts,
             matches=_ready(facts, run_id))
    with ex.performance.measure("project.save_as"):
        ok = manager.save_annotations(str(copy), project_name="Save As copy")
    ex.check("Save As writes the copy", True, ok, matches=ok)
    copy_data, copied = _saved_frame(copy, subject.id)
    copy_facts = _lifecycle(copied.get("properties"))
    ex.check("Save As keeps the processing ready with the same run", {"state": "ready", "run_id": run_id},
             copy_facts, matches=_ready(copy_facts, run_id)
             and copy_facts["binding_source_ref"] != facts["binding_source_ref"])
    # The copy must not need the original's files.
    hidden = root / "original-hidden"
    (root / "original").rename(hidden)
    ex.check("The original project is out of reach", False, original.exists(), matches=not original.exists())

    finished = []
    port = cv.jobs(ex)

    def job_finished(owner, _result):
        if owner.owner_id == port.owner_id:
            finished.append(owner.owner_id)

    port.scheduler.job_finished.connect(job_finished)
    ex.defer(port.scheduler.job_finished.disconnect, job_finished)
    shown_before = ex.panel.last_mask
    with ex.performance.measure("project.load"):
        loaded = ex.canvas.load_project(str(copy))
    ex.check("The copy reopens", True, bool(loaded), matches=bool(loaded))
    yield ex.settle(0.5)
    reopened = ex.canvas.elements_map.get(subject.id)
    reopened_facts = _lifecycle(getattr(reopened, "properties", None))
    ex.check("The reopened frame keeps a ready result", {"state": "ready", "run_id": run_id}, reopened_facts,
             matches=reopened is not None and _ready(reopened_facts, run_id))
    state = ex.selector.deferred_cv_binding.state_for(subject.id)
    ex.check("Canvas presents the reopened result as saved", run_id,
             str((getattr(state, "result", None) or {}).get("run_id") or ""),
             matches=state is not None and bool(state.result_saved)
             and (state.result or {}).get("run_id") == run_id)
    # Ordinary selection hydrates the saved run into the processing panel.
    ex.scene.click(635, 355)
    yield ex.settle()
    ex.scene.click(300, 170)
    yield ex.wait(lambda: ex.panel.last_mask is not shown_before
                  and isinstance(ex.panel.last_mask, np.ndarray)
                  and np.array_equal(ex.panel.last_mask, mask),
                  "Selecting the reopened frame shows its saved result", 20)
    yield ex.settle(0.5)
    ex.check("No processing ran for the restored result", [], finished, matches=not finished)
    ex.check("No new run was created", [run_id], sorted(cv.run_ids(ex, subject)),
             matches=cv.run_ids(ex, subject) == {run_id})
    restored = restore_element_saved_result(ex.panel)
    ex.check("The saved run restores directly", True, restored, matches=restored is True)
    ex.final_evidence.update(
        run_id=run_id, original=str(hidden / "project.json"), copy=str(copy),
        source_ref_before=facts["binding_source_ref"], source_ref_after=copy_facts["binding_source_ref"],
        copy_artifact_root=copy_data.get("artifact_root"), mask_pixels=int(np.count_nonzero(mask)),
    )
