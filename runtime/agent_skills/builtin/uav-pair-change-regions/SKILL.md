---
name: uav-pair-change-regions
description: Compare a time-bound pair of frames, separate a change in the scene from camera shift and check the change region in the ROI.
---

# Changes between two frames

For a moving camera or an orthophoto, also read [registration support and true change](references/registration-support.md).

1. Read the [frame pair recipe](references/recipe.md). The references of both source frames and their timestamps on one time scale are required.
2. Check that the frames have the same size and are spatially aligned. `detect_change_region_pair` does not compensate for camera motion.
3. Read the contract of `detect_changes` with `cv.describe_operation` (`category="step"`). Assess three things separately: the brightness thresholds, the area that is valid in both frames, and the resulting bbox. The step does not check the valid area.
4. Before publishing a candidate, check an unchanged pair, a lighting change and a wrong timestamp, and show the results.
