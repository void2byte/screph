# ML module user workflow

## Before the first run

1. When the dataset is ready, click **"Start training"**. Training uses `ml.runtime`,
   a separate environment with PyTorch and TorchVision. If it is ready, the launch
   check continues immediately. Otherwise the **"Model training environment"** window
   opens. It checks only `ml.runtime` and offers a local pack it found, a manual path
   to a ZIP or an unpacked folder, or a download with a signature check. The dataset
   is already saved by then and does not change. The package list and diagnostics open
   with the **"Advanced ML environment settings…"** button. You do not have to prepare
   the environment in advance. To check it manually, open the **"More actions"** menu
   (an icon button in the top row of the tab) and select
   **"Prepare training environment…"**. If the environment is ready, Screph checks it
   again without opening the window.
2. If needed, open **Settings → Training settings** and choose the default values:
   - **"Executor"**: **"On this computer"** (`local`) or
     **"Ray cluster · experimental"** (`ray`);
   - **"Local process"**: **"Background — Screph can be closed"** (`detached`) or
     **"Bound to Screph window"** (`attached`).

   Click **"Save settings"**. For an ordinary local run, keep the initial values.

## Entering the module

### Layout

In the wide bottom dock panel **"Image workspace"**, select the
**"Datasets and training"** tab. The dataset and annotation are on its left. Three
pages, **"Start"**, **"Results"** and **"Model"**, are on the right. You can drag the
boundary between the columns; each side scrolls independently. The **"Next step"**
block is at the top of the selected right page and scrolls with it.

When you open the tab for the first time, the dock panel grows to fit its contents, to
at least about 60% of the window height, as far as the space needed by Canvas allows.
When you go to another tab, the previous height returns. If you changed the height
yourself, it is kept on all tabs.

During a run, the progress, the current stage and **"Stop"** stay visible below the
right pages. In advanced mode **"Start training"** is also below the "Start" page; if
a repeated run is blocked, the reason is shown under the button. In simple mode you
start the run from the "Next step" block. Errors and messages appear in one training
status line on all three pages.

The "Results" page shows the metrics of the current candidate first, then the final
check (in advanced mode), then the run history and comparison. Hover over a cell to
see the full metric name and value.

Annotation tools are collected into short groups in the left column: select and
rectangle for object detection; select, polygon, brush and eraser for segmentation.
Marking an image as empty, undo and redo are next to them. Hover over an icon to see
the name of the command. Thumbnails keep their full height while the images are still
loading.

Selecting the tab activates training tools on the existing Canvas. It does not create
a second Canvas and does not add ML buttons to the **"Tools"** dock panel. The usual
Selector tools, area creation and the **"Computer vision"** tab work with the same
document.

Changing the interface language updates the labels without reopening the workspace.
The selected dataset, model, training parameters and your own names are kept.

### Display mode

The **"Interface:"** list on the right of the top row sets how much is shown:

- **"Simple"** is the default. It shows one current **"Next step"** block, the
  **"Add data"** menu, three sets of training parameters (**"Quick"**,
  **"Balanced · recommended"**, **"Thorough"**) and only the results and model actions
  that apply now. The main text on a thumbnail is the class or status; the file name
  is in the tooltip;
- **"Advanced"** shows separate import commands, annotation import and dataset export,
  epochs, batch size, learning rate, data split, seed, pretrained weights,
  augmentations, executor, local process, Ray and the full training configuration.
  History, comparison, final evaluation and model inspection are always shown.

The choice is saved in `learning.workspace.display_mode`. It changes only the view:
the dataset, experiment and run stay the same, and the model input preview before
training remains mandatory.

### Choosing a model

The **"Trainable model"** block is the same in both modes. First choose the
specialization: compact and fast, general-purpose, higher accuracy or real-time. Then
choose the model. The list depends on the task. By default, training starts from
pretrained weights; the **"Pretrained weights"** checkbox in advanced mode controls
this. The set of training parameters defines the duration and size of the experiment
and never changes the model. The `?` next to each row explains what the group or model
is suited for and what resources it requires.

**"Advanced catalog…"** opens a list of all models of the current task that are
available in the program mode, with search and help for each group and model. You can
keep working while it is open. The recommendation marks in the catalog and in the main
selection are the same.

