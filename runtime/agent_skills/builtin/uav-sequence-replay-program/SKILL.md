---
name: uav-sequence-replay-program
description: Build a finite offline program for an exact owner-published CV sequence; verify the frozen closure, effective order, fresh state and terminal typed receipt.
---

# Saved CV sequence program

In this package, the owner is the Screph component that stores the CV run and publishes its replay.

When evaluating results, read [replay receipt and independent metrics](references/evaluation-receipt.md).
For pose/odometry, read [time association, alignment and truth coverage](references/trajectory-evaluation.md).

1. Read the API resources of the current Code workspace or Handoff and the [replay contract](references/replay-contract.md). Take the manifest and working-copy paths only from the current owner delivery.
2. Keep three things separate: the immutable frozen recipe, the editable outer driver and the result store. A change of source, recipe or runtime profile requires a new owner publication.
3. Call the existing `automation_runtime.replay_project_cv_sequence` by its exact signature. Do not add a new video, folder or camera input to a driver of an exact snapshot.
4. Check hashes, implementation provenance, terminal status, coverage and typed outputs. Two runs must have fresh state and different run IDs, with the same source and recipe identity.
5. Keep failures and cancellations in the report, and evaluate accuracy separately. A prepared artifact, a file opened in Code, a successful dispatch and an execution receipt are four different results.

Replay writes CV results and sends no input to devices. UAV mode and this package do not include navigation or flight control. Check that the provider and the runtime are available: replay does not contain UAV visual odometry and stabilization. Do not substitute another algorithm, source or Python for an unavailable one.
