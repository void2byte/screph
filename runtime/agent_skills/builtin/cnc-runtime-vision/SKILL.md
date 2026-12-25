---
name: cnc-runtime-vision
description: Set up frame processing for CNC Runtime — table areas, several workpieces, fasteners and exclusion zones; prepare compatible named results and executable processing. Use when preparing recognition for flat CNC machining.
---

# Processing for CNC Runtime

CNC Runtime runs the daily cycle: camera → processing → layout → review → "Apply".
The agent helps set up the processing when a person asks for it. Runtime algorithms
do the layout, toolpath rotation, routes and checks. Do not replace them with
coordinates picked by the agent or with pre-annotated frames.

In Screph, select the "Industrial computer vision" mode and its "Planar CNC machining"
submode. The submode limits the catalog to suitable operations; "All mode tools"
returns the full catalog of the mode.

Millimeters come from a table calibration in the Runtime profile. It is made with the
general camera calibration of Screph; Runtime does not calibrate the camera. The
workpiece height is set separately. A synthetic profile does not confirm the accuracy
of a physical installation.

## Recognition setup

1. Check the available tools, a real frame, its resolution and the ROI coordinates.
   Use the existing tools of the processing owner; this skill does not grant new
   permissions. If a tool is missing, do not invent a call.
2. Prepare a separate output for each role: `work_area` (table), `stock` (workpieces),
   `fixture` (clamps and other fasteners), `exclusion`. Connected packages replace the
   built-in recognition completely, so all four roles need an output. Return an empty
   result for a role that is absent from the frame.
   Several workpieces, including identical ones, are allowed. A mask merges touching
   workpieces into one object: keep them separate with instance labels or choose
   another recognition method.
3. For a simple contrasting material, start with color, morphology and size limits.
   Check an empty table, dust, workpieces partly covered by fasteners, several
   workpiece angles and lighting changes. A mask of the visible surface does not
   guarantee the full geometry of a covered object. Use separate processing for
   colored fasteners.
4. Exclusion zones mark areas that must not go into the product, for example a
   contrasting knot. A hole in a color mask does not by itself mean a defect. Keep the
   label and origin of each zone. A zone must lie entirely inside one workpiece. The
   user sets the clearance and the area limits on the "Exclusion zones" settings tab.
   By default, Runtime ignores zones outside 1–1000 mm² or longer than 100 mm.
5. Check the result with the standard CV preview, then prepare the package with the
   existing compiler, which keeps the computations of the workflow:
   - Runtime must be opened from Screph and have a camera frame. "Configure in Screph…"
     next to a role on the "Recognition" settings tab opens this frame in a Screph
     processing window.
   - "Send to CNC Runtime…" in that window prepares the package.
   - In Runtime, the user assigns the outputs to roles and allows the code to run.
     Runtime then executes it on every new frame. Do not require a manual export at
     every cycle.

Before you prepare a package, use several outputs or write custom Python, read
[the data contract](references/processing-contract.md). Do not reduce every result
to one mask. Do not fill in missing areas with fictitious geometry. If Runtime cannot
use an output for a role, report its exact kind and coordinate space. Keep it as
diagnostics if Runtime supports that kind.

## Execution boundary

The processing code receives an image and returns data. It does not control the
machine, change layout proposals or launch an agent on every frame. Runtime connects
the code and checks its SHA-256 again on every frame. If the camera or profile changes
during setup, Runtime does not connect the late package. Before transfer it checks
frame freshness, batch stability, clearances and operator confirmation.

"File prepared", "receiver accepted" and "controller loaded" are different states.
Runtime offers two receivers: "Teaching receiver" and "Automatically prepare a file in
a folder". Neither loads a program into a controller. A synthetic check does not prove
loading into a controller, machine motion or accuracy on physical equipment; do not
claim that it does. The skill does not start the machine automatically and does not
cancel the permissions that the user has set.
