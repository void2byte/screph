# Presence of a fragment by template

## Task and inputs

Required: the current image/ROI, a golden crop with non-trivial texture at the same scale,
the method, `threshold`, `nms_iou`, `max_results` and the number of matches expected by
the task. Choose a distinctive area that stays the same on every good part. A uniform
block, repeating fasteners or a changing background makes a weak template.

## Recipe and mathematics

1. Freeze the golden crop and its content hash. Check that it fits in the current ROI and
   that its pixels vary. The plan steps process only current, so apply the same
   preprocessing to golden before the run.
2. Industrial `template_match` calls the reusable kernel with fixed scale=1 and
   without edge preprocessing. It does not compensate for rotation or a scale change;
   for those, choose another explicit workflow.
3. `ccoeff_normed` centres the patch P and template T in each colour channel:
   score=Σ(P-P̄)(T-T̄)/sqrt(Σ(P-P̄)²Σ(T-T̄)²). For a constant template the denominator is
   zero, so the step rejects a reference whose colour channels are all constant.
   `ccoeff_normed` ignores alpha: a change of alpha alone does not add texture. An almost
   constant template passes this check; check the suitability of weak texture on a domain
   holdout.
   `ccorr_normed` does not subtract the mean and is sensitive to the background.
   For `sqdiff_normed` the kernel returns 1 minus the normalized squared difference, so
   a higher score is better for all three methods. With `ccorr_normed` and
   `sqdiff_normed`, the alpha channel of a BGRA reference is used as the match mask.
4. Threshold .99 in the evaluation is a strict gate for an exact photo crop, not
   a universal presence threshold; the step default is .85. Fix the threshold on a separate
   development sample and check missing/similar parts on the holdout.
5. `nms_iou=0.25` suppresses windows whose IoU with a better match exceeds .25;
   `max_results` limits the output. Before NMS the kernel keeps only the
   `max_results * 8` best windows, so one wide peak can crowd out a weaker separate match.
   If matches may be missing or `match_count` equals `max_results`, repeat with a higher
   limit. One match is not proof of uniqueness: check all suitable independent matches,
   the expected layout and the distance between them.
6. Number of matches: zero means absent at this threshold, one is a candidate, several are
   ambiguous unless the repetition is expected. The action status `ok_empty` means that
   valid inputs gave no match; it does not mean a missing input.
7. `template_match` does not record a decision. The run status is `completed` both with
   and without a match, so compare the number of matches with the expected one yourself.

```python
steps = [("template_match", {
    "reference_ref": "golden", "method": "ccoeff_normed",
    "threshold": 0.99, "nms_iou": 0.25, "max_results": 5,
})]
```

## Outputs, tolerance and negative case

Each row of `industrial.template_matches` contains `bbox` as `[x1,y1,x2,y2]`, `score`,
`match_id`, `reference_ref`, `reference_hash` and `space="current_px"`. The summary
`industrial.template_match` contains `reference_ref`, `reference_hash`, `best_score` and
`match_count`. `best_score` covers all positions, including those below the threshold.
A match score is similarity, not the probability that the part is good.

After `roi_extract`, `bbox` is in crop coordinates. Transfer it to the source image with
the matrix `execution.run.outputs["inspection"]["data"]["spatial"]["current_to_base"]`.
The annotation candidate of type `REFERENCE_MARK` already includes this offset. After
a transform other than a shift, the candidate has no geometry. The position of the crop in
the golden image is not a position in current; take the position only from a match.

Evaluation on the real camera: crop [160:210,230:280], exact bbox
[230,160,280,210], one match score .999999642. A uniform-zero current gives
0 matches/best_score0 and `ok_empty`. The crop oracle is independent of the detector.
This is presence of a distinct photographic fragment, not a check of an assembly unit.
A missing reference gives the error `reference_missing`, a reference larger than current
gives `reference_space_mismatch`. With several similar fragments, close scores, unknown
scale/rotation or occlusion, report ambiguity or choose another recipe; do not take the
first bbox in the list.

## Verified local primary sources

`screen_selector/cv/industrial/steps/reference.py::TemplateMatchStep`,
`vision/cv_algorithms/gui_features.py::template_match`;
`tests/test_industrial_cv_reference_steps.py` — owner tests that were read.
Two cases of `test_template_presence_real_photo_crop_and_absence` were executed.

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
read the status, diagnostics and traces from `execution.run`. `completed` does not mean
PASS: this recipe has no decision step. If you add one, `decision_failed` means a failed
check and `failed` means an execution error. An invalid plan does not start: `run_plan`
raises `IndustrialPlanValidationError`.

## External primary code: scope of applicability

[OpenCV 4.10.0: modules/imgproc/src/templmatch.cpp](https://github.com/opencv/opencv/blob/4.10.0/modules/imgproc/src/templmatch.cpp)
shows an important edge case: TM_CCOEFF_NORMED for a constant template sets the
score map to 1. So a score of 1 without a texture check does not prove presence.
The code was read; before the fix the local case was actually executed on 4.9.0:
a constant 50×50 template with the value 128 on camera gave 3 misleading matches, all with
score 1. Now the industrial `TemplateMatchStep` for `ccoeff_normed` rejects an exact
spatial constant before matching: action status `user_config_error`, diagnostic code
`invalid_action_contract`. The program enforces this check regardless of the skill text.
`test_template_constant_reference_is_not_presence_evidence` was executed
(gray, BGR, constant colour, varying alpha). Separately checked were a black reference
for `ccorr_normed`/`sqdiff_normed` and a template with one differing channel value:
they pass the configuration check. Local test batch: 32 passed in 4.60s.
The upstream suite was not run; no external code/asset was copied into the package.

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
