---
name: robot-camera-motion-evidence
description: Analyse inter-frame motion of a recorded image through LK, a backward check and RANSAC; separate the pixel transform from robot pose and motion.
---

# Camera motion, image evidence

Read the [motion recipe](references/camera-motion.md) before you compare frozen
frames, choose features, check a transform or explain a refusal. When the task
involves 3D registration, also read
[number of correspondences and residual limitations](references/registration-evidence.md).

Before running, record the source and frame identities, hashes, ROI geometry,
timestamps with their clock, and parameters. The existing CV owner executes the
action; this skill only supplies knowledge.

Ground Robotics in Screph remains `deferred`, `selectable=false`,
`workflow_ready=false`; `GroundRoboticsExecutionBackend` is only a Protocol.
Use this package for offline analysis in General; it does not open the Ground
Robotics mode.

Do not turn a pixel similarity transform into metres, robot pose, SLAM, a safe
path or motion commands. Do not bypass Stop, consent, readiness and the current
owner guards.
