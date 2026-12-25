---
name: uav-motion-odometry-program
description: Build a program that reads and estimates camera motion by the current typed CV contract; distinguish pixel stabilization from calibrated monocular VO without metric scale.
---

# Camera motion measurement program

For depth and camera/IMU inputs, read [stereo scale and time calibration](references/stereo-time.md).
In this skill, "owner" means the Screph component that holds the data or performs the action.

1. Read the current START_HERE, API/environment resources and CV delivery. Check the exact source, calibration, recipe and selected runtime; a historical path or profile gives no authority over the input.
2. Read the [technical recipe](references/motion-contract.md). Choose the required result: an image transform for stabilization or an SE3 pose for calibrated monocular VO; their units and directions differ.
3. Use the existing Sequence owner and the supplied execution contract. Do not rewrite the saved workflow and do not substitute another algorithm for a missing provider.
4. Read state, schema, frame refs, calibration_ref, validity, quality and issues. Warmup, invalid and a segment break do not turn into a successful measurement.
5. Verify the program on fixed inputs and an independent reference; keep coverage, failures and versions. A completed run and a finite metric by themselves are not qualification.

The skill describes offline perception/report. `unit_step_unscaled` is not converted to metres, speed or UAV position; there is no flight-control, navigation, MAVLink or permission for equipment. Preparing the program and actually executing it have separate owner receipts.
