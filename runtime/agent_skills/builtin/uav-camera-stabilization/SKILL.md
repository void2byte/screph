---
name: uav-camera-stabilization
description: Estimate inter-frame motion with LK/RANSAC, stabilize the image and keep the valid overlap and source coordinates.
---

# Camera motion stabilization

Before choosing a model, read [support distribution and limits of a global warp](references/motion-validity.md).

1. Read the [algorithm](references/recipe.md). Use the existing temporal provider `uav_sparse_stabilization_opencv`; first check that it is registered and available.
2. Before the run, fix the source frames, their order, the replay direction, the gap policy, the processing scale and the parameters.
3. Examine the raw path, the smoothed path and the correction separately. Evaluate the jitter reduction together with the lag and the loss of valid area.
4. Keep the `warmup`, `valid` and `invalid` states, the resets, and the source frame and direction of every transform. A stabilized image is not a pose or a control command.
