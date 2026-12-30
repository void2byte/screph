# Setting up computer vision by example

This guide explains the path from annotating an image in Selector to using
prepared computer vision in a program.

## What the panel is for

The **"Computer vision"** panel is where you set up computer vision by example.
You show the program which objects in an image interest you, choose
operations and parameters, check the result, and then use the prepared
workflow in further work. For example, you can set up separating a part by color,
finding its contour or reading its marking. The source can be an image,
or a video, screen or camera frame.

### How Selector, computer vision and Screph Code are connected

1. **Prepare an example in Selector.** On the Canvas, select objects and
   add distinguishing features, names, descriptions and relations between objects.
   This way the project stores both the location of the areas of interest and the
   explanation of the task.
2. **Choose the input for setup.** The main panel receives the image of the
   selected area from the active Canvas presentation. The box limits the
   pixels you try operations on; for a suitable scenario you can
   select the whole image. Check the source and area before a run.
3. **Set up the solution method.** Choose a single operation, build a chain or
   connect steps into a graph. You can use classical algorithms and the available
   operations with ready-made models, change parameters and view intermediate
   images and results. The user works through visual editors;
   a connected agent can help with setup through the program's tools
   within its permissions. For custom logic, operations with Python code are available.
4. **Check on other examples.** Use frame trials and variant
   comparison. Save suitable settings and results. Found areas
   can be accepted as annotation by a separate action.
5. **Continue in Screph Code.** The saved project passes the selected materials,
   object descriptions and computer vision settings to the code workspace.
   The user or a coding agent connects them with the logic of the application program:
   getting new frames, calling the prepared workflow and using its
   outputs. Here you can work with the code of the selected operations and extend
   the solution with your own logic.

So annotating an example helps define the task and the area of setup,
and the result of setup is a reusable way of computing. The program
receives the next image, calls the prepared workflow and uses
its result to solve your task.

This is visual work without writing code for the available ready-made operations
(no-code), with the option to add code for custom logic (low-code).
Choosing and applying a ready-made model are part of setting up computer vision.
Training a model on a dataset is done separately, in the "Training" section.
For preprocessing a full image in a separate presentation,
that presentation's own computer vision panel is used.

## Trying processing on several frames

The **"Frame trials"** button next to the operation setup turns on one shared
configuration for different images. A single operation, a chain and a graph remain
editable in the same panel. You can fix parameters on a problem image,
recompute it and go on viewing other images with the shared configuration.

1. Select the processing area on the Canvas and set up an operation or workflow.
   For the whole image, turn on **"Full image"**.
2. Turn on **"Frame trials"**. Switch images the usual way,
   including by clicking the timeline: the Canvas shows the actually selected source.
3. The rectangular trial box can be moved and resized on the current image.
   It is a temporary processing area; its position is remembered separately for each
   image and does not change the geometry of the original annotation object. Drag the box
   to move it or one of the eight handles to resize it; Shift and
   dragging draw a new box, Escape cancels the current gesture. In
   **"Full image"** mode, processing covers the whole source and the handles are hidden.
   If the previous box does not fit on a smaller image, draw a suitable one
   with Shift and dragging: the box does not shrink automatically.
4. Change parameters in the panel's existing editors and the large viewing window.
   A shared edit of an operation, chain or graph makes the previous results of all
   images outdated. Changing the box makes only this image's result outdated.
   The **"Recompute trial"** button recomputes the current input with the updated settings;
   in the large window use **"Compute"**.

The gear next to the button opens **"Image processing trial settings"**.
The **"Recompute when changing the image or settings"** switch controls
automatic computation. In the **"Recompute when shared processing changes"** menu,
choose **"Current image"**, **"Selected timeline frames"** or **"Entire timeline"**.
By default, automatic computation of the current image is on. When automation is
off, a new input waits for an explicit **"Recompute trial"** command.

The gear menu also contains the commands described below. The run, save, clear and open
commands are repeated in the context menu of the timeline.

For a batch check, select frames or several timeline ranges and choose
**"Try current processing on selected frames"**. The **"Recompute all
timeline images"** command processes the whole timeline. Frames are computed in turn;
overlapping selections are merged without repeats. The existing cancel button
stops the run, and already computed materials remain available. A batch
run fixes the settings; the next edit requires a new computation.

**"Extended Canvas view"** opens the existing layout with the source
and the trial result. The **"Keep the current result for comparison"** command
adds a reference result to a third area. Captions contain the source, run and ROI;
after the shared configuration changes, the reference result is marked as outdated.
Result areas are for viewing. They do not create annotation and do not
replace the source. On exit, the assignments and layout that the trial still
owns are restored; your later changes to other areas are kept.

By default, materials are temporary and are deleted when the program closes, after
running tasks finish. After a crash, leftovers are removed the next time
the storage is opened; sessions of another running instance are protected. Finished
results are stored on disk; the full result and step images are loaded for the selected
image. The shared draft and the boxes of the current trial belong to this session.

**"Save trial results"** explicitly saves the computed materials of the current
trial, including already computed images of the active trial. Saved are
the source pixels of the input, the typed result, step images and data, text,
the configuration of the performed run and provenance. A changed draft must be
recomputed first. **"Open a saved trial"** reads these materials without a new run.
**"Clear trial results"** deletes temporary data; saved copies remain
available after a restart. This is a separate local storage of trial materials,
not saving the project and not transferring the result into the processing of the
original box.

Turning off **"Frame trials"** or the **"Return to normal viewing"** command
ends trial editing and returns the normal panel. Selecting another box
or creating a new area also turns the trial off automatically. A new box
gets its own normal processing; the settings of the previous trial do not carry over to it.

