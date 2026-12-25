---
name: camera-calibration
description: Help prepare, perform with the available tools and verify geometric calibration of a camera, fisheye, stereo pair, camera rig, plane, hand-eye or camera with IMU. Select the data and explain the quality; do not apply to click coordinates and DPI of a graphical interface.
---

# Camera calibration

Reduce the user's work through justified default values, selection of observations
and one useful next action. Keep it possible to understand, change and lock every
significant decision.

## Capabilities of the current session

Read the actual tool catalog and the available source context.
In Screph the `camera.*` actions belong to the open **Camera calibration** window.
Below it is called the owner: it holds the frame set, the jobs and the results.
The catalog shows only the actions available now. The skill text itself does not
install a solver and does not grant authority.
If the owner tools are absent, prepare a usable plan/data analysis;
execution through Code is possible only along an existing route and with its rights.
Do not declare a calibration performed on the basis of an instruction or a generated
script.

Load only the needed references: call `screph_skills` with `command: read`, the
current `skill_ref` and the `relative_path` of the file. The skill does not create
an additional mandatory chain of confirmations and does not extend the permissions
already granted.

Call `camera.inspect` first. Every change passes its `session_id`, `revision` as
`expected_revision`, `source_key` and a `parameters` object. Preserve manual
`locks`, their values and origin.

| Action | Effect and conditions |
| --- | --- |
| `camera.inspect` | Current revision, source, target, model, observations, locks, `diagnostics_summary` and `binding_template` |
| `camera.guidance` | Local hint for the next observation |
| `camera.prepare_draft` | Works only on an empty set. `parameters`: `target`, `model` (`pinhole_brown5` or `opencv_fisheye4`), `min_blur`, `camera_name`. It clears the operator's confirmation of the shooting conditions |
| `camera.start_collection`, `camera.stop_collection` | Start and stop auto-collection from the running source |
| `camera.solve` | Needs at least 8 training and 3 check frames |
| `camera.compare_models` | Solves both models on the same set. The check frames then become training frames: collect new frames until the set again has at least 3 check frames |
| `camera.validate` | Checks the selected profile on at least 3 new frames without refitting K and D |
| `camera.publish` | Adds the current profile to the library of the open project; saving the project file is a separate step. `parameters.advanced: true` adds the current plane, stereo, rig, hand-eye or IMU result instead |
| `camera.bind` | Assigns a profile to the source. Pass `parameters.binding` |
| `camera.plane`, `camera.stereo`, `camera.rig`, `camera.hand_eye` | Solve the complete input passed in `parameters.document` |
| `camera.sensors` | Camera–IMU; the step is set by `parameters.operation` |
| `camera.job_status`, `camera.cancel_job` | Take the `job_id` of a job started through these tools; other jobs are refused |

**Shooting conditions.** Collection, solve, comparison and validation need the
checkbox "One camera and lens · no correction · same focus, zoom, and resolution".
Only the operator can confirm it. Ask for it again after `camera.prepare_draft`.

**Binding.** Fill `parameters.binding` from the current `binding_template`. The
camera identity and lens state must match the fields that the operator filled in and
confirmed on the **Library** tab. Do not invent an alias, a lens or a confirmation.

**Input documents.** To solve a spatial task, `parameters.document` must have the
schema `screph.camera-calibration-advanced-input`, `version: 1`, `units: mm` and a
`task` that matches the action. Use measured data that the user supplied; do not
create observations or poses from text. A declared tool alone does not prove that the task
is ready: check that this data exists.

**Camera–IMU.** `parameters.operation` has three values:

- `validate` (default) checks an imported result on an independent recording from
  `document`;
- `prepare` builds the Kalibr input package from `document`;
- `import` reads the Kalibr YAML at `path`. It also needs `solver_release` and a
  `document` with `camera`, `camera_clock_domain`, `imu_clock_domain` and
  `offset_convention`.

An external solver is started only in the window, with the executable chosen by the
operator. Do not pass an arbitrary executable or shell command.

