# Measuring part geometry

## Task and inputs

Needed: a frozen frame/ROI, segmentation of the target contour, a selection rule, the
required dimensions and calibration for mm. Separate the size of a bounding shape from
the drawing size: `minAreaRect` does not measure an arbitrary part profile, and the
minimum enclosing circle is not a least-squares circle fit.

## Recipe and math

1. Segment the shape through `threshold_mask`; check the binary mask, contour boundary
   and edge clipping. `find_contours` returns the discrete points of the outermost
   contours. It keeps contours whose geometric area is between `area_min` and `area_max`
   (10 and 999999 px² by default). Holes are not returned or subtracted from the area.
2. `measure_rotated_rect` uses `cv2.minAreaRect`: center, two sides, angle and box
   corners. OpenCV decides which side is `width`, and the sides can swap when the part
   rotates. You may sort them into a long and a short side; do not treat them as the
   width and height of the drawing.
3. `measure_circle` uses `cv2.minEnclosingCircle`: radius r, diameter 2r. For profile
   area/perimeter use `measure_contour` with the same `units` and `selection_policy`. Its
   width and height belong to the axis-aligned bounding box.
4. `selection_policy=single` rejects several contours with `ambiguous_contour_selection`.
   Use `largest` only when the task justifies that choice. `all` measures every contour
   and does not choose the required part. If no contour is left, `measure_rotated_rect`
   and `measure_circle` fail with `industrial_contours_required` under any policy.
5. For a uniform scale s: L_mm=s*L_px, A_mm²=s²*A_px². With an explicit
   `world_transform` H, the step transforms the points through H with the homogeneous
   divide, then measures the geometry; a scalar scale does not describe perspective.
   If both are set, mm values use H. If neither is set, the validator rejects the mm plan
   with `missing_world_transform`.
6. To accept dimensions, add `check_tolerance` after the measuring step. `measurement`
   must be a quantity that this step produces:
   - `measure_rotated_rect`: `width`, `height`, `area`, `perimeter`, `angle`;
   - `measure_circle`: `radius`, `diameter`, `area`, `perimeter`;
   - `measure_contour`: `width`, `height`, `area`, `perimeter`.

   `units` must match the measuring step: `px` or `mm` for lengths, `px2` or `mm2` for
   `area`, always `deg` for `angle`. Save geometry, calibration revision, uncertainty and
   tolerance decisions. A method error gives run status `failed`, a size FAIL gives
   `decision_failed`.

```python
steps = [
    ("threshold_mask", {"method": "fixed", "threshold": 220}),
    ("find_contours", {"area_min": 10}),
    ("measure_rotated_rect", {"selection_policy": "single", "units": "mm"}),
]
# run_recipe(current, steps, spatial=SpatialContract(mm_per_pixel=0.25))
```

## Outputs and tolerance

Each row of `industrial.measurements` has `measurement_id` and `kind`. A rotated
rectangle adds `center_px`, `width_px`, `height_px`, `angle_deg` and `box_points_px`; a
circle adds `center_px`, `radius_px` and `diameter_px`. With a scale or H, the sizes are
also given with the `_mm` suffix. With H, a rectangle also has `angle_world_deg` and
`box_points_mm`. The angle depends on the OpenCV convention; check it against the corners
instead of carrying over the sign from someone else's example. The method outputs
geometry, not an estimate of measurement uncertainty. A scale on a photo without a
physical calibration target means only an assigned unit.

Executed synthetic oracle on a compressed camera background: a rectangle center (64,64),
sides (54,26), angle 30°, drawn through rounded boxPoints. Obtained sides
55.0714/27.2876 px, 13.76785/6.82191 mm at s=.25; angle 29.74488°. Acceptance in this
raster case: side error <=2.5 px, angle <=5°. Rasterization explains the residual; this
is not a factory product tolerance. A second 10×10 island causes
`ambiguous_contour_selection`, run `failed`.
For a different resolution/edge quality, determine the error budget again.

## Verified local primary sources

`screen_selector/cv/industrial/steps/metrology.py::MeasureRotatedRectStep`,
`MeasureCircleStep`, `_measure_rotated_rect`, `_measure_circle`;
`screen_selector/cv/industrial/steps/methods.py::CheckToleranceStep` and the tests in
`tests/test_industrial_cv_advanced_metrology.py` were read. Both cases of
`test_dimensional_inspection_rotated_rect_and_ambiguity` were run.

## Executable example of assembling a local plan

The function below is defined in the example and is not a Screph helper API. `steps` is
passed as the list of pairs from the recipe above. The owner validates the contract,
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

Read the data from `execution.run.outputs["inspection"]["data"]["industrial"]`;
read the run status, diagnostics and trace together with it. `completed` does not
automatically mean PASS of all checks; distinguish `decision_failed` from a method error.

## External primary code: scope of applicability

[OpenCV 4.10.0: modules/imgproc/src/shapedescr.cpp](https://github.com/opencv/opencv/blob/4.10.0/modules/imgproc/src/shapedescr.cpp)
contains contourArea and minEnclosingCircle: geometric area and the enclosing circle
differ from mask pixel area and a least-squares circle fit.
The primary 4.10.0 code was read; local raster measurements on 4.9.0.
The rotated rectangle was verified by the current owner minAreaRect call and an
independent authored geometry oracle; this is not full upstream qualification.

## Common contract and limits

The input is a frozen contiguous `uint8 H×W×3` BGR frame, its content hash, source
identity/revision, ROI in `image_px` and parameters set before the holdout run. The math
refers to the current raster `current_px`; the ROI origin must not be lost when
transferring coordinates into the source image. Mask rectangles are given as half-open
intervals; contour geometry and the number of occupied pixels do not coincide at the
boundary. Store transforms and units explicitly.

Low-level kernels belong to `vision/`; the measuring steps, industrial plan, binding,
trace, decision and evidence to `screen_selector/cv/industrial/`. The canonical annotation is changed by
Selector through the current revision-checked candidate apply. The skill prepares a
verifiable recipe and an explanation, it does not create a new tool, equipment, rights,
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