When you return to the original box, the trial stays off. Until the button is pressed,
the temporary trial box is not shown on other images. Press
**"Frame trials"** again to continue: trial parameters,
per-image areas and recomputation settings are restored. While the mode is on,
the Canvas shows the trial area for each image you switch to.
This draft is kept in memory until the project or program is closed; after
resuming, results are computed according to the selected automation mode or
with the recompute button. Saved results are opened by a separate command.

Saved frame results and history stay in place. After the source changes,
the normal panel may clear an outdated result display according to its own rules.
The **"Use trial settings"** command explicitly transfers the configuration into the
normal draft. An active trial allows this command after navigating to another image
in the same project; the check by the owner of the normal settings protects newer edits,
including an external change of settings. If refused, first return to the normal panel
and reopen the trial from the up-to-date configuration. The transfer itself does not run CV
and does not save an object result.
The normal commands for saving masks and adding annotation use their own checks
of the source and the permitted effect.

The source image and a rectangular ROI are supported. A processed presentation,
a shaped ROI, a calibration binding and temporal graphs are not transferred automatically.
Run temporal workflows on the **"Frame sequences"** tab. A read error,
an unsuitable box and an unavailable executor are shown explicitly; a correct empty
result differs from a failure. Operations with models keep the requirements of their
executor and may call the model for each image that is run.

Intermediate step images use the panel's normal reduced previews;
the final result is saved separately at its own resolution.

The limits are 10,000 frames per batch run, 128 MiB of materials per run and 512 MiB
for the storage. When a limit is exceeded, an error is shown; finished results are not
deleted silently. Whether a particular SDK or model works and how good its results are
is checked separately from this interface scenario.

## Depth maps

The **"Depth map"** operation estimates depth with a local model or imports
a numeric map. The view shows a scale and the pixel value, and export preserves
the numbers. It is available in every program mode except GUI automation.

## Custom operations

The operation list offers **"Python code"** and **"VLM request"**. Describe the task by text or voice and define the inputs and outputs.
For a "Python code" operation, you can generate the source with the selected model or
open the editor and write Python yourself. Check and save
the code before running.

**VLM request** gives you access to general-purpose vision-language models.
For example, ask a model to read a number on screen, compare two images or
select objects from a detector's results. Some connected models only accept
text. To send an image or mask, select a model that supports images and enable
**Allow sending images and masks to the model**.

Save a configured operation under your own name to choose it again.
The single-operation list shows variants for which an image is enough.
Use a graph for required contours, text or multiple images.
A VLM request needs at least one connected input.
To compare several images, click “+” on the image row, name each input
and refer to those names in the instruction. You can also add two text
outputs such as `summary` and `details`. The card collects both answers
in one request. Connect each input separately. You can leave inputs
marked optional unconnected.

A Python code card can define its ports in the source editor. This example
splits bright and dark regions of one image into two masks.

```python
INPUTS = {"image": "image"}
OUTPUTS = {"light": "mask", "dark": "mask"}

def process(inputs):
    import numpy as np
    pixels = inputs["image"]
    gray = pixels if pixels.ndim == 2 else pixels[:, :, :3].mean(axis=2)
    light = (gray >= 128).astype(np.uint8) * 255
    return {"light": light, "dark": 255 - light}
```

Save the code and apply the card settings. Connect an image to `image`.
Route `light` and `dark` to separate branches. For a pair of images,
declare `INPUTS = {"left": "image", "right": "image"}` and read each by key.
Use `"roi": "mask?"` for an optional mask. Check `"roi" in inputs` before using it.
A card with `INPUTS = {}` can produce its own data using `OUTPUTS = {"data": "values"}`.

If the number of images can vary, declare `INPUTS = {"frames": "image+"}`
or check **×N** in the form. Connect several outputs to `frames`.
The script receives a list in `inputs["frames"]` even with a single image.
For an optional list use `"image*"` and `inputs.get("frames", [])`.
If order matters, use separately named inputs.

Declare the dictionaries at the top level using string literals. Omit either
dictionary to configure that side in the form. Click **+** to add another
port of the same kind. Reconnect any ports you rename. Saving reads the
declarations without running the script. Review the new version before
execution. Authorized Python code can run in preview. Click **Run and save**
to save the result.
Python code runs with the permissions of your account; a separate process limits
time and memory but does not isolate the file system and network. A "VLM request"
operation may make a paid request on each new explicit run. A model error or refusal
is shown as an error, not as the absence of found objects.

## Requirements before you start

Before you work, make sure that:
- the image you need is open on the Canvas;
- you have selected an element or a processing area (ROI) if you do not want to work with the whole frame;
- the **"Computer vision"** tab is open in the **"Image workspace"** panel.

## Adjusting the panel view

The shared timeline is above the tabs of the bottom panel. The "Computer vision" tab
has no copy of it. The processing agent and the run buttons are at the top of the tab,
processing settings and mode tools are on the left, and the preview, overlay, result
actions and diagnostics are on the right. The main blocks are open from the start.
In a wide window the settings are side by side; when the width decreases they wrap, and by default the columns become one.

Frame and scale controls are gathered in the top strip of the timeline. By default,
the preview and tracks expand while the pointer is over it. The arrow button in the panel
header (**"Collapse timeline"** or **"Expand timeline"**) fully hides or restores
the timeline. Dataset element marks are hidden on the "Computer vision" tab;
to see them, open **"Datasets and training"**.

