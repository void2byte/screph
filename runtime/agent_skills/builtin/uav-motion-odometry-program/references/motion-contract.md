# Source → camera motion → report

## Exact input and existing executor

The current Code scope provides API/environment resources and an owner-issued
source/recipe. Check them before running and before accepting the result:
project/source revisions, frozen source digest, provider and implementation
provenance, parameters and calibration_ref. A changed profile does not switch an
already captured runtime. Missing resources require new owner input; do not
install a same-named SDK from PyPI and do not guess Python.

In the source runtime the CV owner provides
`build_temporal_provider_registry("uav")` from
`screen_selector.cv.providers.composition`, a resolver and `TemporalRunService`.
The supplied SDK/document must explicitly permit this route. If it is not
available in the selected environment, the program reads existing typed owner
results or reports unavailable; a Python module name does not prove it is shipped.

Monocular VO processor ID:
`uav_calibrated_monocular_visual_odometry_opencv`.
Image stabilization ID: `uav_sparse_stabilization_opencv`.
Both keep state between frames. A linear frame pipeline authored in the project
does not become VO or a tracker. Take the descriptor, capability plan, scope,
direction, gap policy and budget from your own run.

The gap policy decides what happens to the state when a frame is missing:

- `reset` clears the state; the next frame starts a new segment;
- `fail` stops the run;
- `explicit_gap` records the gap but keeps the state: the next frame is compared
  with the last frame before the gap.

Set the policy explicitly. `TemporalRunSpec` defaults to `explicit_gap`, while the
provider default is `reset`.

Inputs: owner-created `TemporalInputSnapshot`/`SourceFrameRef`, Capture reader,
`TemporalReadSpec` and `TemporalRunSpec`. Supply BGR or gray uint8 frames. Another
bit depth is not rejected: every frame is stretched to 0–255 by its own minimum and
maximum, so brightness may change between frames. VO calibration parameters are
checked before the first frame, and the frame size is checked on every frame.

Path/playhead/file sorting order do not replace asset/revision/ordinal/PTS
identity. Timeline placement is separate from source identity. A user ROI/resize
requires recalculated calibration for valid geometry; do not pass the full-frame K
to a cropped image. `processing_scale` also resizes the frame before VO: with a
full-size calibration keep it at 1.0, otherwise the run stops on the first frame.

A real fragment of the composition; `run_spec`, reader/read_spec/result_store and
token are already created by the current owner under the supplied contract:

```python
from screen_selector.cv.providers.composition import build_temporal_provider_registry
from screen_selector.cv.temporal.processor_resolver import resolve_temporal_processor
from screen_selector.cv.temporal.service import TemporalRunService

resolved = resolve_temporal_processor(
    provider_id=run_spec.processor_id,
    execution_definition=dict(run_spec.execution_definition),
    compiled_plan_digest=run_spec.compiled_plan_digest,
    provider_registry=build_temporal_provider_registry("uav"),
    scope=run_spec.scope, params=dict(run_spec.params),
    gap_policy=run_spec.gap_policy, direction=run_spec.direction,
    capability_plan=dict(run_spec.capability_plan),
)
outcome = TemporalRunService(result_store).execute(
    run_spec=run_spec, reader=reader, read_spec=read_spec,
    processor=resolved.processor, cancellation=token,
)
```

This is a fragment of the existing owner composition, not a standalone loader of
an arbitrary folder. It does not publish a new project, does not issue source
consent and does not replace the checks for Stop and for a changed context. The
terminal outcome and the saved publication are checked separately. Re-execution
needs a fresh processor state.

## Calibration and order of monocular VO

`normalize_monocular_visual_odometry_params` accepts the calibration in two forms:

- **Separate values.** `calibration_width`, `calibration_height`, `fx`, `fy` must be
  positive; the principal point `cx,cy` must lie inside this image. Always pass
  `cx` and `cy`: they default to 0, and the check accepts this image corner.
  `k1,k2,p1,p2,k3` default to zero: this is a model of no distortion, not proof of a
  measured camera.
- **Camera profile.** `camera_profile` is an exact calibration profile with the model
  `pinhole_brown5` or `opencv_fisheye4`. It overrides the separate values. It
  requires `calibration_sources`, a list of `asset_id` and `asset_revision_id`
  pairs; a frame from any other source stops the run.

The exact size of every frame must match the calibration dimensions.
The identity is computed by `monocular_visual_odometry_calibration_ref(params)`. It
starts with `inline_calibration_sha256:` for separate values and with
`camera_profile_sha256:` for a profile.

Current algorithm: GFTT → pyramidal LK with forward/backward filtering →
undistortPoints → essential matrix RANSAC → recoverPose/cheirality →
inlier and rotation-compensated parallax bounds → accumulation of the inverse
relative pose in the segment origin. The parameters `max_lk_error`,
`max_fb_error`, `min_tracks`, `min_inliers`, `min_inlier_ratio`,
`essential_threshold_px` and `min_parallax_degrees` are fixed before the
independent check. Values from the synthetic benchmark are not universal camera
thresholds.

In the current owner `undistortPoints(..., P=K)`, or its `cv2.fisheye` version for
`opencv_fisheye4`, keeps pixel coordinates; `findEssentialMat` and `recoverPose`
receive this same K, the threshold is in px.
Do not mix this with normalized coordinates/K=identity from another example.
One call to `recoverPose` does not confirm observability of translation: the
returned count/mask and additional owner gates are needed. Pure rotation and
small translation parallax are a risk of geometric degeneracy; this is an
inference, not a promise of automatic refusal by OpenCV.

