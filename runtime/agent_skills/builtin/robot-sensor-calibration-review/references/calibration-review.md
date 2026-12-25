# Frame, time and calibration review

## Input conditions

Record the source/sensor IDs, stream ID, pixel/encoded digest, frame ordinal,
timestamp_ns and clock domain, size/ROI/crop/resize, calibration ID/version/digest,
transform snapshot digest, source/target frame names and validity interval.
The `frame_id` of a coordinate system differs from the ordinal of a frame. The text "calibrated"
and an arbitrary artifact ref do not by themselves confirm these conditions.

`screen_selector/cv/ground_robotics/adapters/live_context.py` rejects a context without
declared clock domains or with an empty, `unknown`, `missing` or `invalid` calibration
status. It does not check transform edges. The action
`cv.ground_robotics.validate_transform_contract` in
`screen_selector/cv/ground_robotics/agent_provider.py` reports the edges that the passed
contract lists as missing or stale. Both validate only declared values: they do not measure
synchronization, check physical calibration or access ROS. The
`SCREPH_GROUND_ROBOTICS_ENABLE_DEV_WORKSPACE` flag does not qualify a working robotics backend.

## Mathematical recipe

1. Declare the optical convention explicitly: +x right, +y down, +z forward.
   For another sensor frame require an explicit transform; do not permute axes
   by habit. Converting image pixels into metres requires intrinsics and depth scale.
   The body convention +x forward, +y left, +z up needs explicit extrinsics;
   map may be corrected in jumps, odom is continuous but drifts.
   Frame names do not confirm accuracy or the presence of a TF edge.
2. In the minimal rectified pinhole case `K=[[fx,0,cx],[0,fy,cy],[0,0,1]]`:
   `z=raw_depth*scale_m_per_unit`, `x=(u-cx)*z/fx`, `y=(v-cy)*z/fy`.
   Zeros/nonfinite depth are an unknown mask, not the point (0,0,0) and not free space.
   Raw distorted images require a distortion model and a separate check;
   RGB/depth alignment does not arise from equal resolution.
3. Intrinsics correspond to the exact source grid. On crop/resize, adjust the
   principal point and focal lengths by an explicit affine mapping of the grid. With
   pixel-centre resize `u'=s*(u+0.5)-0.5`: `fx'=s*fx`,
   `cx'=s*(cx+0.5)-0.5`. For a crop before the resize, first subtract the crop
   offset from `cx` and `cy`. Use the pixel-centre convention of the actual
   preprocessing; do not substitute a plain `s*cx` without checking it.
   In CameraInfo check the calibration resolution, `K[0]==0` (uncalibrated),
   ROI in unbinned coordinates and `binning=0`, equivalent to 1. Header stamp is the
   acquisition time, header frame the optical frame. In general `K'=A@K` follows
   from an explicit image affine mapping `A`; this formula alone does not fill in the
   other CameraInfo fields.
4. For column points define `T_target_source`, then
   `p_target=R_target_source*p_source+t_target_source`.
   Composition `T_C_A=T_C_B @ T_B_A`; the inverse is `R.T`, `-R.T @ t`.
   Check finite 4×4, bottom row (0,0,0,1), `R.T@R=I`, `det(R)=+1`.
   Reject reflection, scale in rotation and mm translation with m points.
5. Compare timestamps only in one confirmed clock domain, or after an
   owner-verified clock conversion with a known error. Check pair delta,
   transform/calibration validity at the moment of the frame, gap and reorder. Frame indices
   and time.time() do not replace acquisition time. Static extrinsic and dynamic TF
   have different validity rules; do not assign one latest TF to all frames.

[calibration_math.py.txt](calibration_math.py.txt) is our own bounded offline example
for rectified depth, a rigid transform in metres and a same-clock pair check. It
uses the available NumPy, does not load data and does not check their hashes.
For unknown depth, `backproject_rectified_depth` returns NaN points and a `valid` mask.
Pass only `points[valid]` to `transform_points_m`: it rejects non-finite points.
The agent must separately keep source/time/calibration provenance.
The helpers are not a registered CV API and are not run by reading the skill.

## Output, uncertainty and check

Report which pairs are admissible, the transform direction and units, the current calibration
and transform identity, the mask of unknown depth and specific issue codes.
Without a scale the result remains non-metric. With a stale/missing TF
do not publish world points or substitute an identity matrix; request from the owner
a transform that is valid at the frame time.
A CV preview, an accepted semantic annotation and a saved publication are different events.

Independent synthetic oracles: point (1,0,2) through yaw 90° and translation (2,3,4)
must become (2,4,6); the inverse returns the source point. Depth 1000 with scale .001
at the principal point means z=1 m; depth=0 remains unknown. A boundary time delta
equal to the budget is admitted, the next ns is rejected, a foreign clock is rejected.
These checks of mathematics are not a calibration of a real camera.

## Primary sources

- [REP-103, revision 11ca24a](https://github.com/ros-infrastructure/rep/blob/11ca24a41f31480dfb9562ba99f2a5b93d3ebda5/rep-0103.rst):
  SI, body/optical axes; [REP-105 of the same revision](https://github.com/ros-infrastructure/rep/blob/11ca24a41f31480dfb9562ba99f2a5b93d3ebda5/rep-0105.rst):
  the difference between map and odom.
- [CameraInfo.msg, common_interfaces 5.3.0](https://github.com/ros2/common_interfaces/blob/5.3.0/sensor_msgs/msg/CameraInfo.msg):
  acquisition stamp, optical frame, calibration resolution, K, ROI/binning.

The primary source was read; no ROS transport/calibrator was run. The NumPy example
and formulas are our own offline recipe, not an inclusion of upstream code or an SDK.