The **"Kind"** button in the same row as **"Run and save"** lets you:

- keep the automatic layout or choose one or two columns;
- show each block open, collapse it to its title or hide it;
- restore the original layout with the **"Reset view"** command.

A collapsed block is expanded by clicking its title. A hidden one can be restored
through **"Kind"**. The **"Point prompt"** and **"Session, export, and additional
actions"** blocks are collapsed at first; keep them open if needed, and the choice
is remembered.

Column width is changed by dragging the splitter. The height of the workflow editor,
mode tools, preview and diagnostics is changed independently by the lower edge
of the corresponding block. You can move to an edge with Tab and change the height
with the up and down arrows; Home or a double click restores the original height.
Block sizes and display are saved between openings. Collapsing and resetting
the view do not change processing parameters, the result or automatic recomputation.

## Several presentations of one image

The layout button above the Canvas lets you open:

- one view window A;
- A and B left and right;
- A and B top and bottom;
- three view windows: one on the left, two on the right;
- four view windows A/B/C/D.

These are not copies of the project: annotation, selection and action history are shared.
In each window you can choose its own presentation: the source image, a working
processing result, a mask or a diagnostic image. The gear in the window header opens
its settings. The **"View"** tab sets the presentation, its display, linked navigation
and the crop source; the **"Processing"** tab sets up processing of the whole image.
When **"Synchronize zoom and pan"** is on, zoom and panning follow the other linked windows.

The active view window sets the source for the Canvas tools and, by default, for the
processing area. You can choose it by focus or with the **"Activate image view"** button
in the window header.

### Preprocessing a full image

1. Open the source image or a working presentation in the view window you need.
2. Click the gear in the window header and open the **"Processing"** tab.
3. For the source image, click **"Create processing"**. The application creates a working
   `processed_raster` presentation and shows its computer vision panel on the same tab.
4. Choose a single operation or build a chain.
5. Click **"Refresh"** to recompute the image of this presentation.

Each working presentation has its own panel and its own parameters.
**"Full image"** mode is always on in it. Operations that need an ROI,
a click, the timeline, a reference image or a side change to the project are not
shown in this catalog.

### Visualizing the result

In the view window settings, the **"Display:"** field offers **"Result"**, **"Grayscale"**,
**"Inverted"** and **"False color"**. These options change only the display and do not
change the result data or the parameters of the saved chain. A mask is shown as
a standalone black-and-white image. For comparison, keep the source image in
an adjacent linked view window: separate curtains and transparent blending with the
source image are not used.

### Where the processing area image comes from

Areas are processed in the main computer vision panel, which is shared by all view windows.
It uses the shared geometry of the processing area (ROI) but takes pixels from the active view window if the presentation
provides an exact image for processing. So processing an area in window B continues the
workflow of that presentation, using its result.

In the view window settings, the **"Crop source:"** field has two options:

- **"From current presentation"**: the active presentation, the default;
- **"Always from the source image"**: explicitly bypasses the processed
  presentation.

The main panel does not accept a mask, a comparison image, a display-only transformation,
or a result that is outdated or not aligned with the source. In these cases applying is
blocked; the source image is not substituted silently.

The same field sets the source for an element's initial view, but the rule is different.
With **"From current presentation"**, exactly what is visible in the active view window is
saved. If a mask is active, the image series receives the mask together with the metadata of
its presentation and processing, although the mask still cannot be used as input for
processing an area. **"Always from the source image"** saves the source image.

## Quick start: one simple scenario

1. Select an area around the button or block you need on the Canvas.
2. In the panel's **"Operation"** list, choose for example **Segmentation (GrabCut)** or **Color (HSV)**.
3. To tune parameters, turn on **"Auto-recalculate result"** or recompute manually.
4. Click **"Run and save"**:
   - a result preview appears on the right;
   - a colored overlay (mask/contours) appears over the Canvas.
5. If the result suits you:
   - open **"Session, export, and additional actions"** and click **"Save processing results"** to write the mask to the current session;
   - if needed, click **"Add as elements"** in the **"Result actions"** block to turn the found areas into interface elements.

After that the new elements appear in the element tree and can be used in Screph Code and scripts.

## Main blocks of the panel

### Prepared tasks and shared settings

In the chain or graph editor, click **"Prepared tasks…"** and choose a task and a
scenario. The list depends on the program mode. For three of the ready workflows
there is a **"Shared scenario settings"** block:

- **Find regions by color → HSV mask and contours**: hue range,
  minimum saturation and brightness, cleanup size and contour area.
  Hue is given in OpenCV units, not degrees. The upper bound 180 covers
  the whole range; this form does not set a wrap across the color wheel boundary.
- **Find connected components → Threshold and connected components**:
  window and correction of the local threshold, object polarity, cleanup and region
  area. The number refers to connected regions: touching objects may
  remain one region. Connectivity is 8.
- **Extract text → OCR with cleanup graph**: local contrast and gamma
  before OCR. A configured OCR environment is required; how much text quality
  improves depends on the source image.

In the color and counting workflows, **"Cleanup size, px"** changes the mask opening
and the closing at the next step. A value of **0** turns cleanup off. Large values
may remove small details or join neighboring regions. Initial values
are a starting point; check them on your own image.

**"Open workflow"** transfers all settings into the editor's ordinary steps. Replacing
a non-empty workflow requires confirmation. Opening alone does not start processing;
run it with the regular command and check the result. You can edit any
steps. To return to the shared form, choose the same scenario again and click
**"Take settings from the current workflow"**. If the steps were changed manually or
the scenario version changed, the form says so and keeps your changes.
**"Initial values"** resets only the form fields; the workflow changes only
after you confirm opening a new workflow.

