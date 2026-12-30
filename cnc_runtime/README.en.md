# CNC Runtime

[Русский](README.md) · [简体中文](README.zh-CN.md)

Daily workflow: camera → workpiece and obstacle recognition → toolpath
transformation → preview → **Apply** → configured receiver.

## Launch

Use a separate Python 3.12 or later environment. Install the dependencies from the
`requirements.txt` file next to this README:
`python -m pip install -r requirements.txt`.

- From the root of the Screph sources: `python -m cnc_runtime --language en_US`.
- From the folder of a standalone package: `python main.py --language en_US`.

To create a standalone package in a new folder, run this from the root of the sources:
`python -c "from cnc_runtime.distribution import export_package; export_package('cnc-package')"`.
The package runs without a Screph account or a running Screph instance.

`--demo` replaces the camera with a photorealistic synthetic example.
`--language` sets the interface language: `ru_RU` (default), `en_US` or `zh_CN`.

In Screph, select the **Industrial computer vision** mode and its **Planar CNC machining**
submode, then **File → Open CNC Runtime**. In the **Run and inspect** window, click
**Open target**, then **Run**. CNC Runtime receives the current language and target
platform from Screph. Screph runs it in the Python environment of the
**Automation script runtime** component on the **Components and environments** settings page. That
environment also needs Python 3.12 or later and the packages from `requirements.txt`.

## Setup

Click **Settings…** and go through the tabs in this order:

1. **Camera and calibration.** Enter the camera number in **USB camera**, click
   **Camera and calibration…** and select an existing JSON profile with a physical table
   calibration. CNC Runtime does not perform the calibration itself. The profile must
   specify the fixture heights. For a nonzero stock height, it also needs a full camera
   model and independent height check points. Start with this step: the profile replaces
   the height, allowed angles, recognition and nesting settings.
2. **Recognition.** Choose the processing for the working surface, stock, fixtures and
   exclusion zones.
3. **Machining.** Load the original toolpath with **Load G-code toolpath…**, then set the
   stock height, tool radius, clearances and allowed angles.
4. **Transfer.** Select the LinuxCNC or NcStudio platform and a receiver.
   **Teaching receiver** is selected by default. For a production file, select
   **Automatically prepare a file in a folder** and choose the folder. A custom platform
   needs a separate adapter; without it, no program is prepared.
5. Return to the **Camera and calibration** tab and click **Save workflow**. The settings
   are restored at the next launch.

## Operation

The application automatically prepares a proposal when it sees a stable batch.
The operator reviews it, checks the clamping and heights, selects
**Clamping and heights checked** and clicks **Apply**. The button is unavailable until
the box is checked. Preparing a file in a folder does not load it into the controller
or start the machine. The transfer protocol never starts motion automatically.

Select a mode in the **Nesting** tab:

- **One toolpath per stock piece** repeats the original contour on each detected workpiece.
- **Part nesting** places multiple parts and lets you choose an algorithm: PackingSolver
  or fast placement from a corner.

Both modes account for fixtures, exclusion zones and tool clearances. Every placement
passes geometric checks. No LLM is used.

**Parameters** hides the side panel to enlarge the image; **Apply** and **Reject**
remain available at the bottom.

### Clearances and angles

**Material bridge between parts** is the extra width of material to leave between parts
in **Part nesting** mode. At zero, only the tool and the raster reserve are taken into
account. **XY clearance, mm** on the **Machining** settings tab sets the clearance from
fixtures and stock edges.

**Allowed angles** are on the same tab. In **One toolpath per stock piece** mode, the
original angle (0°) is tried first if it is allowed, followed by the others. In
**Part nesting** mode, among layouts with the same number of parts and the same material
use, the one with fewer rotations is chosen by default. **Rotate for denser packing**
turns this preference off. Position and angle can be adjusted manually in the **Edit**
tab; the placement is then checked again.

### Inspecting image processing

**Processing…** below the image displays the source frame, executed pipeline steps,
their parameters, masks, contours and other results. Select an output on the left.
**Overlay on source frame** toggles the overlay, **Get frame** refreshes the snapshot, and
**Auto-refresh** enables periodic updates. Inspection does not change toolpaths.

Steps are shown for connected processing packages. Built-in processing shows only the
source frame. If a package with custom Python code does not publish a trace, the window
shows its final outputs and explains that internal steps are unavailable.

**Configure in Screph…** opens full pipeline authoring when CNC Runtime was launched
from Screph.