**"Add model…"** opens the same list with the cursor in the search field. Select a
model, click **"Add to primary selection"** and continue with the usual run. You can
add any model of the catalog that is not yet in the main selection of the current
program mode. This command does not import weights files. Arbitrary `.pt/.pth` files
cannot be connected here: Screph accepts only models with a verified adapter, official
weights, preprocessing and release.

In UAV mode classification is not available yet. An already selected model is kept, and
the catalog explains the reason and suggests returning to General or choosing a
detection or segmentation dataset. You can still create a new dataset: the wizard
offers detection and segmentation. Import and annotation of an open classification
dataset remain blocked.

### Tutorial example and help

**"Tutorial example"** opens an editable copy of the Flowers mini set. It is available
in General, including when a detection or segmentation dataset is open.
**"Tutorial comparison: 2 runs · F8"** in advanced mode performs two short training
runs on this set one after another. In simple mode, open the tutorial example and click
**"Start training"** in the "Next step" block to perform the same two runs.

The small `?` button next to a dataset, tutorial example, run, results or model release
opens short help about that stage. Hovering over an ordinary button shows a tooltip.
For an unavailable command the tooltip lists the missing conditions, for example a
selected dataset, a ready environment, classes or approved annotation.

The information icon next to the "Datasets and training" tab opens a short description
and links to demonstrations. One of them shows importing and checking a classification
dataset. Demonstrations use a separate tutorial project; you can read the help without
starting them.

### Training environment

The **"The dataset is ready for training"** label refers only to the data. PyTorch may
still be missing: the data and the training environment are checked independently.
Click **"Start training"**: if `ml.runtime` is not ready, Screph opens the
**"Model training environment"** window. It contains only what training needs, without
OCR, video, voice and other components.

The window shows the state of `ml.runtime`, the selected pack source and one main
action. You can paste a path or select a ZIP or a folder; **"Auto"** restores automatic
selection. When running from source, Screph first looks for the project file
`.build/runtime-dependency-packs/Screph-ML-Runtime-Pack-ml.runtime.zip`, then for a
configured or previously downloaded pack. It offers a download only if there is no
local pack.

The state is one of: not checked, checking, not ready, downloading, installing, ready
or error. The window does not block Screph and shows progress during checks and
installation. After a successful installation it closes by itself. If the download,
check or installation of packages fails, a separate non-blocking notification shows
the original reason and the path to the installation log, if one was created. A
repeated failure updates the open notification.

### Datasets that cannot be opened

If the project contains a dataset draft with an outdated or damaged schema, Screph
skips it and does not convert it automatically. The status bar shows the reason and
the required version once. Create the dataset again.

### Capture timeline

The shared Capture timeline is above the tabs. On "Datasets and training" it marks only
the frames with Canvas elements that were added to a dataset and assigned to a class.
Importing an image without such annotation adds no mark. On the **"Computer vision"**
tab the dataset marks are hidden. Switching tabs keeps the selected frame and
intervals.

By default, previews expand on hover. The arrow button in the dock panel header
(**"Collapse timeline"** / **"Expand timeline"**) hides or restores the timeline
completely. The timeline does not change the dataset contents or a saved dataset
version.

### Model training agent

The **"Agent"** button in the top row of the tab opens the separate
**"Model training agent"** window. It is available in both display modes and does not
block other work. Before the first use:

1. On the **"Agents"** settings page, turn on **"Enable Screph agent"**.
2. On the **"Model connections"** settings page, turn on **"Models by task"** and select
   a model for **"Model training assistant"**.

If no model is assigned, Screph shows the reason and does not use the model of another
chat.

The agent explains summary data about the training and validation parts of the current
dataset and the selected training configuration. Images, annotations, paths and the
locked test set are not passed to this chat. You cannot start training or change data
from it. If the dataset is empty or not fully annotated, the summary is unavailable.
**"Refresh"** reads the current state after changes.

## The short path from data to model

Wait for a running import to finish before starting training. During preparation and
training, you cannot change the dataset in the panel, with the top row commands or on
Canvas. You can switch tabs: the model input preview waits until you return and confirm
the run. After a stop or an error, editing is available again.