### Searching for an operation by task

In the quick add window you can search by purpose: for example,
`find icon`, `what changed`, `count objects`, `read text`.
Russian and English search words and the exact technical ID are supported.
For the main operations, the card explains the purpose, result and limitation;
the lack of a required environment is not hidden behind the operation being in the list.

### Template and reference image

In a graph, Template Match has a separate **Template** input, and Feature
Match, Before / After Diff and Align To Reference have a **Reference** or
**Before / reference** input (the reference image). Connect
the required image branch to it or set a file in the operation parameters.
A connected input takes priority over the file; if it is wrong or empty,
the operation reports an error. The size and source of the reference image may
differ from the main input within the requirements of the chosen operation.
When a file is used, its content is read again at each run: to
reproduce the result, keep the source file itself too.

### Tutorial example: how Canny thresholds change the result

To repeat it, take an image with two rectangles of different contrast
and select all of it. On the left is a rectangle with a strong brightness step, on the
right a low-contrast one. Choose **Edges (Canny)** in the operation list and turn off
auto-recalculation to see changing a setting and running processing separately.

1. Reset the parameters. Set the lower threshold to **20**, the upper to **40**, smoothing to **3**.
2. Click **"Run and save"**. The mask shows the edges of both rectangles.
3. Change only the upper threshold to **180** and recompute. The weak contour disappears,
   the strong one remains: raising the threshold requires a stronger brightness step.
4. Set the upper threshold back to **40** and recompute again. Both contours return.

![The Canny interface has thresholds 20 and 40 set; on the right is a black mask with the contours of two rectangles](../../images/demo-cv-methods-canny.png)

Canny settings and the mask for a test image with two rectangles.

This is an example of the effect of one parameter, not universal values for any
image. Changing a field does not by itself confirm a new result when
auto-recalculation is off. White lines in the mask mark edges, not filled objects.

The same actions are performed by a separate repeatable chapter `cv_methods` of the
general tour. It prepares the image and ROI before the demonstration, so it does not
replace the lesson on import or drawing.

### Practice: comparing edges on a photograph

On a photograph, evaluate both the useful edges and the excess details. The saved first
result helps compare it with the current one after changing parameters and recomputing.

![The Camera photograph shows the first and current Canny results; the current mask brings out the contours of the person, camera and background in more detail](../../images/demo-cv-practice-edges.png)

Comparison of the first and current Canny results on the Camera image.

The Camera, Coffee cup and Printed text photographs in the examples below and above are
taken from the built-in tutorial set. Their authors, origin and terms of use
are preserved in the [set notice](../../../screen_selector/cv/demo_assets/NOTICE.md).

### 1. Processing workflow

In the **"Operation"** list of the main panel, choose an operation (**Edges (Canny)**,
**Color (HSV)**, **Segmentation (GrabCut)**, **Segmentation (YOLO)** and so on) to work
with it on its own. There is no separate workflow type switch.
The **"No processing"** item turns processing off.

The **+** button to the right of the operation adds a step. On the first addition, the
current operation with its parameters becomes the first step of a chain. Further steps
are added at the end or after the card you worked with before opening
the list. Repeated presses of **+** add steps one after another and leave the list
open. It closes when the pointer leaves its bounds; from the keyboard
you can use **+**, **Enter** to choose an operation and **Escape** to close.
If an operation block is selected in a chain or graph, clicking a name replaces
the operation in that block after confirmation. Its position and the other steps are kept,
and the parameters are taken from the new operation. In a graph, compatible connections
are kept; a dialog reports the number of incompatible connections being removed.
The **"Don’t ask again"** checkbox is remembered after a confirmed replacement and
turns off further replacement questions. Cancel leaves the block and the setup
unchanged. Without a selected block, a normal choice turns on single processing.

If one enabled step remains in a chain, the panel returns to single processing with the
parameters of that step. If no steps remain, it switches to **"No processing"**.

The **"Chain"** and **"Graph"** tabs switch the view of the current workflow. They appear
after you choose an operation. If graph changes cannot be transferred to a chain
without losing data, the **"Chain"** tab is unavailable. After the graph is simplified, it is enabled automatically.
Operations that support only single processing have an unavailable
**+** with an explanation.

Common image operations, such as Canny, color masks, YOLO segmentation and OCR, are
available in every program mode. OmniParser and the analysis of interface and text layout
are shown only in General and GUI automation. The industrial mode has its own operations for
connected components and template matching. The special tools of a subject mode are
shown in that mode and in General.

Point prompt is a separate tool. You can use it alongside a single operation, a chain or a
graph if the current program mode has a suitable operation for it.

The row above the operation list contains:

- the **"Full image"** checkbox:
  - processes the whole frame at once;
  - especially useful for segmentation operations, for example **Segmentation (YOLO)**
    and **Segmentation (SLIC Superpixels)**;
  - after processing, lets you cut out segments by clicking on the Canvas;
- **"Frame trials"** with its settings;
- **"Variants"**: comparison of several setups.

Below the operation list is a short description of the selected processing.

### 2. Reuse

Under the operation description are the controls for reuse:
- the **"Parameter set"** drop-down list (values for one operation);
- the **"Save parameter preset"** and **"Import parameter preset"** buttons;
- the **"Export parameter presets"** button is in the **"Session, export, and additional actions"** block.

