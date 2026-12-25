# Stereo scale and camera/IMU time

These are rules for checking input/result and preparing a future backend. The
current UAV monocular VO remains `unit_step_unscaled`. Screph can calibrate a stereo
pair and check a camera–IMU calibration, but this does not add a stereo depth or VIO
provider. Reading the skill does not add one either; look for availability in the
owner descriptor/SDK.

## Disparity → depth

Before converting, record calibration/image size, rectification revision,
left/right order, axes, baseline units, principal points, disparity encoding and
invalid mask. For a rectified pair with the same f, `d=x_left-x_right`,
`doffs=cx_right-cx_left`:

`Z = f * baseline / (d + doffs)`.

`f` and `d` are in px, Z has the units of baseline. The formula `fB/d` is
admissible only with zero doffs in this convention; for another contract use its
Q. The Screph stereo calibration result contains `baseline_mm` and a
`rectification` with `Q` and `disparity_axis`. It is rectified with zero doffs; when
the axis is `y`, disparity is the difference of the vertical coordinates.

For [Middlebury 2014](https://vision.middlebury.edu/stereo/data/scenes2014/)
baseline is in mm, PFM disparity in px, doffs is stated explicitly. Its vmin/vmax
serve GT visualization, not tuning the algorithm on holdout. The archives are not
included.

[OpenCV 4.10 reprojectImageTo3D](https://docs.opencv.org/4.10.0/d9/d0c/group__calib3d.html)
requires converting the fixed-point output of StereoBM/SGBM from 16× to float
pixels; this is not a rule for any int16 depth. The missing-value Z=10000 in the
special mode is a sentinel, not a measured range. Carry invalidity over before
projection; check a finite denominator, positive Z, a reasonable range and
overlap. Do not classify invalid depth as free space.

Downscaling the image changes f, cx/cy, disparity and ROI geometry. Update them
together through the owner, rather than changing only K. A confidence/disparity
threshold does not replace left-right consistency, an occlusion mask and a check
against independent depth truth. Account separately for the growth of uncertainty
at small disparity.

## Time calibration

1. For camera/IMU, state clock_id, units, acquisition timestamp and its meaning
   relative to exposure. Receipt/ROS bag time does not replace it.
2. Write `t_imu = t_camera + delta` or another **explicit** convention. Screph
   calibration uses this one, in seconds; the field is `timeshift_cam_imu_seconds`.
   [Kalibr IccSensors, master](https://github.com/ethz-asl/kalibr/blob/master/aslam_offline_calibration/kalibr/python/kalibr_imu_camera_calibration/IccSensors.py)
   uses this sign; a constant delta does not fix drift, burst timestamps or
   rolling-shutter row timing. A cross-correlation prior is not independent truth.
3. Check monotonicity, duplicates, gaps and the actual coverage of the IMU
   interval before propagation. The Screph camera–IMU check rejects timestamps that
   do not increase and camera poses outside the IMU recording; it does not look for
   gaps inside the recording. Interpolation between two samples differs from
   extrapolation.
   [OpenVINS v2.7 Propagator](https://github.com/rpng/open_vins/blob/v2.7/ov_msckf/src/state/Propagator.cpp)
   contains endpoint interpolation and a separate extension branch for when
   readings are lacking. Do not carry such a fallback over as measured coverage.
   If the selected owner does not explicitly permit and describe extrapolation,
   leave gap/invalid in the report.
4. When clocks/source are reset, start a new segment; do not join the old pose and
   the new origin. The camera↔IMU extrinsic has its own direction and lever arm;
   camera translation is not equal to body translation during rotation.

[Kalibr calibration workflow](https://github.com/ethz-asl/kalibr/wiki/camera-imu-calibration)
requires suitable excitation of the axes and low timestamp jitter. The author's
frequency recommendations do not guarantee the quality of another rig. Before
VIO, calibration, noise/bias and validation on a separate record are needed.
Neither Kalibr nor OpenVINS is built in or was run here. Screph can prepare a Kalibr
input package, start an installed Kalibr chosen by the operator and import its
result. An imported result stays unqualified until it passes the check on an
independent recording. Kalibr master was read on 2026-10-04 without a pin.

Bias initialization also requires verified preconditions. In the
[MSCKF_VIO master](https://github.com/KumarRobotics/msckf_vio/blob/master/src/msckf_vio.cpp)
that was read, the mean gyro/gravity is computed after accumulating 200 IMU
samples; this branch has no stationarity check. The number of samples does not
prove it. The backend is not transferred; a new owner needs explicit
initialization conditions, a motion check, reset and independent evaluation, not
a copied constant.

Checked locally: the current monocular owner, its refusals/gap, and the
conversion of a given disparity through the installed OpenCV 4.9.0. This is not a
check of stereo matching, IMU fusion, real flight or hardware control.
