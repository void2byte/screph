# Screph — features and workflows

Screph helps you obtain images and recordings, annotate objects, check computer
vision, prepare datasets and models, and then use the saved materials in the
agent's work and when developing an application program.

This overview describes the Screph sources; the contents and verification of a
particular download are stated separately. Detailed help in Russian, English and
Simplified Chinese opens in the program on the **"Documentation"** tab.

## Choosing a task and a mode

| Mode | Purpose | Significant limitation |
| --- | --- | --- |
| General | Images, annotation and general processing operations | Availability of an operation depends on the input and resources |
| GUI automation | Describing an interface, recording actions and preparing an application program | Annotation by itself does not drive the mouse and keyboard |
| Industrial computer vision (Industrial) | Experimental inspection, measurement and comparison | No complete production PLC/CNC control |
| Autonomous unmanned vehicles (UAV) | Experimental analysis of frames, changes and motion | Not a ready flight control system |
| Ground robotics (deferred) | Postponed direction | Selection is blocked; ROS integration does not lift the restriction |

Select the mode in the list at the top of the Selector window or in
**"General settings"**, in the **"Development platform"** group.
The mode determines the offered tasks and actions. The simple/detailed panel view,
the processing workflow and the code working folder are other settings. Save your
work before switching; an active operation may need to be finished or stopped.

Industrial has two separate submodes: **"Planar CNC machining"** and the
experimental **"Welding robots"**. The CNC submode prepares the layout and the
handover of a standalone program; the welding submode helps to find and check a
straight gap between plates in an image. The result of this check is not yet a
robot trajectory.
The target platform is selected separately and saved in the project; its presence
in the catalog does not confirm that the equipment is ready. More:
[target platforms](screen_selector/modes/target_platforms.md).

## From a source to a verified result

1. Add a source in **Capture**: a screen, window, monitor, camera, network stream,
   file or a supported set of images. Select a frame or a timeline range.
   Recording, viewing and frame export are performed separately.
2. On the **Selector** Canvas, create elements, features, areas and relations.
   Refine the geometry and properties; add a text or voice description.
   Selecting an object, its position inside an area and its membership in a
   container area are three different things.
3. On the **"Computer vision"** tab, select an operation and configure the step.
   For several actions use a chain or a graph, explicitly setting the inputs and
   the required output.
4. Click **"Run and save"** and view the image, mask, detections, text, table or
   metric. Where a result can be applied to annotation, this requires a separate
   review and confirmation. Changing the source or parameters requires a new run; the
   previous result belongs to the previous input.
5. Save the project together with its materials. Exporting an image or the
   sources of a workflow does not replace a backup of all project data.

More: [computer vision setup with examples](screen_selector/cv/user_guide.md).

**Incomplete window frames on Windows.** In a Hyper-V virtual machine with a
shared video card, part of a frame sometimes remains transparent. If Screph detects
such a band in an ordinary window, it repeats the copy. There is no delay to tune
on each computer. A black loading screen with opaque pixels remains a
valid frame. The check applies to window capture.

## Sequences and calibration

On the **"Frame sequences"** tab, prepare a Capture range, select an available task and
settings, then start processing the fixed frames.
View the result on the shared timeline, in a table or on a chart.
History and A/B comparison use saved runs; opening the history does not start the
computation again. Changing the source, its temporal position or the workflow may
make the current result outdated. Running any saved workflow on new live sources
is not promised.

Calibration links camera parameters with observations. Collect suitable frames,
compute a profile, check it on independent observations and explicitly apply it to
a suitable source. A camera profile, a solution for a plane, a stereo pair, a
camera rig and binding to a robot solve different tasks. Having a profile by itself
does not turn pixels or monocular odometry into physical distances. Calibration is
not available in the GUI automation mode.

More: [calibration guide](screen_selector/CAMERA_CALIBRATION_GUIDE.md).

## Datasets and model training

The **"Datasets and training"** tab (Learning) uses the shared Canvas and supports
image classification, object detection and instance segmentation. Create a dataset
for the required task, add images, classes and annotation. Model proposals require
review; an accepted result and a manual review mark have different meanings.
Keep all frames of one source fragment in the same part, either training or
validation; otherwise the evaluation is not independent.

Before training, the dataset version is fixed and the environment, model, device
and resources are checked. Then real examples of the model input are shown;
training continues after confirmation. Manual annotation and ordinary dataset
export do not require an ML environment. An arbitrary weights file does not become
a supported model automatically.

A background run continues after Screph is closed; a run attached to the Screph
window ends together with the program. To cancel, use stop and wait for confirmation.
After a failure, you can continue only from a suitable saved state; the
continuation is a new attempt.

