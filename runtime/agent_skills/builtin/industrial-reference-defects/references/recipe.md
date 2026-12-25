# Comparison with a reference and localization of changes

## Task and inputs

Required: the current and golden frames, their hashes, camera geometry and an agreed ROI,
expected motion model, illumination, the permitted comparison region and the max changed
area. Golden is a verified reference of a specific revision and acquisition conditions;
a file name does not make an image a quality reference. Until domain review,
a change of pixels is only a defect candidate.

## Recipe and mathematics

1. For identical geometry use `reference_diff` with `alignment="none"`.
   Preprocessing of current and golden must be identical. The runner applies
   `roi_extract` and `normalize_lighting` only to current: before the run, crop golden
   to the same ROI, then process the crop with the same parameters. A golden of another
   size is rejected. CLAHE applied to each image independently can amplify noise and hide
   an illumination difference.
2. If a shift is possible, first run a separate `align_reference_ecc`. It takes current as
   source and golden as target. Public transform: p_target=H*p_source,
   `direction=source_to_target`. The kernel has already inverted the OpenCV ECC warp
   convention. Do not invert it again and do not change the frame order.
3. Start with `motion_model="translation"` and `initializer="phase_translation"`. Set the
   gates `min_texture_std`, `min_correlation`, `min_overlap_ratio` and
   `max_translation_px` for the task. The `euclidean` and `affine` models add freedom and
   may absorb a shape defect; enable them only with independent landmarks and the limits
   `max_rotation_deg`, `max_scale_deviation` and `max_shear`.
4. Put `reference_diff` right after `align_reference_ecc`, with the same `reference_ref`
   and `alignment="none"`; the validator rejects another alignment as
   `industrial_double_alignment`. `reference_diff` itself limits the change mask to the
   mask with the role `registration_valid_overlap` and records
   `registration_overlap_applied=True`. A step between them that creates its own mask
   would replace the overlap. Without registration, `reference_diff` ignores earlier masks.
5. Grayscale: D=abs(gray(current)-gray(golden)); M=255 if D>=T, else 0. After ECC, M is
   also 0 outside the overlap. A=count_nonzero(M), PASS if A<=A_max.
   T=0 marks even equal pixels, so choose a positive T.
   changed_ratio=A/(W*H), where W*H is the whole compared frame, not only the overlap.
6. `connected_components` after `reference_diff` lists the separate regions in
   `industrial.components`. Its area filter does not change the `reference_diff` decision.
   Put `stop_on_fail` after it: on a FAIL it stops all subsequent operations.
   This controls the CV workflow and is not an emergency stop of equipment.

The example covers identical geometry. For a shift, the `registered_reference_check` preset
builds steps 2-6 and also applies `normalize_lighting` to current.

```python
steps = [("reference_diff", {
    "reference_ref": "golden", "alignment": "none",
    "diff_threshold": 24, "max_changed_area_px2": 0,
})]
```

## Outputs and verification

`industrial.reference_diff` contains `reference_ref`, `reference_hash`, `alignment`,
`alignment_shift`, `alignment_response`, `changed_area_px2`, `changed_ratio`,
`changed_bbox`, `changed_component_count` and `passed`. `changed_component_count` counts
outer contours only. The decision is also added to `industrial.decisions`.

A FAIL decision gives the run status `decision_failed`. A contract or registration error
gives the run status `failed`, the action status `user_config_error` and a code in
`run.diagnostics`, for example `reference_missing`.

`industrial.registration` contains `status`, `frame_transform_2d`, `correlation`,
`overlap_ratio`, `residual` and `issue_code`. The aligned frame is in
`execution.evidence_materials[action_id]["aligned_image"]`; in a saved run,
`aligned_artifact_ref` points to its PNG. A rejected registration has
`status="rejected"` and `frame_transform_2d["valid"]=False`, and its matrix may be an
identity. Do not publish that matrix as success.

Actually executed: camera==camera: A=0, PASS; induced defect
[210:222,200:220] with +128 modulo 256: A=240, bbox=(200,210,20,12), FAIL at A_max=0.
The oracle is set by the introduced geometry itself, not by the detector output.
An independent shift of +5,-3 px was estimated by kernel registration as -5.06691,+3.10887 px
current→golden (error <=.35 px), correlation .999175, overlap .984432.
A uniform image with the value 128 was rejected as `registration_low_texture`.
With unknown lighting, perspective, a missing reference, insufficient
texture/overlap or strong deformation, explain the refusal; do not relax the threshold
to obtain a PASS. Neither a controlled defect nor an excellent ECC proves the
false-negative rate of real rejects.

## Verified local primary sources

`screen_selector/cv/industrial/steps/reference.py::ReferenceDiffStep`,
`AlignReferenceEccStep`; `vision/cv_algorithms/registration.py::register_image_2d`;
`tests/test_industrial_cv_reference_steps.py` and
`tests/test_industrial_cv_registration.py` — owner tests that were read.
Executed: `test_reference_defects_real_photo_exact_induced_geometry` (2 cases)
and `test_reference_registration_photo_translation_direction_and_low_texture`.

