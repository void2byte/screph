# Pixel inter-frame motion

## Input and evidence

Take two frozen BGR `uint8` images of the same size. For each frame record the
source ID and revision, ordinal, SHA-256 of the encoded file and of the decoded
pixels, ROI transform, size, and timestamp with its clock domain.

A pair with unknown order or clock allows only spatial matching, not velocity.
Do not mix different cameras, intrinsics or resize settings. Do not pass other
dtypes: the functions below stretch each such frame to 0–255 separately, which
changes the brightness between frames.

## Available local layer

`vision.cv_algorithms.sparse_motion` has `SparseTrackParams`,
`sparse_tracks_lk(previous, current, params)`, `GlobalMotionParams` and
`estimate_global_motion_2d(tracks, params)`. They return `FeatureTrackSet2D` and
`FrameTransform2D` from `screen_selector.cv.artifacts_2d`.

These Python functions are a low-level layer, not application tools or CV step
names. The registered operation that uses them is the temporal provider
`uav_sparse_stabilization_opencv`, available in General and UAV. It also smooths
the path; the transform described here is its `interframe_transform` field.
Through Agent, check that the operation is registered and read its contract before
use. Reading this reference does not run anything.

1. Limit the comparison to a static part of the scene. `sparse_tracks_lk` has no
   mask parameter: crop an ROI of the same size from both frames and save its
   mapping into source pixels. Pass the frame identities in `source_frame_ref` and
   `target_frame_ref`; the functions store them but do not compare them.
2. Detect features with `goodFeaturesToTrack`. Choose `quality_level`,
   `min_distance`, `block_size` and `max_corners` by the texture and check them on
   an independent frame, not on the one picture where they worked.
3. Run pyramidal LK forward and backward with `window_size`, `pyramid_levels`,
   `criteria_iterations` and `criteria_epsilon`. The function rejects a track with
   an unsuccessful status in either direction, nonfinite coordinates, a target
   outside the frame, `lk_error > max_lk_error` or `fb_error > max_fb_error`.
   The FB error is the norm `p_back - p_source` in pixels. The LK error is not a
   probability of accuracy.
4. RANSAC `estimateAffinePartial2D` builds a similarity, not an arbitrary homography.
   The function checks the minimum number of tracks and inliers, inlier ratio, scale,
   rotation and overlap. It reports the median inlier residual and track `coverage`
   but sets no limit for them: define these limits and check them yourself.
   Save the rejected tracks and the issue code, not only the accepted arrows.
5. The result has `direction='source_to_target'` and acts on column vectors:
   `p_target = M @ [x_source, y_source, 1]`. The matrix is stored row-major.
   For ROIs with offsets `o_s` and `o_t` the full-frame mapping is
   `Translate(o_t) @ M_roi @ Translate(-o_s)`; include any resize as an explicit scale.
6. Verify predicted positions on independent points not used by the fit.

## Output and refusals

Save the typed tracks and transform, frame refs and spaces, sample and inlier counts,
`inlier_ratio`, `coverage`, overlap, median inlier residual, matrix, `valid` and
implementation provenance. Save both parameter sets separately: the provenance of
the transform does not contain all limits.

A refused result has `valid=false`, an identity matrix and no residual. Do not treat
that matrix as successful stabilization. `warp_with_forward_transform` rejects such
a result, but `warp_with_forward_matrix` receives only a matrix, so check `valid` first.

Refusal codes: `insufficient_tracks`, `motion_estimation_failed`,
`degenerate_transform`, `insufficient_inliers`, `scale_out_of_bounds`,
`rotation_out_of_bounds`, `motion_low_overlap`. They explain why the estimate was
rejected and say nothing about robot velocity.

Low texture, blur, repeating details, occlusion, parallax, moving foreground,
rolling shutter and a change of source make a global 2D model unreliable.
A high inlier ratio may describe a moving object. Do not treat repeated or dropped
frames as zero motion; after a large gap, check the source again and make a new fit.
Pixel coordinates must not be presented as metric odometry without camera calibration,
scene geometry and an independent reference. Pose, obstacles, free space and control
are not computed here.

## Independent check

Take the demo photo `camera` shipped with Screph, shift it by a known translation and
compare the predicted positions of points chosen in advance. The shifted frame is a
synthetic derivative of the photo, not a robot recording.

Also check that bad input is refused. Another photo or a loss of texture must give
`valid=false`. Insufficient coverage and a source mismatch must be caught by your own
checks, because the functions do not test them.

A known shift and a small residual confirm the result only for this pair. They do not
prove the robustness of VO/SLAM or that the agent model works better with this skill.

## Primary sources and adaptation

- [OpenCV 4.10.0 lk_track.py](https://github.com/opencv/opencv/blob/4.10.0/samples/python/lk_track.py)
  shows pyramidal LK and a forward/backward check. The sample ignores the LK
  statuses and the end of the video. Do not carry these simplifications into a
  program: check both statuses, finite values, frame bounds and errors.
- [OpenCV 4.10.0 ptsetreg.cpp](https://github.com/opencv/opencv/blob/4.10.0/modules/calib3d/src/ptsetreg.cpp)
  is the primary implementation of RANSAC/`estimateAffinePartial2D`. The limits on
  inlier ratio, rotation, scale and overlap are added by Screph.

These are links to the source that was read, without copying the sample. The recipe check
was performed on local OpenCV 4.9.0; the upstream 4.10.0 sample was not run,
parity of all versions is not declared.