These are parameter presets of a single operation. A chain has a separate
collapsible block **"Workflow templates"**. Its user workflows
are stored in the library of the current Screph profile and are available to other windows
of the same profile, but do not become part of a project automatically. A workflow template
of another application mode is hidden and does not switch the mode implicitly.

A set of imported objects is written as a whole after checking. If one
of the new objects is damaged or writing fails, no partial set remains
in the library. Name clashes are checked ignoring case and extra spaces.
Simultaneous saving from different windows is protected by a lock. If the library
is temporarily busy, save again after the error message.

If the old and new libraries contain one name with different content,
automatic migration is blocked and keeps both versions; open
the library diagnostics and resolve the conflict manually.

### 3. Algorithm parameters

Parameters of a single operation are shown in the **"Step parameters"** block.
The set of fields depends on the selected operation.
Parameters of the same operation are saved separately for each program mode.

Typical parameters:
- thresholds and smoothing for **Edges (Canny)**;
- `H/S/V` ranges for **Color (HSV)**;
- morphology (`Open/Close/Erode/Dilate`) and contour filters (Area/Circularity) for operations that return a mask;
- model and detector parameters, for example `Model`, `Confidence` and `Classes` for **Segmentation (YOLO)**;
- **"Output views"**: **"Mask"**, **"Grayscale"** and **"Cutout"**. You can select several. The cutout shows the source image inside the mask. The choice changes only the representation of the result, not the mask itself.

If you are not sure where to start:
- first try **Color (HSV)** and tune only H/S/V;
- then gradually add morphology and contour filters.

### 3.1. Chain

A chain is for a predictable sequence:

1. Choose the first operation in the list.
2. Press **+** to the right of the following operations. The current parameters of the first
   step are kept. The **"Add step"** button in the editor also opens the extended
   catalog with descriptions of inputs, outputs and compatibility.
3. Click **"Parameters"** on a numbered card, disable an unneeded step
   or change the order. A new step is added after the selected one.
4. Click **"Run and save"**. Chain edits are saved in the draft automatically.

If all steps of a chain are disabled, automatic recomputation does not
start: enable or add at least one step. The same applies
to a graph with no operations: switching to the **"Graph"** tab shows
a hint and does not report a computation error.

After reopening, your current draft is kept;
a previously selected workflow template does not replace later manual edits.
Enabling and disabling a step immediately updates the warnings of dependent steps.
Opening the parameters window does not by itself change the draft.

If a disabled operation is no longer available in the catalog, its parameters are kept
in the draft. The card reports this; the step can be removed or replaced, and
enabling an unavailable method is blocked.

After a run, open **"Results"** next to the workflow. A chain and a graph use
a common **"Step results"** view: selecting a card or node shows its
result, and moving through steps in the view selects the corresponding workflow step.
The arrows and the step list let you study a run in order. Errors and steps without
an image remain in the list; their details are available in **"Data and diagnostics"**.

The list under the step name switches between its specific **inputs**, **outputs** and
saved preview. It shows only materials published when
that step ran. If an output was not obtained, the input is not substituted for it.
**"Fit"**, **"100%"**, the mouse wheel and dragging help examine
details. On hover you see the coordinates and RGBA values of the pixel. In the image
area, the **0** key fits the image and **1** restores 100% scale.

Turn on **"Compare"** and choose a second image from the same run.
The images are shown side by side, or one above the other on a narrow panel, each
in its own coordinate system. This is a visual comparison, without registration,
overlay or recomputation. When you edit the workflow, the view explicitly notes that it
shows the previous run. A new step without a result does not get another step's image.

Reduced images are marked with the original size; 100% scale and pixel coordinates
refer to the saved thumbnail. When the history budget is exhausted, the
step description is kept; the final result stays at full resolution.
The technical run inspector is opened by the **"Run details…"** button.

Cancel stops further steps of a chain or graph after the current
processing call finishes. A zero mask covers the whole image for the next step
and does not give it back the source pixels.

A chain draft and a graph draft each belong to a program mode. The panel shows the mode
of each draft and notes a mismatch with the current program mode;
an existing draft is not silently rewritten in that case.

On a mismatch, click **"Draft mode…"** and choose an action:

- **"Continue with current draft"**: changes nothing;
- **"Create for current mode"**: replaces the chain and the graph with the default
  chain of the current program mode;
- **"Convert compatible steps"**: transfers the chain and synchronizes the graph,
  but is available only when all steps exist in the target mode.

Before a run, the editor checks for unknown and incompatible steps, as well as
steps placed after an operation that must be the last one. After a step error, the dependent
part of the chain does not continue with the old mask or image. If saving the draft
failed, the current chain stays in memory, and
**"Retry save"** appears next to it.

If a draft was created by an incompatible program version, the editor keeps the original
record unchanged and shows **"Create new pipeline"**. After confirmation, this command
replaces the old draft with a new empty workflow.

### 3.2. Processing graph

A graph is for workflows with branches and several inputs that a simple list cannot express:

1. Choose an operation and open the **"Graph"** tab.
2. Use **"Add operation"** and **"Connect"** for the main workflow.
3. Configure the nodes and connect the final output to the single active
   **"Result output"**.
4. Read the status line and fix the problems that block the run.
5. Click **"Run and save"**.

Drag from the same output again to add a branch. If several inputs match,
drop on the intended connector. An input marked **×N** accepts multiple
connections. Each ordinary input accepts one source. Drag a connected
ordinary input to change its destination. To change the source, hold Shift
and drag from the output, choosing a branch if needed. Dropping on empty
canvas while reconnecting removes the connection.

