---
name: robot-sensor-calibration-review
description: Check the direction of frame transforms, camera intrinsics, metric depth scale, clock domains and the currency of calibration of recorded sensor inputs.
---

# Calibration and identity of sensor data

For planar markers, read [two pose hypotheses](references/planar-pose.md).
For RGB-D, read [masks, filters and depth lineage](references/depth-lineage.md).

Read the [check recipe](references/calibration-review.md), then if needed the
[offline mathematics](references/calibration_math.py.txt). This is readable example
source without I/O, hooks or API registration; reading it does not execute it.

Keep image pixels, camera optical frame, base/map frame, units and clocks separate.
The package does not perform calibration, does not fix a missing TF and does not prove
metric depth from the appearance of an image. To calibrate a camera, use the
`camera-calibration` skill. Before metric conclusions, require owner-issued identities
and hashes of the source, timestamps, transforms and calibration.

Ground Robotics is `deferred`, `selectable=false`, `workflow_ready=false`;
`GroundRoboticsExecutionBackend` is only a Protocol. Use this skill as knowledge for
offline analysis in General; it does not open the Ground Robotics mode or robot control.
The current owner grants, consent and Stop remain in force.
