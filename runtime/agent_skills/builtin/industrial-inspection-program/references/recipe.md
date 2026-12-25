# Code: local inspection program

## Inputs and owners

Needed: the exact saved project revision, the industrial run ID and action ID, the
execution recipe saved by that run, source/reference hashes, declared input/output
contracts and the runtime selected by the user. Assistant prepares CV evidence; Code
prepares the program, failure handling and artifact/result receipt.
Do not copy parameters from the current mutable UI and do not replace an unknown recipe
with similar OpenCV calls. The fact that a program was opened/delivered does not prove
that it ran.

## Preparing a reproducible contract

1. Read the saved run, `runs/<run_id>/run.json` under the industrial store root, and
   check that `execution_recipes[action_id]` exists.
   `industrial_codegen_recipe_ir(payload, action_id=...)` creates an immutable IR from
   this saved recipe, not from a draft plan.
2. The current runner saves a recipe only for actions containing `align_reference_ecc` or
   `connected_components`. The ordinary `reference_check` preset has neither step, so it
   has no recipe. Code must report the absence and request a saved run of a suitable
   verified scheme, not write up a recipe by hand and pass it off as executed.
   The recipe is built before the steps run, so a failed run can also have one: check
   the run status separately.
3. Check method keys, defaults, actual parameters, `recipe_hash`, content hashes of the
   reference resources, ROI/spatial, OpenCV/backend provenance.
   Do not replace an industrial step with a generic template algorithm.
4. For reference inspection there is the `registered_reference_check` preset:
   `roi_extract` → `normalize_lighting` → `align_reference_ecc` → `reference_diff`
   (`alignment` is `none`) → `connected_components` → `stop_on_fail` → `emit_result`.
   The runner neither crops nor normalizes the golden. Crop it to the same ROI first,
   then normalize the crop with the parameters of the `normalize_lighting` step;
   `normalize_golden` below uses the preset defaults. A golden of another size is
   rejected with `registration_shape_mismatch`. An unprocessed golden with a normalized
   current frame compares different materials.
5. Form the program through the actual contract of the saved project.
   For an element with a saved CV binding, call `automation_runtime.evaluate_project_cv`
   and check the returned `status` and `issues`; one frame is not a temporal replay.
   This function passes no golden to industrial steps, so it cannot reproduce
   `align_reference_ecc` or `reference_diff`.
   Without a suitable binding, the offline `IndustrialCvPlanRunner` below is a separate
   local check of the recipe, not an end-to-end saved project program.
6. After the run, check the status, diagnostics, recipe/source/reference hashes and
   inspection outputs, then save the receipt through the Code/result store.
   `completed` means no errors and no failed decision, `decision_failed` is an inspection
   FAIL, `failed` is an execution error. Keep a FAIL as FAIL; export/control readiness is
   determined separately.

## Executable example of a local evaluation

This is a local program without equipment and project binding. Its runner and IR calls,
and the store call from the next section, were actually verified. It is not a ready
native Code Handoff. The ROI here is the whole frame, so the golden is not cropped.

```python
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.industrial.execution_recipe import industrial_codegen_recipe_ir
from screen_selector.cv.industrial.planning.presets import IndustrialPresetRequest, build_industrial_preset
from screen_selector.cv.industrial.steps.primitives import NormalizeLightingStep

def normalize_golden(golden):
    params = {"method": "clahe", "clip_limit": 2.0, "tile_grid_size": 8}
    return NormalizeLightingStep().run_as_step(golden, params, {}).image

def inspect(current, normalized_golden):
    height, width = current.shape[:2]
    plan = build_industrial_preset(IndustrialPresetRequest(
        preset_id="registered_reference_check", plan_id="inspection-plan",
        action_id="inspection", source_ref="current", reference_ref="golden",
        roi={"space": "image_px", "x": 0, "y": 0, "w": width, "h": height},
        params={"reference_diff": {"diff_threshold": 24, "max_changed_area_px2": 100}},
    ))
    execution = IndustrialCvPlanRunner().run_plan(
        plan, IndustrialInputBundle.from_frames(
            {"current": current, "golden": normalized_golden}))
    ir = industrial_codegen_recipe_ir(execution.run.to_dict(), action_id="inspection")
    return execution, ir
```

Without `run_id`, `run_plan` gives every run of the same `plan_id` the same ID. To save
several runs, pass a new `run_id` each time, and give a changed plan a new `plan_id`;
otherwise `persist` raises `FileExistsError`.

## Verification and postconditions