An error in a branch that does not lead to the selected result or preview
does not block running a graph for single frames. Such nodes are marked **"Outside selected outputs"**;
their problems remain warnings. After you connect the branch to the selected
output, its errors must be fixed before a run.

Above the canvas, **"Fit to view"**, undo and redo are available. For navigation:

- `Ctrl+Space`: search and add an operation;
- `Space` and dragging, or the middle mouse button: pan the canvas;
- `Ctrl` and the wheel: zoom, `Ctrl+0`: fit the graph.

**"Auto-layout"** under **"Additional actions"** arranges nodes by dependencies,
takes card sizes into account and keeps pinned nodes in place.

If after dragging or resizing a card overlaps another one,
it moves to the nearest free place. When you add, copy and
paste, the operation or fragment also gets a free position.
A selected group keeps its relative arrangement,
and pinned nodes stay in place. Undo reverts the whole gesture in one step.
For overlaps in a previously saved workflow, use **"Auto-layout"**.

Alignment takes the real edges and centers of cards into account. If cards get in each
other's way, they are spread along the second axis, keeping the chosen alignment.
Distribution creates equal gaps between cards of different sizes;
when space is short, the row or column is extended.

The parameters of a single node are opened by the settings button in the card header
or through the context menu. The compact window has three ways to finish:

- **"Apply"** checks and saves the current parameters, updates the graph and
  leaves the window open for further setup;
- **"OK"** applies the current parameters the same way and closes the window;
- **"Cancel"** closes the window without applying the changes made after
  the last press of **"Apply"**. It does not roll back already applied
  changes; use undo in the graph history.

Applying the same values again does not create an extra history entry. If the
graph was changed by another action while the window stayed open, the editor
does not overwrite the new state and asks you to open the node settings again.
Invalid parameters are shown in a warning, and the window stays open
for correction.

The **"Additional actions"** button reveals editing, repair and checking commands
that are not needed for a normal run. The panel shows how the graph relates to the chain:
it matches the chain, is outdated, differs from it, or cannot be expressed as a chain. The
**"Rebuild from linear"** command replaces the graph with the chain; without this command,
local changes to the graph are not overwritten.

**"Apply to linear"** replaces the chain with the graph. If the conversion is exact, it is
performed at once. If it simplifies the workflow in a known way, the program shows a report
and asks for confirmation. A graph that cannot be converted without losing data does not
replace the chain.

Empty text after OCR is a valid result. If only a
text output is selected, the source image is not shown as its preview.
An operation that combines an image and a mask from incompatible coordinate systems
does not run: the error names the problem inputs. The mere difference between RGB and
grayscale is not such an error.

#### Masks, blending and data fields

Choose how to combine the branches.

- **Mean of images** accepts one or more images on `images`. All branches
  have equal weight. Pixel values 15, 45 and 105 yield 55.
- **Maximum of masks** accepts multiple masks on `masks`. It keeps the highest
  value at each pixel, preserving intermediate levels. Both operations use
  every active connection. Inspect each input in the step results to locate
  a failed branch.
- **"Mask operations"**: union, intersection, subtraction A minus B
  and exclusive OR. Connect both masks; the example in the form shows which
  white regions are kept. For subtraction, the A/B order matters. A black mask
  is a valid result.
- **"Blend images"**: a slider and an exact share of image B in percent.
  The shares of A and B are shown under the form. Both inputs are required, including at 0 and
  100 %. The images must have the same size and format.
- **"Extract value"**: selection of one number, text, boolean value
  or `null` from a **"Data"** output, for example from Python or a measurement.
  Connect this output to the next condition or to the result.

For masks and blending, both branches must come from one source
in the same coordinates. If one branch changes the size or area of the
image, align the geometry first. An error is not replaced by another input.

In the **"Extract value"** and **"Data: condition"** settings, the
**"Result fields"** list shows a sample of the fields of the connected step after a
run: path, type and value. For example, `/measurements/0/value` selects
the value of the first measurement. Choosing a field fills in the path and does not start
processing. After the workflow changes, the result structure may differ;
if needed, the path can be entered manually. An empty path means the whole
value; `~1` in a field name means `/`, and `~0` means `~`.

**"Expected type"** checks data without conversion: the number `0` and
boolean `false` are different; `null` differs from a missing field.
For text and boolean values, the condition offers equality and inequality.
To process a whole array or compute your own formula,
use a Python operation with declared inputs and outputs.

You can start with the ready fragments **"Intersection of two masks"** and
**"Blending with the processed image"**. Ready fragments are opened with the **"Snippets"**
button under **"Additional actions"**. These two work without downloading models and give
a workflow whose parameters can be changed.

#### Nested workflow and reuse

A **"Nested workflow"** combines several steps into one block with clear
inputs, outputs and parameters. The settings show the name and version;
exposed parameters, for example gamma, are changed right in this form.

Open the workflow editor, connect the operations to **"Result output"**, then
on the **"Inputs, outputs, and parameters"** tab set the port labels and mark
the parameters to be set from outside. An additional input is created by the
**"Nested workflow input"** operation. Port names are entered in Latin letters, labels may
be in Russian. An interface error stays visible in the editor until fixed;
cancel closes it without applying changes.

A new version is applied to the block being edited. Already inserted instances
keep their versions. The commands for saving a fragment and loading a version let you
move a workflow to another graph; an independent copy gets its own version
history. Updating a library file does not by itself change a graph. Python with its
declared ports can also be used inside such a workflow.

For the first run, add the ready fragment **"Correction with a nested workflow"**.
It works without models and lets you check the external gamma parameter.

