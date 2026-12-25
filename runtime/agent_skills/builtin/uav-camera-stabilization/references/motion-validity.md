# Motion model support

Choose the image model by the scene: similarity for limited planar motion,
homography for a suitable plane/geometry, a depth-aware model when parallax is
substantial. A more flexible model can "explain" the motion of an object instead
of the camera. The current stabilizer always uses a similarity (partial affine)
and EMA smoothing; this skill does not switch it to a homography or VIO.

Before accepting a global matrix, check and save its support: the distribution of
correspondences over the areas or cells of the frame, forward/backward errors,
residual by area and coverage. A cluster of inliers on one foreground object does
not justify motion of the whole frame.

What the current stabilizer provides:

- The main result contains a sample of at most `max_debug_tracks` tracks. To check
  the distribution, set `emit_track_points=True`: all tracks of the pair are then
  saved as a separate `feature_tracks_2d` result.
- `tracks.coverage` is the share of the frame inside the convex hull of the tracks
  that passed the LK filters, including RANSAC outliers.
- `quality.residual` is one median over the inliers. Compute the residual by area
  from the saved points and `interframe_transform`.
- Points are detected again for every pair of frames. A `track_id` is valid only
  within its pair, so track duration is not available.

The stabilizer sets no limits for coverage, distribution or residual. If the task
needs them, check them separately before accepting the result.

[VINS-Fusion featureTracker, master](https://github.com/HKUST-Aerial-Robotics/VINS-Fusion/blob/master/vins_estimator/src/featureTracker/feature_tracker.cpp)
keeps long-lived tracks through a spatial mask; reverse LK is enabled by
`FLOW_BACK`, and the call to `rejectWithF` in the branch that was read is
commented out. A method present in the file is therefore not necessarily used in
a run. This skill adopts only the principle: check which filters are actually
enabled and how the points cover the frame. It does not adopt the numeric
thresholds. The source was read on 2026-10-04 from the mutable `master` branch;
the external frontend was not run.

Acceptance matrix: blank texture; all points on a moving object; near
foreground/far background; fast rotation and blur; two cameras interleaved; gap
and size change. For each, compare with an independently given transform or
annotated correspondences, and keep the failed cases in the report. Evaluate the
jitter reduction together with lag and useful area: a strong crop has a cost.

Do not remove rolling shutter with a single timestamp offset or a global warp
without checking the model. If the error differs between image rows, record this
and state the limitation. A stable image is a product of frame processing; it does
not confirm the true pose or zero vehicle speed.
