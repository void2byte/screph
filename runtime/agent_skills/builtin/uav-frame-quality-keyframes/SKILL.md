---
name: uav-frame-quality-keyframes
description: Check sharpness and exposure of frames, select keyframes and separate image quality from suitability for navigation.
---

# Frame quality and selection

If the frames show planar markers, also read [corner observability and pose ambiguity](references/marker-evidence.md).

1. Fix the source, frame size, ROI, frame order and time scale. Compare only frames that went through the same processing.
2. Read the [recipe](references/recipe.md): metrics, thresholds and failure cases.
3. Read the contracts of `quality_check`, `filter_bad_frames` and `select_keyframes` with `cv.describe_operation` (`category="step"`). No UAV preset contains these steps; put them in a separate plan with `cv.uav.create_plan_draft`. One plan action processes one frame, so follow the recipe to compare several frames. A keyframe here is chosen by quality, not by geometric coverage of the route.
4. Show the measurements and the excluded frames with the reasons. A successful selection does not prove visual odometry accuracy or readiness for autonomous flight.

This skill only provides knowledge. Runs, source checks, review and publication go through the regular CV and Canvas tools.
