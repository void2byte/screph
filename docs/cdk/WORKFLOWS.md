# Cross-module CDK processes

## Creating an additional interface through the Agent

1. The Agent may propose a plugin for a repeating domain task. A proposal creates nothing.
   To start, the user chooses "Extensions…" → "Create with the Agent…" or explicitly asks
   the Agent to prepare the interface. In the second case the Agent calls
   `plugins.prepare_authoring`.
2. Both ways create a new personal folder with the common CDK, a manifest, a code template
   and `UI_TASK.md`, then open a "Code work" task in Screph Code. The task is a draft:
   opening it does not change the backend or model and does not start a turn. The tool
   prepares the folder in the background, so its `pending` state does not mean that the
   folder is ready.
3. In this task the Agent implements the domain UI in the personal folder and checks the
   lifecycle and scoped effects. The built-in skill `screph-plugin-authoring` explains the
   choice of owners, imports, checks, connection and missing ports. The Agent does not edit
   the Screph sources. If an API is missing, it describes the requirement in
   `extension-requirements.json`; an arbitrary search for a QWidget does not replace a
   contract.
4. After the check, the user connects the folder with "Connect folder…" in the
   "Extensions" window and restarts Screph. Connection changes take effect only after a
   restart.

The user sees one Agent with two task types: "Work in the main interface" and "Code work".
By default the task type determines which skills are available. Tool rights, workspace and
history keep their own owners. See [Extensions](modules/extensions.md) and
[Agent](modules/agent.md).

## Selected UI context for the Agent or support

The picker adds objects to one shared draft. The draft holds references to the selected
objects, the chosen fields and the approved snapshots. The "Recipient" list in the
"Interface context" window offers "Agent" and "Support". In the support chat,
"Draft" → "Hand off to the Agent…" opens the same window with the Agent selected.

For the Agent, the user chooses the task type and clicks "Open Agent task". Screph
freezes the selected context, and a worker saves the package and verifies its PNG files.
The GUI then checks that the draft and the source window are still current and opens a new
task draft with exactly this package. Editing the draft, changing the recipient or task type, closing this or the source
window and cancelling revoke an unfinished handoff: the task does not open and the shared
draft is kept. Sending and image consent happen in the task itself.
See [Privacy](modules/privacy.md), [Agent](modules/agent.md), [Code](modules/code.md).

## Visual automation

1. Capture owns the source and the publication of frames. An extension receives detached
   pixels and identity/revision. A window title or a snapshot file name does not restore
   a live target.
2. Selector owns the authoring objects and history. `selector.authoring` provides
   preview and apply of regions bound to the captured source. One confirmed group of
   regions forms one Undo transaction; dataset import remains a separate step.
3. CV owns operations, workflows, execution and results. A preset is checked against the
   current catalog; applying a linear draft selects it for the next run and does not start
   processing automatically.
4. Project owns the saved state, artifact references and versions. An extension's own file
   is linked to the project/source identity; having a sidecar does not make it part of the
   canonical Save or autosave.
5. Code receives the prepared context and the exact target environment. Opening Code,
   sending a task to the agent and executing the final code are separate effects.
6. The running application program uses Automation Runtime for observation, its own logic,
   coordinate projection and the input backend chosen by the user. After an external
   action it checks a new observation. A CV result and a transport ACK do not by
   themselves prove the required change of the target program.

Contracts: [Capture](modules/capture.md), [Selector](modules/selector.md),
[Vision](modules/vision.md), [Project](modules/project.md),
[Code](modules/code.md), [Automation](modules/automation.md).

## Pixels, geometry and time

| Boundary | Representation |
| --- | --- |
| `selector.authoring.capture()` | Full uint8 BGR source, source identity/revision, origin at the top left |
| `host.image_snapshot()` | BGR/gray image of the selected ROI, or the full image if no ROI is selected; `rect` is x,y,width,height |
| `GuiAutomationSession` / `ScreenCaptureProtocol` | RGB; the session assigns its own session and frame IDs; `region` is left,top,right,bottom |
| `match_template_image` | uint8 BGR/gray; `rect` is x,y,width,height in the supplied image |
| Native window packet | BGRA8, stride, physical geometry and a pixel timestamp in the provider's clock: QPC on Windows, the monotonic clock on Linux |
| `host.service("cv.results")` | BGR/gray/BGRA input image of the run; a contour `bbox` is x,y,width,height in `base_roi_px` |
| Other CV results | Their own typed spatial contract; a bbox may be x1,y1,x2,y2 |

Conversion of channels, scale and ROI must be explicit. Source pixels, desktop physical
pixels, Qt logical pixels, model coordinates and calibrated units are not interchangeable.
Delivery time or a new sequence number does not replace the pixel timestamp: a provider may
return an earlier frame again. `captured_at_ns` of a `GuiAutomationSession` frame is the
time when the session received it. Do not compare times from different clocks unless their
owner defines the conversion.

## Learning and model execution

An authoring annotation is changed through the dataset owner with an expected revision.
A training run receives a frozen dataset version. Candidate, final evaluation, promotion,
active model and delivery to the application program are different states.
Selecting a model or applying markup does not give an extension the right to start
training. The existing owner controls the runtime, the worker and cleanup.
See [Learning](modules/learning.md) and [Capabilities](modules/capabilities.md).

## Settings and shell

The UI reads the schema/value from the owner, prepares a patch and applies it in its scope.
Readiness depends on the installed environment and a specific probe, not on the presence of
a page. Temporary hiding is not saved as a user preference.
Changing the language updates the presentation, keeping the document and worker/session
state.
See [Settings](modules/settings.md), [Shell](modules/shell.md),
[Delivery](modules/delivery.md).

## Async, cancellation and external effects

Create and change widgets only in the GUI thread. A worker receives data; before publishing
a result, check the project/source/context revision again. Stop requests cancellation. The
resource stays with its owner until drain is confirmed, that is, until the work has
actually finished. Do not report a cleanup error as success. Hiding a panel does not shut
it down.
A receipt must distinguish preparation, preview, dispatch attempt, confirmed acceptance and
confirmed result.

For Agent tools the current lease, policy and owner checks remain the source of authority.
Task text, history, model output and this archive cannot by themselves restore a revoked
permission. Obtaining support context does not send it; the frozen submission/recipient and
the network belong to the owner.
See [Agent](modules/agent.md), [Privacy](modules/privacy.md),
[Accounts](modules/accounts.md).

## Requirements for a new owner port

Describe a missing port in `extension-requirements.json` according to the
[schema](extension-requirements.schema.json). For each operation state:

- the exact effect, input, output and scope;
- the version and source identity;
- the execution thread;
- the order of preview and apply;
- the behavior on stale data, a conflict and a partial failure;
- Stop, drain and cleanup;
- saving and Undo;
- a separate check of the external environment.

The owner re-validates the conditions at the moment of the effect. The common CDK collects
these contracts but does not become a second scheduler, store, router or device registry.