#### For each found object

Connect an image and a list of objects to **"For each object"**. The block
crops the image by each object's box, runs the selected nested
workflow and collects the results. The settings define the padding in pixels, the maximum
number of objects, the time and the behavior on error: stop, or record the object's error
and continue. To select the best objects or reduce their number,
put an **"Object filter"** before this step.

The **"ROI results"** output contains rows with the object ID, index, area,
status and obtained data. An empty object list gives an empty table;
an error of one object is visible separately. The coordinates of each area are saved
together with the result. For its own computation, Python can read the
`item` input of type **"Data"** inside the workflow: the object, its ID and area are there.

The fragment **"YOLO → process each object"** shows the full route with
a filter. It needs an available environment and a YOLO model; the area processing
mechanism itself also works for objects from other operations or Python.

#### Bounded repeats

**"Repeat processing"** passes the obtained image to the next pass of the
workflow. Set the maximum number of repeats and the time. To stop based on data, add a
`values` output to the body and turn on the condition: field path, expected type,
comparison and value. Without this output the condition field is unavailable. The maximum
number of repeats always applies; you do not need to connect the graph in an arbitrary cycle.

The `item` input inside the body contains the iteration number `index` from zero and the
previous data `previous`. An example without models is **"Three processing repetitions"**.
The time limit is checked between steps: a synchronous CV method already
running may finish later than the specified time.

#### Checking an output and linking a table with the image

Select a step in the graph and click **"Inspect output…"**. In the separate window,
choose a port and click **"Recompute output"**. Its dependencies are run
on the current panel input. Here you can cancel the run and view
intermediate images, tables, nested calls and errors. The result of
this check is not applied to the project and does not replace the main result.

Viewing a step or table row uses the recorded run. A new computation
starts only by the button; past results do not serve as a cache. After the
input, setting or output changes, the shown result is marked as a past
run. In the frame trial or variant comparison workspace,
its own recompute command is used.

Selecting an object row or ROI highlights its box on the preview, including
after a table search. If the source or coordinates do not allow
matching the row with the image, the inspector explains why there is no highlight.
Selecting a row does not create a Canvas box and does not start processing.

### 4. Auto-recalculation and the processing agent

**"Auto-recalculate result"** updates the result when parameters, the
workflow or the input image change. The **"Run and save"** button starts processing
manually; in the large viewing window, **"Compute"** calculates the result without saving it.
For heavy operations you can turn auto-recalculation off. You can also keep it on and check that
**"Consider computation cost"** is selected in the **"Additional processing settings"** block; it
is on by default. A costly computation then waits, and a **"Calculate now"** button appears beside
the box for two minutes.

The processing agent selects an operation and its parameters with a model. The agent must be
turned on in the application settings. Its buttons are at the top of the tab:

- **"Processing Agent"** opens a chat for the selected box. Describe what needs to be found
  or selected. The model and the agent engine are chosen in this chat. Opening the chat
  does not send anything.
- **"Auto-tune processing"** immediately sends the image of the selected box without a message.
  The result appears in the panel.
- The gear opens **"Processing agent settings"**.

While the agent works on a box, you can keep working on the Canvas and keep writing in its chat.
A message sent during the work does not interrupt it: the agent reads the message at its next step
or right after the present answer. Until then you can change or withdraw it. The **"Stop"** button
is next to the send button. After a stop, an error or a restart the agent starts nothing by itself:
waiting messages are sent with the **"Continue"** button or together with a new message.

The answer and processing result are saved in the original box. Select it again
to view the result and change the settings. Another selected box does not
receive this answer. If the original box or its processing changed while
waiting, the stale answer is not applied.

The agent settings control what happens to new boxes:

- **"Use current workflow for new boxes"** applies the current operation or workflow with its
  parameters to each new box, runs the computation and saves the result in that box. The agent
  is not involved. Selecting an existing box or changing the frame does not start it.
- **"Configure new boxes with AI"** lets the agent select an operation and parameters for each
  new box. It is available for a single operation and for **"No processing"**; a chain and a
  graph are not changed. The agent chat opens after the main annotation of the box is finished.
- **"Request a message for a new box"** makes the chat wait for your description. If voice input
  is ready, dictation starts. If this option and message repetition are off, only the image of
  the new box is sent.
- **"Repeat message for new boxes"** sends the text from the **"Message to repeat"** field
  without asking. The text can be up to 4000 characters long. While the option is on, this
  field receives the last message sent from a box chat.

  The request pinned in the menu of the **"VLM build"** (**"VLM + voice"**) button of a chain is
  a different text: chat messages do not change it. For a new box it appears in the chat input
  field, and you decide whether to send it or change it.
- **"Include descriptions of all project boxes"** adds descriptions of the other boxes to the
  next request sent with **"Auto-tune processing"**.

### 5. Overlay

In the main ROI panel, the "Overlay" block controls how the result
is shown over the image:
- the **"Overlay transparency"** slider (α);
- the **R/G/B** fields: the overlay color;
- **"Contour thickness"**;
- checkboxes:
  - **"Show overlay"**: turns the overlay on or off;
  - **"Mask fill"**: fills the inside of the mask with color (otherwise only contours are visible);
- the **"Overlay color"** button for choosing a color;
- the **"Clear overlay"** button, which removes the overlay from the Canvas.

If the overlay gets in the way of seeing the source image, temporarily clear the "Show overlay" checkbox.

Do not confuse this overlay with the image of a working presentation. In an adjacent view
window the mask or result is shown on its own, and the display modes
"Grayscale", "Inverted" and "False color" are chosen in the settings of that window.