1. On the **"Datasets and training"** tab, click **"New dataset…"**.
2. Enter a name and, if you like, a short description: which images belong to the
   dataset, what counts as a class or object, and what the data is for. You can dictate
   the description with the voice input button. It is shown later in the tooltip of the
   dataset list.
3. Specify the goal:
   - **Categorize images**;
   - **Find and count objects**;
   - **Select exact object shapes**.
4. Select the source: individual images, a folder, Capture/Timeline frames or, for
   detection and segmentation, annotated images. If an object is selected on Canvas,
   **"Current annotated frame or ROI result"** is also available. When the wizard is
   opened from a command that already sets the source, this step is skipped.
5. Add the classes you already know, or leave the list empty. You can add new classes
   from the dataset panel at any time.
6. Annotate the images and set the final state of each: annotated, empty scene, needs
   review, approved or excluded.
7. Follow the **"Next step"** block. Choose a model and, in simple mode, a set of
   training parameters and a device.
8. Click **"Start training"**. If `ml.runtime` is not ready, Screph opens the
   environment setup. Then it checks the environment, data, split and weights, fixes
   the dataset version and run settings, and shows **"Model input preview"**. Training
   starts only after you check the preview and click **"Start training"** again.
9. On the **"Results"** page, review the metrics and errors. If necessary, go back and
   correct the annotation on the same Canvas. In simple mode you can release the
   candidate right away; it then has only validation metrics. In advanced mode you can
   first run the final evaluation on the locked test: images set aside before training
   and not used in it.
10. On the **"Model"** page, select the released model and export it if needed. In
    advanced mode you can check it in the **"Run and inspect"** window. Click
    **"Model profile…"** and describe the model, its place in the program, its input,
    the use of its output and the behavior under uncertainty. If the coding agent needs
    the model, turn on the corresponding checkbox.

Training starts only if there is enough data:

| Task | Required for training | Required for the final evaluation |
|---|---|---|
| Classification | at least two classes; a class for every image; at least two independent sources in each class | at least three independent sources in each class |
| Detection and segmentation | at least two annotated images; every image annotated or marked as empty; each class in at least two independent sources | each class in at least three independent sources |

An independent source is a separate image, video or Capture session. Excluded images are
not counted. The "Next step" block lists what is missing, including classes without
images.

The creation wizard has at most three pages: **goal and description → source → classes**.
The split and readiness are checked before training starts.

## Adding data

### Files and folders

Screph first builds an import plan and shows problems: unsupported files, duplicates and
suggested classes. After you confirm, the images are copied to the project storage. The
dataset no longer depends on the source files.

### Capture and Timeline

Select a frame range and step. Screph keeps the origin of the frames and puts close
frames of the same source into one split group. Nearly identical images therefore do not
end up in both the training and the validation or test parts.

