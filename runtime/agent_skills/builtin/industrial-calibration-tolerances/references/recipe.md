# Scale, coordinates and tolerances

## Task and inputs

Needed: a known physical target, image/ROI, calibrated camera geometry, calibration
identity/revision, residual/error budget, nominal, tolerance_minus, tolerance_plus and a
specific measurement. Assigning mm_per_pixel without a physical reference is unit
conversion, not metrological calibration. Do not derive mm from a part name, monitor DPI
or an ordinary photograph.

## Math and recipe

1. For a flat frontal reference of length L_ref mm between points at a distance of
   d_ref px: s=L_ref/d_ref. Check several independent distances over the field; a single
   scale is wrong under perspective/distortion.
2. Save `SpatialContract(mm_per_pixel=s)` or an invertible finite 3×3
   `world_transform=H`; if both are set, mm measurements use H. The contract rejects a
   non-positive scale and a non-invertible H. H maps source image pixels to mm: the
   runtime adds the ROI offset before applying it.
   For perspective q=H*[x,y,1]^T, (X,Y)=(q0/q2,q1/q2). Measure the world distance after
   the transform. A resize step invalidates the scalar scale of the plan, and the
   validator then reports `missing_world_transform`; H remains usable.
3. Typical uncertainty for L=s*d: u_L≈sqrt((d*u_s)²+(s*u_d)²) with independent sources.
   This formula is a domain error budget. The runtime does not issue certified
   uncertainty and does not apply an automatic guard band.
4. `check_tolerance` reads the typed values of the connected measurement step, not the
   accumulated `industrial.measurements` list. It takes the quantity named in
   `measurement` and requires its unit to equal `units`. The quantity must be one that
   the step produces: `measure_circle` gives `diameter`, `radius`, `area` and
   `perimeter`; `measure_distance` gives `distance`. Lengths use `px` or `mm`, `area`
   uses `px2` or `mm2`, `angle` uses `deg`.
5. Asymmetric inclusive interval:
   lower=nominal-tolerance_minus, upper=nominal+tolerance_plus;
   PASS when lower<=value<=upper. tolerance is finite and nonnegative.
6. A result right at the boundary with u_L comparable to the tolerance requires an
   uncertainty rule agreed in advance. The runtime nominal interval must not be presented
   as statistical proof of conformity.

```python
steps = [
    ("threshold_mask", {"method": "fixed", "threshold": 220}),
    ("find_contours", {"area_min": 100}),
    ("measure_circle", {"units": "mm", "selection_policy": "single"}),
    ("check_tolerance", {"measurement": "diameter", "units": "mm",
                         "nominal": 10, "tolerance_minus": .2, "tolerance_plus": .3}),
]
# run_recipe(current, steps, spatial=SpatialContract(mm_per_pixel=.25))
```

## Outputs and verification

Store measurements and decisions with measurement_id, value, units, nominal,
lower/upper_bound, delta, passed/status. `check_tolerance` returns method status `ok` on
FAIL too; the run gets `decision_failed`. Without a scale, an mm plan is rejected by the
validator with `missing_world_transform`. A missing quantity
(`industrial_measurement_required`) or a unit mismatch
(`industrial_measurement_unit_mismatch`) is a contract failure with run status `failed`,
not a defect of the part.

Synthetic circle r=20 px on the range-compressed camera, assigned s=.25: measured
diameter=10.000049591 mm (enclosing-circle epsilon), oracle 10 mm, raster evaluation
tolerance abs=.1 mm. Nominal 10, interval [9.8, 10.3]: PASS; nominal 12, interval
[11.8, 12.3]: FAIL. A separate missing-scale plan is rejected.
The check confirms the conversion/decision on a controlled construction; it does not
measure lens calibration, traceability or gauge repeatability/reproducibility.

## Verified local primary sources

`screen_selector/cv/industrial/domain/coordinates.py::SpatialContract`,
`steps/methods.py::CheckToleranceStep`, `_resolve_current_to_world`,
`steps/metrology.py::MeasureCircleStep`;
`tests/test_industrial_cv_advanced_metrology.py` and
`tests/test_industrial_cv_components_distance.py` are the owner tests that were read.
`test_calibrated_circle_tolerance_photo_derived` (2 cases) and
`test_calibration_missing_scale_rejects_mm_plan` were run.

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

[OpenCV 4.10.0: samples/python/calibrate.py](https://github.com/opencv/opencv/blob/4.10.0/samples/python/calibrate.py)
builds object coordinates from inner corners and square_size, refines corners through
cornerSubPix, calls calibrateCamera and undistort. This is the route for estimating
intrinsics/distortion, which is needed before metrology when lens distortion is
noticeable. square_size sets the world unit; a wrong interpretation of outer corners or
of the reference unit gives a wrong size.
The primary example was read, it was not executed here on a calibration acquisition.
Scale conversion and tolerance were verified on OpenCV 4.9.0, while camera calibration,
undistortion residual, reprojected corners and a calibration dataset are not qualified.
Merely saving a SpatialContract does not execute calibrateCamera.

In an Industrial plan, lens correction is the `camera_undistort` step; its `recipe_json`
is an exact recipe from the camera library. Its mapping is nonlinear, so neither the
scalar scale nor `world_transform` of the plan works after it. For mm, use
`calibrated_plane_measure` with an exact plane calibration. It gives a distance or the
area and perimeter of contours, not a diameter.

## Primary code of the geometric measurement

[OpenCV 4.10.0: modules/imgproc/src/shapedescr.cpp](https://github.com/opencv/opencv/blob/4.10.0/modules/imgproc/src/shapedescr.cpp)
makes it possible to check the enclosing-circle semantics and the small epsilon addition
to the radius. This code was read; our own runtime test on 4.9.0 got 10.000049591 mm
instead of 10 mm with assigned s=.25. Calibration acquisition and physical accuracy are
not derived from this residual.

## Common contract and limits

The input is a frozen contiguous `uint8 H×W×3` BGR frame, its content hash, source
identity/revision, ROI in `image_px` and parameters set before the holdout run. The math
refers to the current raster `current_px`; the ROI origin must not be lost when
transferring coordinates into the source image. Mask rectangles are given as half-open
intervals; contour geometry and the number of occupied pixels do not coincide at the
boundary. Store transforms and units explicitly.

Low-level kernels belong to `vision/`; the industrial plan, binding, trace, decision and
evidence to `screen_selector/cv/industrial/`. The canonical annotation is changed by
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