The first frame publishes `state="warmup"` and the origin pose. Even
`pose.valid=True` in warmup does not confirm measured inter-frame motion. An
invalid observation restarts the segment origin at the current frame, and its pose
matrix is the identity: do not read it as "no motion". After a gap the start is also
new under the `reset` policy. Under `explicit_gap` it is not, so look for gaps in the
run issues. Keep the target origin ref and do not join different segments with one
line.

## Typed result and units

Monocular observation `output_kind="camera_pose_se3"`, payload schema
`screph.monocular_visual_odometry_observation.v1`. The nested `camera_pose`
is parsed by the owner's `CameraPoseSE3.from_data` from
`screen_selector.cv.temporal.pose`:

- `direction="current_camera_to_origin_camera"`;
- source `camera_frame`, target `vo_origin_frame`;
- 4×4 finite rigid transform; matrix multiplies homogeneous column vectors;
- `translation_unit="unit_step"`, `scale_status="unit_step_unscaled"`;
- `rotation_unit="rad"`;
- `residual`: the median algebraic epipolar error in normalized camera coordinates.
  It has no unit; do not label it px;
- exact source/target frame refs and calibration_ref.

`recoverPose` gives only the direction of translation. Each accepted relative
translation is normalized; accumulated unit steps are not even a proven single
scale of the whole trajectory. Do not label them m, m/s, GPS or body pose.
`camera_pose_sample` is a plan view: X uses matrix[0,3], Y uses
matrix[2,3], that is, the camera's X/Z axes. It is not a ground map. The provider
schema is frame-aligned, clock `timeline_frame`; keep PTS/source clocks
separately. Do not compute speed from the timeline index without a confirmed time
contract.

Stabilization publishes `uav_stabilization_transform` and an image trajectory in
px: `raw_path_transform` is origin frame→current frame; `correction_transform` is
separate and maps the current frame→stabilized frame.
Do not mix its 3×3 image transform with the 4×4 camera pose or the VO
interpretation.

A permitted report contains schema/units/refs, state, inlier/sample counts,
residual/parallax, calibration and coverage. There is no interpolation of missing
observations presented as measurement.

VO refuses in two ways:

- an `invalid` observation with `issue.code`; the run continues. The codes are
  `insufficient_tracks`, `essential_matrix_unavailable`, `pose_recovery_failed`,
  `insufficient_pose_inliers`, `translation_direction_unavailable`,
  `insufficient_translation_parallax` and `singular_relative_pose`;
- the run issue `method_execution_failed` when the frame size or source does not
  match the calibration. The run stops with the status `partial` or `failed`.

Do not replace either refusal with a successful identity pose or zero speed.

## Verification and the current limit

Independent rotation oracle: geodesic error between rotations, rad;
keep valid coverage and failures, not only the mean over successful frames.
A translation metric requires a separate explicit scale/GT protocol; a rotation
score does not prove metric localization. Do not fit the fixed recipe to withheld
GT.

Local owner sources: `temporal/processors/visual_odometry.py`,
`temporal/pose.py`, `uav/temporal_provider.py`, `temporal/processors/uav_stabilization.py`
in `screen_selector/cv`. Existing checks: `tests/test_uav_cv_visual_odometry.py`
covers parameters, states and refusals, partly with substituted OpenCV results;
`tests/test_cv_quality_40c_visual_odometry.py` runs the provider and measures its
rotation error on a synthetic pinhole corpus. They do not qualify a real flight, an
author model, hardware/control or packaged runtime.

Saved replay currently uses the default temporal registry, which does not contain
UAV VO and stabilization. A replay program can still be prepared from such a run, but
its execution stops with `Unknown temporal provider`. Do not promise this route from
one successful UAV owner run or from a prepared program: report the provider as
unavailable and do not register a replacement in the program.

## Pinned primary sources

The OpenCV **4.10.0** and sensor_msgs **5.3.0** editions were read; the executed
local library is OpenCV **4.9.0**, these are different pieces of evidence.

- [calib3d.hpp: decomposeEssentialMat/recoverPose](https://github.com/opencv/opencv/blob/4.10.0/modules/calib3d/include/opencv2/calib3d.hpp)
  documents unit-length t without scale and an input/output inlier mask with
  cheirality. The direction of the relative R,t does not replace the owner pose.
- [five-point.cpp](https://github.com/opencv/opencv/blob/4.10.0/modules/calib3d/src/five-point.cpp)
  chooses the hypothesis by countNonZero of four masks. Even with zero counts the
  branch returns R,t: a support check is mandatory. Header Bo Li, BSD-3-Clause.
- [lk_track.py](https://github.com/opencv/opencv/blob/4.10.0/samples/python/lk_track.py)
  shows FB tracking but ignores both LK statuses and the success of the frame
  read. This is a tutorial example; the current sparse owner adds the checks.
- [ptsetreg.cpp: estimateAffinePartial2D](https://github.com/opencv/opencv/blob/4.10.0/modules/calib3d/src/ptsetreg.cpp)
  defines the partial-affine RANSAC primitive of stabilization; the gates and
  smoothing remain local owner policy.
- [CameraInfo.msg](https://github.com/ros2/common_interfaces/blob/5.3.0/sensor_msgs/msg/CameraInfo.msg)
  links the acquisition stamp, optical frame, calibration size and K;
  K[0]=0 means an uncalibrated camera. This is external semantics, not an
  implemented ROS adapter and not permission to read a sensor topic.

Licences of the specific editions:
[OpenCV root Apache-2.0](https://github.com/opencv/opencv/blob/4.10.0/LICENSE),
BSD headers calib3d.hpp/ptsetreg.cpp and five-point.cpp,
[sensor_msgs Apache-2.0](https://github.com/ros2/common_interfaces/blob/5.3.0/sensor_msgs/package.xml).
The recipe is original; external texts, code, models and data are not copied into
the package.