**Jobs.** A pending job is not completion: the common host waits for the terminal
owner receipt and continues the turn itself. Do not set up model polling.
Auto-collection is different: `collection: started` means only that shooting has
begun, and the host does not wait for it. Accepted frames change the revision, so
tell the operator what to show, finish the turn and call `camera.inspect` in the
next one. Stop revokes the current turn and stops only the job and the collection
started by this assistant.

**Results.** A job receipt contains the state, the reason for failure and a short
`evidence` summary. After solve or validation read `diagnostics_summary` in
`camera.inspect`. The figures of a model comparison and the reports of plane,
stereo, rig, hand-eye and IMU tasks are shown only in the window: ask the operator
for them. Saving and assigning a profile are separate effects with separate receipts.

**Uncertainty.** `conditional_local_linear_model` in the guidance is a local estimate
of how random corner noise propagates. It accounts for the fitted pose and the model
assumptions; it does not account for systematic errors of the target, detector or
optics. Do not replace a missing or degenerate estimate with zero. A recommended
frame area is a hint to the operator and does not move a camera or robot.

## Work cycle

1. Determine the result from the request and the calling operation: correct image
   geometry, measure a plane, obtain a stereo/rig/hand-eye/IMU profile.
   If the intent is clear, do not ask the question again. If an ambiguity
   changes the mathematical problem, ask one distinguishing question.
2. Check for an available compatible profile and the actual source: camera,
   lens, size, focus/zoom, crop/binning, orientation, ISP/EIS and the
   raw/undistorted/rectified state. Do not take a profile by device index alone.
3. As needed, use the available `camera-spec-research` for the
   description/photo of the marking and the datasheet. Do not make knowledge of the
   manufacturer a mandatory condition of ordinary calibration against a target.
4. Choose a simple admissible path. Read
   [scenarios and verification](references/workflows-and-quality.md) for the needed
   family. Explain only the decisions that affect the next step.
5. Prepare the target and a fixed optical mode. The identifier of a
   generated target gives the configuration. The physical size after printing
   is confirmed by measurement for metric results; for ordinary
   mono calibration an explicitly dimensionless scale is allowed if the backend
   supports it. Do not guess the scale from the image.
6. For collection and automatic suggestions read
   [heuristics and control](references/heuristics-and-control.md).
   First exclude blur/wrong format, then assess novelty and coverage.
   The stillness condition applies to static observations of a target;
   camera–IMU requires informative motion and a separate selection of segments.
   The number of frames by itself does not prove quality. Keep the preliminary
   estimate separate from the final solution.
7. The calculation is performed by a numerical backend on fixed observations and a
   recipe. Compare only supported models; record the detector/backend,
   units, exclusions and transformations. Keep the original accepted observations.
8. Verify the result on data not used for choosing the model or
   tuning. After corrections based on the check set a new check is needed.
   Read the actual terminal result and the reasons for failure; RMS does not equal
   measurement accuracy in mm and does not give a single universal "good" threshold.
9. Saving, assigning to a source and correcting an image are separate
   effects. Use the standard composite owner command if it is available and
   matches the request. Report the actual result of each effect;
   do not replace the active profile silently and do not apply the correction twice.

## Answer quality and boundaries

Show: what is known; what was suggested automatically and why; what has already
been done, with evidence; one next step. Details on request: model,
flags, frames, coverage, residual errors, uncertainty and applicability.
Do not automatically change a parameter locked by a human. With an impossible
combination, explain the specific conflict and suggest the minimal change.
The datasheet name of a projection by itself does not prove impossibility:
distinguish the description of the optics, the stream processing and the model of
the numerical solver.

The LLM does not compute reliable K/D "by eye" and does not assign the status of a
verified profile on its own: the owner sets it based on the verification results
and the active rights. The LLM does not control a robot/drone for the sake of a
pose without a standard execution contract. The model may explain numerical
evidence, not replace it with confident text. Do not send the whole stream to an
external model: use only permitted attachments and numerical summaries.

With an unknown source, a change of optics or a stale revision, stop the
application that depends on them and keep the useful draft. Cancellation is not
success; a late model response does not resume a stopped task.
