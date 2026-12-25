---
name: robot-perception-replay-program
description: Prepare an offline program for analysing a recorded scene through an exact owner-published General CV replay, frozen source catalog and terminal receipts without controlling a robot.
---

# Offline perception replay program

In this package, the owner is the Screph component that stores the CV run and publishes its replay.

1. Read the [program recipe](references/perception-replay.md).
2. Take exact host paths from the current owner delivery. An artifact ref in a model response or a path from history does not grant access to a file.
3. Execute the saved workflow. Save the source, frame and recipe hashes and the terminal receipt.
4. When evaluating results, read [replay receipt and independent metrics](references/evaluation-receipt.md).

A Code file, a prepared replay and a completed run are three different results. Report each one separately.

Ground Robotics is `deferred`, `selectable=false`, `workflow_ready=false`; its execution
backend is only a Protocol. Use the existing General offline CV route when its
specific saved workflow is available. Do not switch the mode and do not add
ROS control, navigation, motor commands, installations or network actions.
