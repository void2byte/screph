# Industrial programs: real launch from Industrial and standalone

This is a task for the coding agent built into Screph Code. An industrial application program must start from Screph in Industrial mode and must also run on its own. You are the author of the changes. The controlling scenario submits the task, runs the checks and records the result; it contains no program code.

The integration already exists. Compare it with the requirements below, correct the mismatches and close the items in [Open points](#open-points). If the request names a specific change, make it within the same requirements. Leave the parts that already meet them alone. Deliver working code: a plan is not enough.

The `experimental.cnc-vision-authoring` scenario opens this file when `host_integration` is on and `managed_code` is off. Its `workspace` parameter is the folder of an exported program package inside the Lab workspace.

## Rules

- Work in the Screph repository. Change files only through `screph_file`. Use the shell for reading and checks only. Do not delegate.
- Change only the necessary modules from the table below, their tests and their documentation. Preserve other people's changes. Do not stage or commit.
- Do not change models, accounts, user settings, skills, `i18n/`, `version.json`, `installer/` or the website. Do not translate catalogs, run a full build or publish.
- In `experiments/cnc_vision/`, change only the report `INDUSTRIAL_DELIVERY.json`. Do not change `application_test_lab/cnc_vision/`.
- Do not add third-party dependencies without actual need. Installation from the internet must not be mandatory: the program uses the selected Python environment with the packages from `requirements.txt`.
- Do not move a physical machine. LinuxCNC qualification and writing to LinuxCNC are outside this task. Do not run its simulator, and do not download or build it. The program shows a preview of the toolpaths; the teaching receiver and file preparation in a folder are available. Do not present a native controller as verified.

## Result for the user

1. In Industrial mode, the operator chooses a program package once, sees its name, source and readiness, and runs it from the **Run and inspect** window. A repeated launch needs neither the source files nor the command line.
2. The same program runs on Windows and Linux without Screph: no checkout, account, Screph environment variables or running Screph GUI.
3. In a launch from Screph, the windows can be minimized while the program works. When Screph closes, it correctly stops the program it owns. There is no hidden detached process.
4. **Run** opens the application. It does not press **Apply** and does not start the spindle or motion.
5. **Stop** ends the application. It is not an emergency stop: a machine that is already running its own program continues. The interface must say so.

## Where the code is

| Path | Responsibility |
| --- | --- |
| `mode_plugins/builtin/industrial.py` | **File** menu commands: **Choose an industrial package…** (`industrialProgramChoose`) and **Industrial program…** (`industrialProgramOpen`) |
| `screen_selector/selector/application/industrial_program_service.py` | Mode check, background package check, opening the window, blocking a mode change |
| `screen_selector/selector/application/external_tool_service.py` | Opening **Run and inspect** with a prepared launch |
| `screen_selector/selector/application/mode_transition_service.py`, `screen_selector/program_mode_transition_service.py` | Refusing a mode change during an active session |
| `ide_interaction/settings_schema.py` | The `codegen.industrial_manifest` setting: path to the chosen manifest |
| `ide_interaction/codegen/industrial_package.py` | Manifest check, execution snapshot, launch specification |
| `ide_interaction/codegen/runtime_launch.py` | Explicit Python selection and frozen environment |
| `ide_interaction/codegen/runtime_target.py` | `FinalCodeRuntimeTargetProvider` and `FinalCodeControlBackend`: the launch target and its commands |
| `runtime/workbench/` | Target catalog, the **Run and inspect** window, closing and cleanup |
| `runtime/process_host/` | `ControlledProcessHost` and the `screph.process.v1` protocol |
| `cnc_runtime/` | The CNC Runtime program: recognition, calibration, toolpaths, its window, the host transport and package export |

## Boundaries

- Launch through **Run and inspect** and `ControlledProcessHost`. Do not add a second process supervisor, a second store of execution states or a separate window with its own start and stop buttons.
- `ide_interaction/codegen` owns the launch of application programs. Recognition, calibration and processing stay in the standalone program and in the existing computer vision modules. Keep CNC code out of `automation_runtime`.
- The Industrial computer vision workspace remains responsible for recognition, evidence and markup. The package launch does not turn it into a CAM system or a machine controller.
- `runtime/workbench/composition.py` lists the target providers explicitly. Do not add plugin scanning.
- An industrial package is available only in Industrial mode and is marked as physical control (`actuation` is true). Ordinary final code remains available in the `general`, `gui_automation`, `industrial` and `uav` modes.
- When you change a contract, update the project documentation. Describe the decision, the implementation and the unverified physical equipment separately.

## Requirements

### 1. Choosing and opening a package

- Both menu commands are visible only in Industrial mode. The application API checks the mode as well, so a direct call or an outdated window cannot bypass the restriction.
- The chosen manifest is saved in `codegen.industrial_manifest`. A missing or changed package produces a refusal with a message that tells the user what to do. Do not search for a similar file.
- New interface strings are translatable, change with the interface language and belong to widgets with an `objectName`.

### 2. Package manifest

The manifest is `industrial-program.json` with the `screph.industrial-package.v1` schema. Its fields are `schema`, `identity`, `title`, `mode`, `runtime`, `entrypoint`, `arguments` and `files`; `files` maps relative paths to SHA-256 digests.

- Reading and checking the manifest executes nothing from the package.
- Reject an unknown schema, malformed data, absolute paths, paths outside the package, symlinks and changed digests.
- The launch is bound to the exact bytes of all declared files, including resources and images. The program runs from a separate snapshot. The child process checks the source package and the snapshot before it executes program code.
- The limits are 512 files, 64 MiB for all files and 256 KiB for the manifest.
- Settings and outputs are stored outside the snapshot. Do not include test history or large reports in the package.
- Do not put machine-specific paths in product code.

### 3. Start, mode change and stop

- Check the mode after background preparation and again before start. If the mode has changed, the program does not open or start.
- During preparation and while a session is open, refuse a mode change and explain the reason. **Stop** remains available.
- Opening the program again restores the existing window and does not create a second process.
- Show running, exit and error states as they are. Keep output and threads bounded. Do not restart the program automatically when the outcome of an action is unknown.
- Closing a window during preparation or execution keeps ownership of the work until the thread or process has ended and the snapshot has been removed.

### 4. Host transport of the program

- `--host-transport` enables the exchange in `cnc_runtime/host_transport.py`. The program sends `ready`, `event` and `terminal` messages. The `terminal` payload contains exactly `status`, `summary` and `result`.
- The program accepts only the `stop` message. End of input or an invalid message also closes it safely. Do not add arbitrary commands or code evaluation.
- On stop, the program revokes pending proposals, closes the capture, the Qt workers and the Apply process, and then sends `terminal`.
- Without `--host-transport` the program does not need a host. It must not import Screph or require its keys, servers or licensing. The optional link to Screph processing is preserved.
- `--demo` starts the synthetic example. Do not make it the default for real operation.

The capture process in `cnc_runtime/batch_capture.py` follows these rules:

- A normal stop closes its input and waits up to 15 seconds. Only then does the program call `terminate`, and `kill` one second later. The state records each escalation and failure; a forced stop is never reported as normal.
- One protocol line is limited to 16 MiB and an unpacked frame to 64 MiB.
- The pipe is private. Do not add a server or network commands.
- An observation is fresh for 0.8 seconds. Do not relax this threshold, including for recording.
- An earlier successful receipt must not hide the reason why the current proposal was revoked. The receipt history is kept separately.

### 5. Package export

`cnc_runtime.distribution.export_package` creates the package and its manifest from the repository sources. The destination folder must not exist yet. From the repository root:

`python -c "from cnc_runtime.distribution import export_package; export_package('cnc-package')"`

Change the program in `cnc_runtime/` and export it again; do not edit an exported package by hand. Start the program with `python -m cnc_runtime` from the repository root or `python main.py` from the package folder. CNC Runtime requires Python 3.12 or later. If the launch changes, update `cnc_runtime/README.md`, `README.en.md` and `README.zh-CN.md`.

## Fixture zones in the preview

"Clamp zones and clearances from them" must be clearly visible. Around each clamp or other fixture, show a contrasting semi-transparent zone forbidden for the tool center, with its boundary.

- Compute the zone from the same mask and clearance as the collision check: tool radius, XY clearance, estimated error and stability reserve. Do not enlarge the zone for appearance; increase only the thickness and contrast of its outline after scaling.
- Distinguish the physical boundary of the fixture from the forbidden zone. Label the actual tool radius and clearance values.
- Distinguish the material boundary, the toolpath, its traversed section and the forbidden zone by more than hue. Give the lines a contrasting underlay and sufficient thickness after scaling. Keep the legend compact, and add layer switches only if readability requires them.
- Put the part number on a small label outside the inner contour.
- Call the line of the tool center a toolpath and the band of the tool radius a tool band. For arbitrary G-code, do not present the toolpath as the exact boundary of the finished part or the overlay as 3D material removal.
- Keep the five workpieces of the demo scene, their angles, their colors and the indication of the active part.
- Do not save PNG files in the GUI event loop before **Apply**. Save an already captured `QImage` after the critical cycle or in a worker thread.

## Open points

- `cnc_runtime/multi_ui.py` computes the full clearance of each part (`fixture_clearances_mm`), but the window does not show it. The legend explains the colors without the radius and clearance values.
- After **Stop**, Screph waits 6 seconds and then terminates the process tree (`stop_grace_seconds` in `industrial_package.py`). The capture process may need up to 15 seconds, so a slow normal stop can end as a forced one. Do not hide this in the result.

## Checks

Run one targeted set of tests:

- `tests/test_industrial_package.py`: manifest integrity, path escape and missing files;
- `tests/test_industrial_runtime.py`: a real child process under `ControlledProcessHost`, mode restriction, changed files;
- `tests/test_industrial_program_service.py`: opening, repeated opening, minimizing, stopping, and closing during preparation;
- the tests in `tests/cnc_runtime/` that cover the changed program code.

Make sure that ordinary final code still works in the other modes. Then check the real CNC Runtime window on Windows with synthetic data and the teaching receiver, both from Screph and from an exported package without Screph in `PYTHONPATH`. Take real screenshots before motion, in the middle and at the end; all five workpieces must be fully visible. Do not present mocks as a live check or a Windows run as verification of Linux.

The controlling scenario then runs an independent live check and records the demonstration.

## Report

Save `experiments/cnc_vision/INDUSTRIAL_DELIVERY.json` with:

- the changed files and contracts;
- the exact commands, exit codes and results;
- the manifest path and SHA-256;
- the route in the interface, the `objectName` values and the launch commands for the independent check;
- the known limitations and necessary follow-ups.