## Executable example of building a local plan

The function below is defined in the example and is not a Screph helper API. `steps`
is passed as a list of pairs from the recipe above. The runner validates the contract,
compiles it and executes the registered industrial operations.

```python
from screen_selector.cv.industrial.domain.actions import IndustrialAction, IndustrialActionStep
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.domain.coordinates import SpatialContract
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner

def run_recipe(current, steps, *, golden=None, spatial=None):
    plan = IndustrialCvPlan(
        plan_id="inspection-evaluation", spatial=spatial or SpatialContract(),
        actions=(IndustrialAction(
            action_id="inspection", action_type=steps[-1][0], source_ref="current",
            steps=tuple(IndustrialActionStep(str(i), kind, params)
                        for i, (kind, params) in enumerate(steps)),
        ),),
    )
    frames = {"current": current}
    if golden is not None:
        frames["golden"] = golden
    return IndustrialCvPlanRunner().run_plan(
        plan, IndustrialInputBundle.from_frames(frames))
```

Read data from `execution.run.outputs["inspection"]["data"]["industrial"]`;
read the status, diagnostics and traces from `execution.run`. `completed` means no errors
and no failed decision; a plan without decision steps also ends with it, so check that
`industrial.decisions` is not empty. An invalid plan does not start:
`run_plan` raises `IndustrialPlanValidationError`.

## External primary code: scope of applicability

[OpenCV 4.10.0: modules/video/src/ecc.cpp](https://github.com/opencv/opencv/blob/4.10.0/modules/video/src/ecc.cpp)
contains findTransformECC and the OpenCV warp convention with WARP_INVERSE_MAP inside,
explicit NaN and nonconvergence errors. The public Screph kernel already returns a
source-to-target transform; the OpenCV example does not change this contract.
The code of revision 4.10.0 was read; local runs were performed on 4.9.0.
The ECC mechanism was compared with the Screph kernel and checked with our own shift oracle;
upstream tests and the whole range of motion models were not executed here.

## Common contract and boundaries

The input is a frozen contiguous `uint8 H×W×3` BGR frame, its content hash,
source identity/revision, ROI in `image_px` and parameters set before the holdout run.
The mathematics applies to the current raster `current_px`; the ROI origin must not be
lost when transferring coordinates into the source image. Mask rectangles are
given as half-open intervals; contour geometry and the number of occupied pixels
do not coincide at the boundary. Keep transforms and units explicit.

Low-level kernels belong to `vision/`; the industrial plan, binding,
trace, decision and evidence belong to `screen_selector/cv/industrial/`. Canonical
annotation is changed by Selector through the current revision-checked candidate apply.
The skill prepares a verifiable recipe and explanation; it does not create a new tool,
equipment, permissions, dependency installer, PLC/CNC or runtime capability.
`industrial_workflow_status()` currently reports `workflow_ready=False`,
`candidate_decision_ready=True`, `canonical_markup_apply_ready=True`.
Each flag covers a different operation; a successful offline CV run does not change them.
Before an action, re-check the live scope, source revision, readiness and the owner's
policy. Do not add a confirmation beyond the owner's current contract.

## Origin of inputs and verification level

Offline evaluation uses the existing `load_demo_image_bgr("camera")`:
a real photo by Lav Varshney, CC0-1.0, 512×512; encoded SHA-256
`b0793d2adda0fa6ae899c03989482bff9a42d3d5690fc7e3648f2795d730c23a`.
Get metadata and notices through `get_demo_image("camera").provenance()`;
the encoded hash does not replace the hash of the frozen BGR artifact.
[Primary registry of image provenance](https://github.com/scikit-image/scikit-image/blob/e8a42ba85aaf5fd9322ef9ca51bc21063b22fcae/skimage/data/_fetchers.py),
scikit-image v0.25.2 revision `e8a42ba85aaf5fd9322ef9ca51bc21063b22fcae`.
The resource bytes are already shipped in `screen_selector/cv/demo_assets`; this package
adds no new asset or external dependency.

The description of the photo's license provenance is independent of the oracle of the introduced
geometry. The controlled overlay, shift, defect and assigned mm/px are synthetic;
this is not a photo of a factory defect and not a certified calibration. Even an
unaltered photo checks this algorithm on this input, not the accuracy of
inspecting an industrial object. Separate annotated real
batches, a holdout, changes of lighting/viewpoint and an estimate of false accept/false reject are needed.

Local evaluation: `tests/test_agent_skill_industrial_recipes.py`,
2026-10-04, OpenCV 4.9.0, NumPy 1.26.3, owner sources at
`aa3ac0e0aa90cad09d3aa440c5abfde6ceea9cf1`.
21 recipe tests and 11 existing industrial reference tests were actually executed.
This is not an A/B of the model effect, an installed artifact,
a Code/native handoff, a live line or an end-to-end production qualification.
