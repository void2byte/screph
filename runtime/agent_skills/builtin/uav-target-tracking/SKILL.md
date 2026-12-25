---
name: uav-target-tracking
description: Track visual reference points and regions in a sequence, check for loss of observation and do not mix a track with object recognition.
---

# Tracking visual observations

1. Read the [technical recipe](references/recipe.md). Clarify what the task needs: feature tracks, a bbox track or object identity. These are different outputs.
2. Check that the temporal provider is registered and available in the installed OpenCV. Fix the source snapshot and, for a bbox track, the seed on the first processed frame. Run the provider through the temporal runner; repeated runs of a single-frame operation are not a tracker.
3. Evaluate the error and losses on an independent sequence. Do not treat the LK status, the `update()` response or the tracker `confidence` as the probability that the target is present.
4. Keep the lost and invalid states and the boundaries of the confirmed observation. This skill does not add automatic identity recovery or vehicle control.