### 6. Session and saving

The row at the top of the tab contains:
- **"Run and save"**: starts processing and saves the result;
- **"Reset parameters"**: restores the initial parameters of the operation;
- **"Auto-recalculate result"**, undo and redo.

The **"Result actions"** block under the preview:
- **"Add mask to results"**: saves the mask to the element's image list;
- **"Add as elements"**: creates interface elements from contours. The list next to it sets their shape: polygon or rectangle.

The **"Session, export, and additional actions"** block:
- the **"Session"** field: the name of the current CV session (for example, `cv_session`);
- the **"Recent"** drop-down list: quick choice of recently used sessions;
- **"Save processing results"**: writes the current result to the CV session;
- the **"Segment saving"** block: a list of saving modes (each has a tooltip with a description), the **"Save segments"** button, the **"Color for each segment"** checkbox and the **"Configure segment colors"** button;
- buttons for exporting the result, the mask and parameter presets;
- the **"HSV eyedropper"** button with its tolerances.

The **"Auto-recalculate result"** checkbox
recomputes an unsaved result after changes to the parameters or structure of an
operation, chain or graph, to the material of the current source, or to the processing mode.

Simply switching between objects does not start CV: for each object, the
current state of its own ROI analysis history is restored,
including undo/redo availability. The
**"Run and save"** button stays active because automatic
recomputations do not write the result to the project and history.

### 7. HSV eyedropper

The eyedropper makes choosing H/S/V ranges easier:
- set the ΔH/ΔS/ΔV tolerances and click **"HSV eyedropper"**;
- click the color you want in the preview area. The panel fills in the H/S/V ranges and recomputes the result;
- to cover several colors, click each of them with Shift held, then run the processing;
- click **"Run and save"** to save the result.

If extra regions appear after that, reduce the ΔH/ΔS/ΔV tolerances and repeat.

## Typical scenarios

### Adaptive threshold

Compare the first and current results on the same small characters and
lines: the local threshold should keep the details you need without extra background.

![The Adaptive Threshold window shows the source image with drawn characters and lines, and below it two local threshold results](../../images/demo-cv-practice-threshold.png)

Comparison of adaptive threshold results on an image with characters and lines.

### Finding an object by color

1. Select an area around the object.
2. Choose **Color (HSV)** or **Color Mask (KMeans)**.
3. For **Color (HSV)**:
   - turn on the eyedropper and click the color you want;
   - adjust H/S/V manually if needed.
4. For **Color Mask (KMeans)**:
   - set `K` to 3 and click "Run and save";
   - remove noise with morphology and contour filters.
5. Save the result and add elements if needed.

![The photograph shows a cup with a saucer and a spoon; below are the first and current results of the HSV mask](../../images/demo-cv-practice-color.png)

The HSV color mask selects pixels by range; it does not recognize an item as an object.

### Segmenting objects on the whole image (YOLO)

1. Choose **Segmentation (YOLO)**.
2. Turn on **"Full image"**.
3. Choose a local segmentation model and set the confidence threshold (default 0.5). Leave the classes field empty to use the model’s own labels. A comma-separated list replaces its vocabulary and requires a model that supports `set_classes`.
4. Click "Run and save".
5. Hover over objects on the Canvas and click to cut out segments.
6. In the **"Segment saving"** block, choose a mode and click **"Save segments"**.

### Separating an object from the background (GrabCut)

1. Select an area around the object.
2. Choose **Segmentation (GrabCut)**.
3. To see the cut-out object, select **"Cutout"** under **"Output views"** in **"Step parameters"**.
4. Set the number of iterations and morphology.
5. Click "Run and save".
6. If the result suits you, save the mask or add elements.

### Video CV and temporal graph

Video CV analyzes media and timelines already loaded into Screph and is not an
environment for controlling a camera, device or production line.

1. Load a video or image sequence on the **"Capture"** tab. On the "Computer vision" tab,
   open the **"Video CV"** group in the **"Mode tools"** block.
2. Choose an analysis method in the **"Provider"** list. To use your own graph, choose
   **"Temporal / Video"** in the **"Execution"** field of the graph editor, and then the
   **"Configured processing graph"** provider.
3. Set the frame range and direction. **"Frame stride"** and **"Processing resolution"** are
   under **"Advanced run settings"**.
4. For a tracker, click **"Use current ROI"** to set the starting area. This area, the analysis
   area and the exclusion areas belong to the current frame and source; after a change,
   set them again.
5. Click **"Analyze range"**. After cancellation, a late result is not published. Missing
   frames, breaks in timestamps and a change of the live source are shown as problems.
6. View the run and its observations. To transfer a track to the annotation, click
   **"Prepare track apply"** and then **"Apply track to markup"**. You can also use
   **"Export JSON"** or **"Export annotated video"**.

If an external source is reloaded or reconnected during a run, processing starts a new
segment. Already saved frames keep their identifiers.

## Performance tips

- Turn off "Auto-recalculate result" for large images and heavy operations, such as YOLO segmentation and superpixels.
- Turn on "Full image" only when you really need to process the whole frame.
- With many segments, start with coarse filters (minimum contour or component area), then refine.
- For comparison, keep the source image and the result in two linked view windows; this takes
  fewer resources and is clearer than creating extra overlays.

This guide complements the built-in tooltips in the panel. See also:
- [YOLO models setup](../../../vision/cv_algorithms/YOLO_SEGMENTATION.md);
- [OmniParser setup](../../../vision/cv_algorithms/OMNIPARSER.md).
