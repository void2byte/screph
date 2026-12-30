# ROS, CNC and welding processes

Owners: `ros_integration`, `cnc_runtime`, `mode_plugins.welding`.
Contract: [integrations.json](integrations.json). Choosing a platform saves the target and
the requirements; it does not connect an SDK, equipment or an agent.

## ROS

`RosIntegrationService` is the library owner of one explicit bridge session. The setting
`ros_integration.mode` selects one level. Each level includes the previous one:

| Level | Available operations |
| --- | --- |
| `codegen` (default) | Export only, without a bridge session. |
| `exchange` | `prepare_connection`, `connect`, `topics`, `capture_once`, `publish_frame`. |
| `live` | Also `start_live`, `next_frame`, `evaluate_and_publish`. |

Pass the value returned by `prepare_connection()` to `connect(admission=...)`.
`evaluate_and_publish` accepts only a frame of the current live session and requires a
saved project and an object selected in the ROS settings.

`request_stop()` returns immediately and cleans up in the background. `disconnect()` waits
for cleanup and raises `RosIntegrationError` if it did not complete. `stop_live()` also
ends the whole session. The property `cleanup_complete` reports whether cleanup is
complete. Importing alone does not start ROS. The SDK stays in the external environment
and a child process.

`RosFrame` holds an image, its ROS header and metadata. `frame_from_wire` returns `mono8`
or `bgr8` pixels (`rgb8` is converted to `bgr8`), keeps the header and records the original
encoding in the metadata. `wire_from_frame` writes the pixels and the header, without the
metadata.

The service checks admission, session generation, topic, QoS, domain, frame size and
source. On failure, do not substitute another camera, topic or a static frame. Stop forbids
new publications, cancels the session's own reader and requires drain; a command already
sent to ROS cannot be recalled. Shutting down the GUI does not replace process cleanup.

Both export functions work without ROS and do not execute a node, a model or an agent. CV
sources come from the saved CV delivery of the project in Code mode:

- `export_code_workspace(config, destination)` creates a new folder with materials for a
  coding agent: `ros_target.json`, instructions and, if `config` names a saved project, its
  CV sources. This is not a ready ROS package. The parent folder must exist, the
  destination must not. If the project has no ROS binding yet, the function saves one in
  its `.screph/ros-node-input.json`.
- `materialize_ros_package_files(...)` returns the files of an `ament_python` package as a
  mapping from path to bytes. The caller writes them to disk.

The ROS binding of a project uses the schema `screph.ros.project-input.v1` and records the
input, domain, output topics and output QoS. The agent handoff snapshot carries the same
binding as `ROS_PROGRAM_CONTRACT.json`. The local Python environment and the state of the
debug bridge are not part of it.

If the project or its binding changes after the ROS output was prepared, that output is
stale: save the ROS 2 project again. If the project has no executable CV yet, Code receives
`ROS_PROGRAM_INTENT.json` with the readiness `not_generated`. The `node.py` named there does
not exist yet.

Receiving pixels does not create a pose, metric coordinates, TF or motion commands. Those
need an independent transformation contract.

## CNC Runtime

The bundled contribution `industrial/cnc_planar` calls
`host.service("industrial.program").open(hooks=..., payload=...)`. The port works only in
Industrial mode. It prepares the domain package in the background and opens it in the
"Run and inspect" window, where the user starts it. The call returns nothing and gives the
caller no access to the window.
**The external SDK boundary is still incomplete:** the type `IndustrialPackageHooks` comes
from an internal application module and is not published in a neutral facade. This
internal import must not be copied into a source-free extension.

`cnc_runtime.distribution.export_package(destination)` writes a standalone package to a new
folder and returns the path to its `industrial-program.json`. Launching it is a separate
explicit action: install `requirements.txt` and run `python -m cnc_runtime` from the package
folder with Python 3.12 or newer.

The protocol `screph.cnc-authoring.v1` binds the session, role (`work_area`, `stock`,
`fixture` or `exclusion`), request UUID and frame digest. It transmits a request to set up
processing, not machine motion.

Physical calibration, tool, material, fixture, target and review belong to the domain
workflow. A saved profile does not restore the fixture confirmation or the Apply authority.

"File prepared", "recipient accepted" and "controller loaded" are different outcomes with
separate receipt statuses: `file_prepared`, `teaching_accepted` and `loaded`. The CNC Runtime
window offers a training receiver and file preparation in a folder. The status
`teaching_accepted` comes from the training receiver and does not confirm that a controller
received the file.

CNC Runtime owns its camera, solver and delivery workers. Hiding the window does not stop
them. When the user closes the window, it stays open until they finish.

## Welding review

`Source`, `Parameters`, `Candidate`, `Review` describe a source-bound observation and a
human decision. The source binds ref/revision, the digest of the decoded pixels, the size
and the original rect. Line endpoints are in `source_image_px`; the gap is measured in
input pixels.

Editing the endpoints revokes acceptance and the computed measurements. When the source
changes, the previous review remains historical evidence and does not acquire the
provenance of the new frame. A general processing result does not automatically become an
accepted line. This review does not claim robot motion or a qualified trained welding
model.

`export_bundle(path, review, selection, checkpoint=...)` writes a new package for the
platform in `selection`, for example `{"platform_id": "ros2"}`. The package contains the
full review, a separate list of accepted lines and a manifest with file hashes. At least one
line must be accepted. An existing directory is not overwritten. The function does not
compare the review with the current frame: check
`review.current(Source.capture(snapshot))` before the call.

`validate_bundle(path, review, selection)` checks a written package before it is passed to
Code. It raises `ValueError` if the review, observations, accepted lines, target or manifest
differ from the export. The program files may be edited.

The ROS variant contains a node that publishes the saved pixel observations. The ABB/FANUC
variants contain an integration brief, not a ready robot motion program. Calibration, TCP,
kinematics, technology, reachability and collisions require separate inputs and
verification.

## Gaps

- There is no host port for an external ROS session or export. It needs scoped admission,
  source/profile identity, Stop/drain and package receipts without access to private UI.
- CNC requires a public hooks/service facade and a verified external example of partial
  install, Stop and close.
- Controller motion requires an independent contract and independent qualification. A file
  receipt and a pixel review do not prove motion.

All Python exports of these owners in the CDK are `library_only`. They give no authority
over a running bridge session, machine tool or robot.
