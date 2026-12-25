# Sparse LK → RANSAC → causal smoothing

## Data and computations

The input is a sequence of frames from one camera, in a known order and of the same size. The frozen input snapshot fixes the frames and their order. `TemporalRunSpec` fixes `direction`, `stride`, `gap_policy` and `processing_scale`. The stabilizer processes the whole frame: it has no ROI or mask parameter. Do not mix frames from different cameras. An offline run does not detect a change of source, so choose a range that contains only one.

Check the provider through `build_temporal_provider_registry("uav")` from `screen_selector.cv.providers`: `descriptor("uav_sparse_stabilization_opencv")` must exist and have `available=True`.

1. The provider detects up to `max_corners` Shi–Tomasi corners at least `min_distance` pixels apart and computes LK forward and backward. It keeps a point if both statuses are successful, the coordinates are finite, the point stays inside the frame, and the errors do not exceed `max_lk_error` and `max_fb_error`. A large number of close points on one moving object does not guarantee camera motion.
2. RANSAC estimates a similarity (partial affine) with the reprojection threshold `ransac_reproj_threshold`. The provider then checks the number of tracks and inliers, the inlier ratio, scale, rotation and overlap. Translation and the median inlier residual are only reported: they have no separate limit. If the task requires one, check it before accepting the result. The `FrameTransform2D` matrix is directed source→target. Blank texture must give `invalid`. A refused estimate contains an identity matrix with `valid=false`; do not treat it as a success.
3. The provider accumulates the raw path and smooths it causally with EMA. The correction moves the current frame from the raw path to the smoothed path. It already contains the inverse of the raw path: do not apply the inverse again. A smaller `ema_alpha` reduces jitter but adds lag and shrinks the useful frame.
4. The provider intersects the valid warp regions of up to `valid_rect_window` latest frames of the segment. `valid_rect` is the largest rectangle inside this intersection, in stabilized frame pixels. Black edges, reflected border pixels and extrapolated regions are not observations of the scene.
5. The first frame after the start or a reset has the state `warmup` and an identity correction. The other cases are:
   - With `gap_policy="reset"`, the runner resets the provider at a gap, at a timestamp that breaks the order and, in a live run, at a change of source.
   - With `gap_policy="explicit_gap"`, a gap is only recorded. The next frame is compared with the last frame before the gap.
   - With `gap_policy="fail"`, a gap stops the run.
   - In a live run, a change of source stops the run under any policy except `reset`.
   - A refused estimate or a changed frame size gives `invalid` without a correction. This frame becomes the origin of a new segment, and the next frame can be `valid` without a `warmup`. Do not join the paths of different segments.

The previous correction is not carried over to an `invalid` frame. That would need an explicit fallback, which this skill does not add.

The provider returns transforms, not an image. `StabilizedFrameRenderer` from `screen_selector/cv/temporal/stabilized_frame.py` warps the source frame with `correction_transform`. For an `invalid` frame it returns the unchanged source image with `stabilized=False`. If `processing_scale` is below 1, the runner converts the path, matrices, points and `valid_rect` back to source resolution.

## Model choice and failures

Global 2D similarity is suitable as a limited model of small image motion. Parallax of near objects, rolling shutter, zoom, strong perspective, occlusion and dynamic foreground require another model or a refusal. The stabilizer does not determine altitude, speed in m/s, vehicle orientation or a trajectory in the world system. Metres are not derived from a pixel matrix.

## Verification

Evaluate the endpoint or reprojection error against independent geometry, the RMS of inter-frame motion of a fixed point before and after, the share of valid area and the number of invalid frames. A reduction of RMS alone may hide excessive crop and lag.

`tests/test_agent_skill_uav_recipes.py::test_photo_causal_stabilization_reduces_known_jitter_and_resets` runs the real `UavSparseStabilizationProcessor` on 16 controlled warp frames of a licensed photograph. It requires the RMS after smoothing to be below 50% of the initial value, the minimum valid area to be above 80%, and `warmup` after a reset. `tests/test_uav_cv_sparse_stabilization.py` checks a blank frame and parameter bounds. This is a photographic texture with synthetic motion; flight, rolling shutter and large baselines have not been checked.

## Contract

The numeric functions are in `vision/cv_algorithms/sparse_motion.py`, the provider is in `screen_selector/cv/temporal/processors/uav_stabilization.py`, and `FrameTransform2D` is in `screen_selector/cv/artifacts_2d.py`.

Primary sources of OpenCV 4.10.0: [lk_track.py::App.run](https://github.com/opencv/opencv/blob/4.10.0/samples/python/lk_track.py) and [ptsetreg.cpp::estimateAffinePartial2D](https://github.com/opencv/opencv/blob/4.10.0/modules/calib3d/src/ptsetreg.cpp). Read on 2026-10-04.

- The sample compares the maximum of the forward/backward coordinate errors with its threshold; Screph uses the L2 norm. The sample ignores both LK statuses and the end of the video: do not carry over these simplifications.
- Partial affine has four degrees of freedom. The smoothing and the overlap limit belong to Screph; OpenCV does not supply them as a ready stabilizer.
- The actual run is on OpenCV 4.9.0.
- OpenCV is licensed under Apache-2.0; `ptsetreg.cpp` keeps a BSD notice. External code is not copied.

This skill does not replace the temporal provider and does not create a separate capture loop.