After the import you can annotate the remaining images with **"Annotate with AI…"** or
extend the dataset with **"Generate images…"**. Both commands are described in
[Annotation and augmentation with the assistant](#annotation-and-augmentation-with-the-assistant).

### Current image and existing annotation

On the **"Datasets and training"** tab, click **"Add current image/annotation…"**. In
simple mode this is **"Add data" → "Current image or annotation…"**. The result depends
on the Canvas selection:

- nothing is selected: the full Canvas image is added;
- an element or feature is selected: Screph asks for its class in a small menu and adds
  the area as ready annotation.

For classification, the selected area becomes a separate cropped sample. This lets you
assign different classes to several objects of one frame. For detection and segmentation,
the full frame is saved and the area becomes a box or mask; further areas of the same
source are added to the same sample. In both cases Screph saves an unchangeable record of
the source and the exact coordinate transformation (`FrameTransform2D`). Later editing of
the shape in Selector does not change the annotation already saved in the dataset.

The quick path is in the **"Create"** list of the **"Tools"** panel:

- **"Region → dataset"**. A bar above Canvas shows the current **"Dataset:"** and
  **"Class:"**. The next shape is added to the highlighted dataset with the highlighted
  class. The class is remembered separately for each dataset in the project session. You
  can change it in the list or with the **"Find / add…"** button;
- **"Area → processing → dataset"**. Screph asks for the class right away and opens the
  area on the **"Computer vision"** tab. Configure the processing and click
  **"Run and save"**. The saved result is added to the selected dataset and class with the
  status **"Needs review"**. Classification receives the processed image; its transparent
  background is filled with a fixed color. For detection and segmentation, the full source
  frame is kept, and the box or exact mask is taken from the result mask.

If there is no dataset, the creation wizard opens over the current work without switching
to the training tab. The source is already set to the current selection, so its page is
skipped. It is enough to add the class of the current area.

If no class is selected yet, a small menu opens near the cursor. Click a class to apply it.
Typing in the **"Find or add a class…"** field leaves only the matching names; Enter
creates and selects a new class.

The quick path keeps the full source and the created areas on Canvas, and the sample
appears in the dataset list. The areas have dash-dot frames in the color of their dataset
and labels with the dataset and class names. No intermediate crop is added to
`image_series`: pixels are read from the full source or from the saved processing result.
If a processing result has no complete source record or exact coordinate transformation,
Screph refuses to save it to the dataset and does not substitute an ordinary PNG file.

When you open the "Datasets and training" tab, Canvas may show the last annotated full
image of the dataset or, if nothing is annotated yet, its last full image. Excluded samples
and processed crops are not opened automatically. If there is no suitable image, the
project Canvas stays unchanged. A single click on a thumbnail does not switch Canvas; a
double click opens a read-only preview in a separate window. To edit the current thumbnail,
click **"Open selected on Canvas"**. In classification the button is available when the
current thumbnail is part of the selection; class assignment applies to the whole
selection. In detection and segmentation, **"Next unannotated"** also opens the sample on
Canvas. When you leave the tab or select an ordinary tool, the original Canvas source and
all project objects are restored.

The quick path complements the import commands of the tab; all of them remain available. If
you cancel the dataset selection, the created Canvas element is kept.

### Existing annotation

Use **"Import annotated images"** in the creation wizard or **"Import annotations…"** in
advanced mode.

- Detection: COCO or YOLO with a Screph manifest.
- Instance segmentation: COCO; RLE masks are preserved without loss. Polygons are accepted
  only if you agree to convert them to masks.
- Classification: import of a separate annotation file is not provided yet; assign classes
  in the dataset panel or derive them from the folder structure.

### Annotation and augmentation with the assistant

Open a dataset with classes and click **"Annotate with AI…"**. The **"Dataset assistant"**
window opens. Select unannotated images of the dataset or Capture/Timeline ranges, the
classes, the region shape and the annotation model. The shape is not used for
classification. For the timeline you can set the frame step; without selected ranges the
whole source is used. Stop the recording first.

After you click **"Send images for annotation"**, the model receives the full images and
examples of the selected classes. Review the results, mark the suitable ones and click
**"Apply selected results"**. An empty answer does not prove that there are no objects. You
can also start this process from the agent chat; the results are reviewed in the same
window.

Each result shows the original image name; the tooltip also contains the dimensions and
sample ID. This lets you match a proposal to a frame without opening the file again.

Applied results are added to the dataset with the status **"Needs review"**. Check each
sample and approve its annotation separately. Frames of one sequence keep a common source
for data splitting, so additional neighboring frames do not replace an independent source.
If a run is blocked because all images belong to one source group, add independent sources.
This rule prevents nearly identical images from appearing in different parts of the split.
You can export COCO/YOLO and save the project regardless of training readiness.

**"Generate images…"** opens a separate task with its own model choice and a description of
the required images. After review, the accepted images are added without labels and are
marked as synthetic. A connection through a Codex account supports annotation only; for
generation, select an API model that supports it.

## Working on the shared Canvas

The usual Selector/ROI tools remain in the **"Tools"** dock panel, and the ML tools are on
the **"Datasets and training"** tab. They work with one Canvas and one document. Select a
tool before you start drawing. A gesture belongs to the tool it was started with until you
release the button or cancel: changing the tool or source in the middle does not hand it to
another module.

One object on Canvas is active; it is separate from the set of selected objects. A click, a
click with a modifier key, a selection frame and context actions follow the same visibility
and source rules. You can inspect a locked object. When you move several objects, Screph
checks the whole move first and performs it as one operation that can be undone. You can
view and link a frame from another source; to edit its geometry, open that source first.
F6 switches the elements shown on Canvas: current image, selected images, all images.
Shift+F6 shows or hides dataset elements of other images. The status bar and context actions
show the current intent, dataset and class, source, and the available update and delete
actions. Filters and labels explain why an object is shown or hidden.

### Classification

Select one or several images and click a class in the panel. No geometry is created on
Canvas for this task. The other buttons go to the next image without a class, exclude an
image and set its review state.

### Detection

1. Select the class of the new object.
2. Turn on **"Box (R)"** in the dataset panel. In advanced mode the same tool,
   **"ML · Rectangle"**, is also in the top row of the tab.
3. Outline the object on Canvas.
4. If needed, select the box, then change the class, refine the coordinates (in advanced
   mode) or delete the object.
5. If there really are no objects, click **"No objects in the image"**. A sample without
   this mark is considered unannotated.

### Instance segmentation

Available in both modes:

- mask selection;
- polygon;
- brush and eraser;
- a new separate mask with the brush.

Available in advanced mode:

- positive and negative points and a prompt box;
- model proposals that you review;
- mask propagation to neighboring frames.

A proposal becomes dataset annotation only after you accept it; you can also reject or
correct it. The saved result is an exact binary mask in the coordinates of the source
sample.

Points and the prompt box use a separately installed and verified MobileSAM model. To
propagate a mask along Capture/Timeline frames, choose OpenCV optical flow or SAM 2.1 Hiera
Tiny. Their status and installation are shown in the segmentation panel. Neither method can
approve a proposal or replace saved annotation by itself.

## One area for several processes

A Selector area can be the source of:

- ROI analysis;
- a dataset sample, through explicit import;
- a sample created from a saved processing result.

These results refer to the source area but are independent of it. Changing the area creates a
new revision of its geometry; the earlier processing result and an already created dataset
version stay unchanged.

## Checking annotation quality

Before training, distinguish four actions:

- **"Needs review"**: the sample stays in the review queue. The button is shown in advanced
  mode;
- **"Approve annotation"** (**"Approve"** in classification): a human has finished the
  review;
- **"No objects in the image"**: the image is annotated as an empty scene;
- **"Exclude from training"** (**"Exclude"** in classification): the sample is stored but
  not used in training.

Excluding an image resets its review status. After restoring it, check the image and, if
necessary, approve it again. The assigned class is kept.

![The dataset shows two images with the class "Square" and two with the class "Circle"; the action to start training is available separately](../images/demo-datasets-labeled-examples.png)

Four tutorial samples are annotated with two classes; training has not been
started yet.

Double-clicking a thumbnail opens a separate image view.
This window does not change the annotation; Escape returns to the panel.

The image comes from the repeatable demonstration
**"Classification dataset: import and validation"** (`demo.datasets`). It shows creating a
set, importing files and a folder, skipping a duplicate, viewing, assigning classes, bulk
review, excluding and restoring. Four synthetic images demonstrate data preparation;
training and model quality evaluation are not performed.

To correct model errors, click **"Correction draft"** in the errors on the "Results" page.
Screph creates a linked draft and opens the first erroneous sample with the required tool on
the same Canvas. **"← Previous error"** and **"Next error →"** move through the list.
Corrections create a new revision and do not change the completed run.

## Training and returning to work

By default training runs with the executor **"Local"** and the local process
**"Background"** (`detached`). After starting it you can close Screph: a separate supervisor
process continues the run and writes its state to the project. When you open the project
again, Screph connects to the run record and shows the result.

With **"Attached to Screph"** (`attached`), the same supervisor is a child process of Screph
and stops together with it. The training itself is the same in both cases.

If you close the work window while a local operation is active, Screph first requests a stop
and waits until the resources are released; the interface keeps working. If the release is
not confirmed, a non-blocking window offers **"Retry release"**. Closing the original panel
does not lose this operation. A background run that has already started continues after
Screph is closed. This behavior was checked when running from source; the check does not
mean that the Linux ML environment is ready or that an earlier Runtime Pack is up to date.

**Ray** is experimental and is available only for classification in General mode. It is
intended for a separate machine or cluster and requires a preconfigured Dashboard URL,
shared exchange folders and Ray storage.

If a local run was interrupted, the **"Interrupted training"** block shows the last complete
checkpoint. Click **"Resume training"** to continue in a new attempt. Screph never restarts
training automatically.

After successful completion, **"Start training"** becomes unavailable for the current data
and settings, and the reason is shown next to the button. Change the annotation or contents
of the dataset, the training configuration, split, device or executor, and the button becomes
available again. After an error, cancellation or interruption you can repeat the run without
changes.

## Checking a training result or a released model

Switch the interface to **"Advanced"** and open the **"Model"** page. In the model inspection
block, set the confidence threshold and the device, CPU or CUDA. Then:

- to check the result of the latest training, click **"Check candidate"**. You do not have to
  release it first;
- to check a released model, select it in the **"Model"** block and click **"Check model"**.

Screph verifies the manifest of the selected model and opens the **"Run and inspect"** window.
The window is bound to this model, its task and the current state of the project. Select a
local image or video, or the current Capture monitor or region. You cannot change the model
file, manifest or digest there. There is no automatic device choice: if CUDA is unavailable,
the check ends with an error and does not switch to CPU.

This is an interactive preview. It helps to see the behavior of the model on new frames, but
does not use the locked test and does not create quality metrics or evaluation evidence.

## Handing a finished model to the coding agent

The handover uses four explicit states:

| State | What it means |
|---|---|
| Candidate | the result of a particular run; not yet released as a project model |
| Released model | the unchangeable checkpoint, model card and evaluation evidence are registered in the project |
| Primary model of a task | this released model is selected as active for classification, detection or segmentation |
| Included in the application program | inclusion is explicitly turned on in the application profile of the primary model |

**"Release candidate…"** creates a new released model and makes it primary for its task. In
the "Next step" block the same action is called **"Release model…"**. It is enough to check
the name and confidence threshold; the description and intended use are optional and can be
filled in later. Screph shows and saves the locked test status and limitations automatically.

**"Make active"** makes an already released model primary for its task without retraining.
Neither action by itself includes the model in the handover to the agent.

To include the model:

1. Select the released model in the **"Model"** block. The list shows the models of all
   project tasks. If the model is not primary, click **"Make active"**.
2. Click **"Model profile…"**.
3. If you like, describe the finished model: what it recognizes and what its result means.
   This is not a description of the dataset or Canvas areas.
4. If you like, describe the role of the model in the program. Specify where the program gets
   the image for the model and how it uses the result; these two fields are required when the
   model is included.
5. If necessary, specify what to do on low confidence, execution constraints (offline work,
   GPU, latency) and additional instructions.
6. Turn on **"Include primary model in final program"** and save the profile.

The description and role help the agent understand the meaning of the result. You can add them
later or state them in the task or chat for the coding agent. The `?` button in the profile
opens short help about this. The profile window and the confirmation for discarding unsaved
text do not block the tab.

At the next handover to the agent, Screph attaches a compact index and the unchangeable files
of the included primary models only: no more than one for each of the three tasks. If the
checkbox is off, the model and its description are not handed over. If model files were handed
over earlier, the agent receives an instruction to remove only the files recorded then whose
SHA-256 has not changed. Changed files stay in place, and the coding agent reports them to the
user.

**"Export…"** is a separate operation. It creates a self-contained directory with the selected
released model, whether or not the model is primary and included in the handover. Export does
not change the application profile, the choice of the primary model or the files of the
application program.

## What cannot be promised to the user yet

- Only a verified main result of ROI analysis can be passed to a dataset, together with the
  full source and, for detection and segmentation, an exact mask. An arbitrary intermediate
  processing result is not imported.
- Ray detection and Ray segmentation are not enabled.
- Tests of the source code do not replace a fresh check of the packaged GUI and a real Ray
  cluster.

When you switch between classification, detection and segmentation datasets, the selection is
synchronized in all three task panels: the label of the active list matches the open dataset,
and changing hidden lists does not create repeated open requests. Verified by a GUI regression
test on 2026-09-05 on base `d28ed7fb`.
