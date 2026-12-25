# Counting separate components

## Task and inputs

For high-contrast separate parts on a known background, build a binary mask,
filter components by area, and return the count and geometry. Required: ROI,
foreground polarity, area range, minimum gap and the expected range of the
number of parts. With overlap, glare and touching, a component is not a physical part.
Before thresholding, define what counts as one part: whether it must be a single region,
whether it may have holes, and how repeated parts are counted.

## Recipe and mathematics

1. Freeze the source frame. If an ROI is used, set `action.roi` to
   `{"space": "image_px", "x": ..., "y": ..., "width": ..., "height": ...}` and make
   `("roi_extract", {"source": "action.roi"})` the first step. The plan is rejected if
   `action.roi` is set without this step. Save the resulting `industrial.bindings`.
   Do not count a part cut by the ROI edge as a whole part.
2. `threshold_mask`: `method` is `fixed`, or `otsu` after assessing the histogram.
   Pixels brighter than the threshold become foreground; for dark parts on a light
   background set `invert=True`. Check the polarity separately. On the control
   construction below, fixed 220 separates white shapes from a 0..80 background; this
   threshold does not transfer to real batches.
3. `connected_components`: binary mask 0/255, `connectivity` 8 (4 is also allowed), area
   `area_min <= A <= area_max`. A is the number of pixels, not `contourArea`.
4. N is the number of rows in `industrial.components`: labels accepted by area, without
   the background. Check their centroids and bboxes. `industrial.component_evidence`
   describes every label, including rejected ones: `accepted`, `reject_reasons` and
   `touches_border`. The last field marks components at the edge of the current raster,
   that is, of the ROI after cropping; they are not rejected automatically.
   Save `component_evidence_links` (`component_id`→`evidence_id`) together with
   `component_evidence_context`, the mask and the recipe identity.
5. If opening or closing is needed, add `morphology` with `operation` `open` or `close`
   before `connected_components`. First show the effect on the minimum gap:
   opening may remove a small part, closing may merge neighbours. Watershed
   or learned instance segmentation is a separate verifiable workflow, not
   an implicit correction of the count.

```python
steps = [
    ("threshold_mask", {"method": "fixed", "threshold": 220}),
    ("connected_components", {"connectivity": 8, "area_min": 100, "area_max": 1000}),
]
```

## Outputs, tolerance and negative case

Each row of `industrial.components` contains `component_id`, `label`, bbox
`{x,y,width,height}`, centroid, `area_px2` and `space=current_px`. With the function
below, save also:

- from `execution.run.outputs["inspection"]["metrics"]`: `accepted_count`,
  `rejected_count` and `input_foreground_pixels`, each with the prefix
  `connected_components.industrial.connected_components.`;
- the mask of accepted components:
  `execution.evidence_materials["inspection"]["component_mask"]`;
- the recipe: `execution.run.execution_recipes["inspection"]`. Its hash is also in
  `component_evidence_context` as `execution_recipe_hash`.

The step does not compare N with the expected range and makes no decision on physical
completeness: compare N yourself. If no component is accepted, `components` is empty and
the run status is still `completed`.

Executed oracle, slices in `[rows, columns]` order: crop camera [160:288,160:288],
background floor(80*I/255), three white rectangles [12:28,12:32], [12:28,52:72],
[68:84,22:42]. Obtained 3 components, 960 px² and exact bbox origins. A bridge
[19:21,32:52] gives 2 components and 1000 px² with the same three authored parts. This is
a deliberate negative example: the component count is correct, the part count is wrong.
It says nothing about production accuracy.
A wrong/non-binary mask, a lost ROI, touching/occlusion and a count that depends
on a small change of the threshold require refusal or a new workflow.

## Verified local primary sources

`screen_selector/cv/industrial/steps/primitives.py::ConnectedComponentsStep`,
`vision/cv_algorithms/components.py` (labels, evidence and area) and the tests in
`tests/test_industrial_cv_components_distance.py` were read. Both cases of
`test_part_counting_photo_derived_oracle_and_touching_failure` were run.

## Executable example of building a local plan

The function below is defined in the example and is not a Screph helper API. `steps`
is passed as a list of pairs from the recipe above, `roi` as the `action.roi` from step 1.
`IndustrialCvPlanRunner` validates the plan, compiles it and executes the registered
industrial operations.

```python
from screen_selector.cv.industrial.domain.actions import IndustrialAction, IndustrialActionStep
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.domain.coordinates import SpatialContract
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner

def run_recipe(current, steps, *, golden=None, spatial=None, roi=None):
    plan = IndustrialCvPlan(
        plan_id="inspection-evaluation", spatial=spatial or SpatialContract(),
        actions=(IndustrialAction(
            action_id="inspection", action_type=steps[-1][0], source_ref="current",
            roi=roi or {},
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
read the run status, diagnostics and trace along with it. `completed` does not
automatically mean PASS of all checks; distinguish `decision_failed` from a method error.

## External primary code: scope of applicability

[scikit-image v0.25.2: coins segmentation](https://github.com/scikit-image/scikit-image/blob/v0.25.2/doc/examples/applications/plot_coins_segmentation.py)
shows a non-uniform background, limitations of threshold/Canny and Sobel+markers+watershed.
The numbers 30/150 belong to the specific coins example; do not carry them into an
industrial recipe. [Watershed v0.25.2](https://github.com/scikit-image/scikit-image/blob/v0.25.2/doc/examples/segmentation/plot_watershed.py)
demonstrates separating two synthetic overlapping discs by distance transform
and markers. This is an idea for a separate workflow for touching parts, not a Screph operation
qualified here and not an industrial dataset. The primary code was read;
these upstream examples were not executed. The `connected_components` step of Screph
was verified locally against the exact oracle above.

## Common contract and boundaries

The input is a frozen contiguous `uint8 H×W×3` BGR frame, its content hash,
source identity/revision, ROI in `image_px` and parameters set before the holdout run.
The mathematics applies to the current raster `current_px`; the ROI origin must not be
lost when transferring coordinates into the source image:
`component_evidence_context.current_to_canonical_matrix` holds this transform. Mask rectangles are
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
