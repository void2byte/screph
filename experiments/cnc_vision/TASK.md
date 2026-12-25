# Program that anchors machining to the workpiece

This is a task for the coding agent built into Screph Code. You are the author of the
program. The controlling scenario submits the task, runs the checks and records the
result; it contains no detector, no toolpath transformer and no ready-made
implementation. Build a working product in the current working folder. Do not modify
the Screph sources.

The `experimental.cnc-vision-authoring` scenario copies this file to a new working folder
as `TASK.md` and the photo `experiments/cnc_vision/milling-reference.jpg` as
`reference.jpg`. The photo is not included in the repository: before running the scenario,
save it under that name from the address in [Primary sources](#primary-sources).

## Result

A portable Python/PySide6/OpenCV application for Windows and Linux with a convenient
Russian-language GUI. Using a camera above the milling table, the program determines the
X/Y position and angle of a clamped rectangular workpiece and aligns the toolpath with it.
The operator does not have to set the workpiece parallel to the axes by hand. Clamping and
the Z check remain separate operations. Do not send commands to a real machine during
development; provide simulation, preview and explicit application by the operator.

## Interface and recognition

- Sources: USB camera (device selection, start/stop), photo, video and a reproducible
  demo set. Do not tie the program to a single photo.
- Show a large image with contours, local axes, workpiece zero and toolpath, and compact
  parameter groups next to it. Processing must not block the interface.
- Parameters: minimum and maximum length and width in mm after calibration, area, aspect
  ratio, allowed angle, rectangularity, minimum visible share of the boundary,
  color/saturation/brightness thresholds, color picking with an eyedropper, minimum noise
  size, smoothing, dust/chip filter, excluded clamp zones, work table area.
- Use a simple, understandable pipeline without neural network training. It either uses a
  saved image of the empty table as an auxiliary change mask together with geometry and
  color, or extracts contours without that image. Clamps and dust must not be taken for the
  workpiece. Update the background only on an explicit command, and do not let a stationary
  workpiece become part of it. Show the mask and the reasons for rejection. If several
  candidates rank equally, report an ambiguity; do not pick the first one.
- Confirm the position over several frames. Forbid applying it when the workpiece is lost
  or moving, the frame is stale or the result is ambiguous. Changing the calibration or
  parameters invalidates a previously confirmed pose. Do not promise absolute reliability.
- The calibration wizard covers the coordinates of at least four known points, the relation
  to the machine axes, the plane of the workpiece top surface, and a check of the error and
  units. Account for lens distortion or explicitly restrict the mode; do not pass pixels off
  as millimeters. A table calibration is not automatically valid for a tall part: store the
  height of the measured plane in the profile.
- If the camera is fixed to the machine frame and the table moves, the pose must be tied to
  the current axis positions or taken at a fixed shooting position. Implement one of these
  modes explicitly and refuse a setup that does not match it.
- Choice of zero: center or corner. For a symmetric part, resolve the 180-degree ambiguity
  with an explicit reference mark or the operator's choice. Save profiles to JSON.

## Toolpath and controller

First implement the complete 2D/2.5D chain for ready G-code. Do not generate toolpaths from
a picture. The source file is immutable; show the original and transformed toolpaths, their
dimensions and intersections with excluded zones.

The preferred method is the LinuxCNC G54 coordinate system: set its offset and rotation with
`G10 L2 P1 X... Y... R...`. Do not replace coordinates in the program text by string
substitution; that is dangerous. Support verifiable file export for LinuxCNC and a separate
Mach3 adapter (G54 plus G68/G69).

Explicitly reject a program that conflicts with this method: its own G52/G92, G54–G59 or
G68, conflicting units or absolute/relative mode, expressions, subprograms or unsupported
commands. Never distort a program silently. The preview must interpret G2/G3 and I/J/R
correctly; if the supported dialect is limited, state the limit and refuse what is outside
it. Do not disable checks for the sake of an example. Z is handled separately; do not guess
it from a single camera.

On Linux, implement an adapter for the standard `linuxcnc` Python API (`stat`/`command`). It
checks the machine state, homing, MDI mode, idle state, units and residual offsets, and
applies the result only after confirmation. Do not switch the machine on and do not reset
ESTOP automatically. On Windows the LinuxCNC adapter must be explicitly unavailable; export
keeps working.

For Mach3, a complete export workflow with exact instructions is enough; do not call it a
verified live connection. Call a simulation a simulation. It must compute the detection, pose
and toolpath for real and must not use prepared answers.

### Primary sources

- LinuxCNC, G10 L2: https://linuxcnc.org/docs/html/gcode/g-code.html#gcode:g10-l2
- LinuxCNC, Python interface: https://linuxcnc.org/docs/html/config/python-interface.html
- Mach3: https://www.machsupport.com/wp-content/uploads/2013/02/Mach3Mill_1.84.pdf
- The photo `reference.jpg`:
  https://www.originalmind.co.jp/products/uploadimg/ast/characteristic_4.jpg
  from the page https://www.originalmind.co.jp/products/kitmill_ast

The photo is an illustration and has no known metric calibration. Do not attribute true
dimensions or machine error to it. For independent tests, use synthetic calibrated scenes
with a known position. Show the photo separately and state honestly how far the results
transfer to real cameras.

## Delivery and verification

Create in the working folder:

- `main.py` and the package `src/cncvision/`, which separates UI, vision, calibration,
  toolpath and controllers. The verification scenario imports the package from `src/` and
  rejects a `cncvision` folder next to `main.py`;
- `requirements.txt` or `pyproject.toml`, and `README_RU.md`;
- the launchers `run_windows.cmd` and `run_linux.sh`, which pass their arguments to
  `main.py`. `run_windows.cmd` uses the interpreter from the `PYTHON` environment variable
  if it is set;
- `examples/` with sample G-code and profiles.

Do not install models or change the Screph environment. For checks, use the Python
environment of the Screph checkout: `.venv/Scripts/python.exe` on Windows or
`.venv/bin/python` on Linux. If the working folder is inside the checkout, `.venv` is in one
of its parent folders. If a package is needed, first check whether this environment already
has it. The algorithm needs no network.

Mandatory commands:

- `python main.py --self-test --output verification.json` completes a bounded check without a
  machine and writes `{"passed": bool, "checks": [...], "limitations": [...]}`;
- `python main.py --demo` opens the final GUI with demo materials;
- `python main.py --smoke-gui --output gui-smoke.json` opens the real GUI, performs detection
  and transformation, saves a snapshot and closes within 45 seconds.

The `experimental.cnc-vision-verification` scenario runs `--self-test` and `--smoke-gui` with a
limit of 90 seconds each. It accepts a report only if `passed` is `true`, `checks` is not empty
and every item in `checks` has `"passed": true`. The `--smoke-gui` report also needs:

- `screenshot`: the absolute path of the saved snapshot;
- `qt_platform`: the name of the Qt platform in use. The scenario accepts only `windows`, so do
  not switch to `offscreen`.

Also provide a verifiable batch interface for independent inputs and describe it in the
README. Add meaningful tests of the transformation, units, arcs, rejection of ambiguous and
stale results, noise filtering, and saving and loading a profile. Run the checks and fix the
failures found. Do not pass off a Windows smoke test as verification of Linux or of
industrial accuracy. At the end, write `DELIVERY.json` with the commands, results, limitations
and main file, and give a short summary in the chat.

Work until the application is ready. If the scope does not fit into one turn, save the
intermediate files and a concrete list of the remaining work; do not replace the program with
a plan.