After evaluation, correct errors in a child draft and save it as a new fixed
version. Check the candidate before promotion and before selecting the primary
model.
For an application program, specify separately the use, the input source, the use
of the output and the explicit inclusion of the model in the handed-over materials.
The simple/advanced view of Learning changes the presentation, not the rights to
data.

The **"Agent"** button on this tab opens a chat about training. The chat receives
limited information about the preparation and the training configuration; it does
not start training, does not change annotation and does not receive images or the
closed test set. Automatic search for training parameters is unfinished and is not
available in the interface.

More: [dataset annotation and model training](ml/USER_WORKFLOW.md).

## Agent, code and execution

The Agent offers the task types **"Work in the main interface"** and
**"Code work"**. The first works with the permitted context of Screph modules.
The built-in Agent is off by default. Enable it in **Settings → Agents**, select
a connection and check access to data and actions. Local connections from
external agents over MCP have a separate setting that is on by default.
Use **Connect agent…** to configure your MCP client.
A model answer and an available skill by themselves do not give the right to change
the project. Supported changes go through domain checks, review and the required
confirmation. The selected model, the agent executor and the access mode are
different things.

**Screph Code** works with a selected working folder of files. Look through the
context, the request and the access mode before sending, then check the changes.
The matching appearance of the Agent and Code chats does not merge their history
and rights. An external IDE or Codex Desktop has its own session. Handing over
materials does not confirm that the external application carried out the request.

**The Screph automation libraries** provide capabilities to an application
program. Automation Manager and the **"Run and inspect"** window help to run and
check the supported targets. Specify the script, the source and the input method; check
readiness. The modes of disabled input, recording and real execution differ.
Hardware/system input needs a selected backend and permission; if one backend
fails, Screph does not switch to another. A stop request does not yet mean that
child processes have finished.

More: [Screph Code](../ide_interaction/codegen/GUI_USER_GUIDE.md) and the
[automation library](../automation_runtime/manager_gui/docs/automation_runtime_user_guide.md).

## Personal extensions

In the **"Extensions"** window (the **"Tools"** menu of the main window) you can
connect a trusted local plugin folder or select **"Create with the Agent…"**.
The preparation creates a personal working folder, a task description and a CDK
with the available program contracts. Check the draft before sending it to the agent; a finished plugin is connected with a
separate action. Changes to the set of connected extensions take effect at the
next start. A plugin runs as Python code with the access of the current user, so
connect only verified folders. The available workspaces and limitations are
described in the [extension contract](cdk/START_HERE.md).

## Connections, voice and ROS

For speech, select a local or cloud provider and a microphone. Batch recognizes a
finished recording, Live receives interim recognition where the selected provider
supports it. Pause, stop and cancel behave differently. Check the recognized text
before saving a description.
A cloud operation sends the selected data to a service; a local model requires
prepared resources. A ready account does not prove that speech is ready.

The optional **ROS 2** panel offers preparation of a new Code folder, exchange of
separate frames and continuous processing. The first option does not require ROS. The
others use a separately configured ROS Python environment, an explicit connection
and start; processing with a saved workflow is enabled separately. The integration
passes images and perception results and does not replace navigation or robot
control. Actual compatibility of DDS/QoS and of a particular ROS environment is
checked separately.

## Settings, data and help

The main window has settings, search, languages, themes, global shortcuts,
connections and components. Startup windows and launch at system sign-in are
different parameters. The runtime environment package and the weights of a
particular model are installed and checked separately; the readiness of one does
not replace the other.

**"Data and privacy"** in the **"Tools"** menu shows the registered storage areas.
Check the completeness of the inventory and the plan before cleanup. Not every
visible area allows deletion; changed data may require a new plan.
When contacting support, select and review the attachments. A diagnostic archive
may contain paths, logs and other information about your work; it is not considered
anonymous just because the program created it.

**Tutorial demonstrations** are available from the general settings, the
**"Documentation"** tab and context buttons. Select a topic, check that the
voice-over is ready and control the show with its control panel. The character accompanies a tutorial route; it is not
a permanent helper for all windows. Prepared agent answers in a show are marked
explicitly.

The built-in **"Documentation"** tab opens the full web help with interactive
examples. Without a network you can switch to **"Saved help"**: it contains a
table of contents and five main guides in three languages.
A web loading error switches the tab to this local set, with the option to retry.
Updating the saved help is done separately; if it fails, the previous working set
is kept.

The **"Interface context"** menu opens a common draft: you select interface objects
and approved snapshots and then send the message to a connected agent or to support,
or open a new task of the Screph agent. Opening such a draft does not send a message
and does not start the selected work actions.