With the `camera` photo, its normalized copy as golden and the
`registered_reference_check` preset, a run was actually executed with `completed`; the IR
contains exactly the seven expected operations. Changing `diff_threshold` in the plan
from 24 to 200 after the run leaves 24 in the IR.
`IndustrialCvRunStore.at(root, session_id=...).persist(execution)` saves the run, recipe
and artifacts; JSON read-back gives the same `recipe_hash` and reference `content_hash`.
Resource rows in the codegen IR are dicts, read `["content_hash"]`.
A run with only `reference_diff` is `completed`, but IR extraction rejects it with
`ValueError: ... no execution recipe ...`; this rejection was verified separately.

Difference/segmentation parameters must be frozen before holdout.
The program must distinguish method failure, absent/ambiguous measurement,
`decision_failed`, stale input and unavailable runtime. PLC, CNC, toolpath, physical
actuation, production review/export and hardware stop are not part of this recipe.
`stop_on_fail` stops the CV pipeline, it does not control the machine.
Foundation readiness and candidate apply do not authorize production.

## Verified local primary sources

In `screen_selector/cv/industrial/`: `planning/presets.py`, `execution/runner.py`,
`execution_recipe.py::industrial_codegen_recipe_ir` and `store.py`. The tests in
`tests/test_industrial_cv_registration.py` were read.
`test_inspection_program_recipe_freeze_and_persisted_ir` and
`test_inspection_program_plain_reference_preset_has_no_codegen_recipe` from
`tests/test_agent_skill_industrial_recipes.py` were run.

## External primary code: scope of applicability

[OpenCV 4.10.0: modules/video/src/ecc.cpp](https://github.com/opencv/opencv/blob/4.10.0/modules/video/src/ecc.cpp)
is the verified primary mechanism of ECC in the registered preset. Revision 4.10.0 was
read; the current Screph implementation was executed on OpenCV 4.9.0 and the frozen parameters, IR
and persisted hashes were checked. Source reading and a local program do not replace
Code/native delivery or production line qualification.
Do not copy upstream code/headers into a generated artifact without a separate license
check: individual files carry retained notices.

## Common contract and limits

The input is a frozen contiguous `uint8 H×W×3` BGR frame, its content hash, source
identity/revision, ROI in `image_px` and parameters set before the holdout run. The math
refers to the current raster `current_px`; the ROI origin must not be lost when
transferring coordinates into the source image. Mask rectangles are given as half-open
intervals; contour geometry and the number of occupied pixels do not coincide at the
boundary. Store transforms and units explicitly.

Low-level kernels belong to `vision/`; the industrial steps, plan, binding, trace,
decision and evidence to `screen_selector/cv/industrial/`. The canonical annotation is
changed by Selector through the current revision-checked candidate apply. The skill
prepares a verifiable recipe and an explanation, it does not create a new tool, equipment, rights,
dependency installer, PLC/CNC or runtime capability.
`industrial_workflow_status()` currently reports `workflow_ready=False`,
`candidate_decision_ready=True`, `canonical_markup_apply_ready=True`.
Each flag covers a different operation; a successful offline CV run does not change them.
For an action, check live scope, source revision, readiness and the owner's policy anew.
Do not add confirmation beyond the owner's current contract.

## Origin of inputs and level of verification

Offline evaluation uses the existing `load_demo_image_bgr("camera")`: a real photo by Lav
Varshney, CC0-1.0, 512×512; encoded SHA-256
`b0793d2adda0fa6ae899c03989482bff9a42d3d5690fc7e3648f2795d730c23a`.
Take metadata and notices through `get_demo_image("camera").provenance()`; the encoded
hash does not replace the hash of the frozen BGR artifact.
[Primary registry of image provenance](https://github.com/scikit-image/scikit-image/blob/e8a42ba85aaf5fd9322ef9ca51bc21063b22fcae/skimage/data/_fetchers.py),
scikit-image v0.25.2 revision `e8a42ba85aaf5fd9322ef9ca51bc21063b22fcae`.
The resource bytes are already shipped in `screen_selector/cv/demo_assets`; this pack
adds no new asset or external dependency.

The description of the licensing origin of the photo is independent of the oracle of the
introduced geometry. Controlled overlay, shift, defect and the assigned mm/px are
synthetic; this is not a photo of a factory defect and not certified calibration. Even an
unmodified photo checks the given algorithm on the given input, not the accuracy of
inspection of an industrial object. Separate labeled real batches, holdout, variation of
lighting/viewpoint and estimation of false accept/false reject are needed.

Local evaluation: `tests/test_agent_skill_industrial_recipes.py`, 2026-10-04, OpenCV
4.9.0, NumPy 1.26.3, owner sources at `aa3ac0e0aa90cad09d3aa440c5abfde6ceea9cf1`.
21 recipe tests and 11 existing industrial reference tests were actually executed.
This is not an A/B of the model effect, installed artifact, Code/native handoff, live
line or end-to-end production qualification.
