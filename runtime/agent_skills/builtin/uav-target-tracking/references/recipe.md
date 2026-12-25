# Reference points, bbox and loss of observation

Input: a frozen ordered sequence, its source and revision, the clock, and a seed bbox or ROI in source pixels. Choose the output in advance and do not present one as the other:

- `feature_tracks_2d` stores the points of one pair of frames with their status and errors;
- `track_observation` stores one bbox per frame with `track_id` and `state`.

## Algorithm choice

### Points

For a textured area and small motion, use Shi–Tomasi corners and pyramidal LK with a forward/backward check. `sparse_tracks_lk` from `vision/cv_algorithms/sparse_motion.py` does this. It rejects a point if either LK status is 0, the coordinates are not finite, the point left the image, or the LK or forward/backward error exceeds `max_lk_error` or `max_fb_error`. The result keeps both errors for each point and the references to both frames. Use only the points from `valid_indices()`: a rejected point may contain a placeholder target.

To save points for a sequence, run the temporal provider `uav_sparse_stabilization_opencv` with `emit_track_points=True`. It adds a `feature_tracks_2d` observation for every compared pair of frames. Take two limits into account:

- The function and the provider process the whole frame. For a target ROI, select the accepted points whose `source_points` lie inside it.
- Corners are detected again for every pair, so a `track_id` is valid only within its pair. Tracks longer than one pair need separate linking.

From the accepted points estimate the displacement and its spread. For geometry, use RANSAC and independent constraints. Median displacement does not recover the rotation or scale of an arbitrary target.

`vision.cv_algorithms.gui_features.target_track_klt` is a simple estimate for one pair of images: it shifts the bbox by the median displacement. It checks only the forward LK status, without a backward pass or an uncertainty estimate. Do not choose it as a qualified long-term UAV tracker.

### Bbox

Use only a registered and available backend: `screph.opencv.tracker_mil.v1`, `screph.opencv.tracker_csrt.v1` or `screph.opencv.tracker_kcf.v1`. Check it through `build_temporal_provider_registry("uav")` from `screen_selector.cv.providers`: `descriptor(provider_id).available` must be `True`. CSRT and KCF need an OpenCV build with contrib. Their presence in the OpenCV documentation does not mean that the selected runtime contains them.

- Pass the seed as `seed_bbox=[x, y, width, height]` in source pixels. It must belong to the first processed frame; with backward direction this is the last frame of the range. The runner accounts for `processing_scale` and returns the bbox in source pixels.
- These trackers accept only `gap_policy="fail"`: a gap stops the run, and `reset()` raises an error. After a gap, start a new run with a new seed. The runner closes the processor when the run ends, including after an error. If you call a processor directly, create a new one for each run and close it in `finally`.
- `confidence` only repeats the `update()` response: 1.0 for success, 0.0 for loss. A successful update may drift to a similar background. A return from `lost` to `tracked` does not confirm that it is the same object. Continuing identity needs a separate verified visual check or re-detection.

## States and metrics

| Output | States |
| --- | --- |
| `track_observation` of these trackers | `tracked`; `lost` with an empty bbox |
| Main result of `uav_sparse_stabilization_opencv` | `warmup`, `valid`, `invalid` |
| Point in `feature_tracks_2d` | `valid`, `rejected` |

Keep these states separate from the status of the run: a completed run may contain losses. Do not present a bbox extrapolated after a loss as measured. Preserve the duration of gaps, and do not turn FPS and pixels per frame into m/s.

Keep both the number of points and their spatial coverage. A long-lived track on a moving foreground does not become a camera reference.

Check which filters are active in the code and settings: a function present next to the tracker does not prove that it is called. In [VINS-Fusion master](https://github.com/HKUST-Aerial-Robotics/VINS-Fusion/blob/master/vins_estimator/src/featureTracker/feature_tracker.cpp) the reverse check is conditional (`FLOW_BACK`), the call to `rejectWithF` in the viewed branch is commented out, and the spatial mask prefers old tracks. Read on 2026-10-04. Only the idea of checking the active filters comes from this source; its frontend was not run in Screph.

Metrics:

- for a bbox: IoU and center error against manually verified ground truth, dropout duration and identity switches;
- for feature flow: endpoint error, coverage and the share of accepted points.

Require a sequence without the target and a case where the target leaves the ROI. Check low texture, a repeating lattice, motion blur, occlusion, zoom and fast rotation as separate failures. RANSAC on the background estimates the background, not the motion of the object of interest. A successful CV test does not prove that an object can be followed in flight.

## Verification performed

`tests/test_agent_skill_uav_recipes.py::test_photo_sparse_tracking_displacement_and_textureless_rejection` runs the real sparse LK on the `camera` photograph and a known shift of (4,-3) px: at least 20 points, median endpoint error <0.25 px; blank texture gives zero accepted tracks. Feature correspondences were checked, **not** MIL/CSRT/KCF, semantic identity, reacquisition or real onboard video. Before using a bbox backend, check its availability and qualify it separately.

## Contracts and sources

- Points: `vision/cv_algorithms/sparse_motion.py`; `FeatureTrackSet2D` in `screen_selector/cv/artifacts_2d.py`; provider in `screen_selector/cv/temporal/processors/uav_stabilization.py`.
- Bbox: `screen_selector/cv/temporal/processors/tracker_mil.py` and `tracker_opencv.py` in the same folder; the output schema is in `screen_selector/cv/providers/sequence_models.py`.
- Runs, gaps and scale: `screen_selector/cv/temporal/runner.py`.

Source of the idea: [OpenCV 4.10.0, lk_track.py::App.run](https://github.com/opencv/opencv/blob/4.10.0/samples/python/lk_track.py), read on 2026-10-04 (OpenCV is licensed under Apache-2.0). Corner re-detection and the reverse pass are useful. The sample ignores the LK status and the end of the video, so do not copy its loop as reliable tracking. The recipe relies on the verified local function and OpenCV 4.9.0; no external code was copied.
