# Data access through the CDK

Machine-readable version: [DATA_ACCESS_MAP.json](DATA_ACCESS_MAP.json), format
`screph.cdk.data-access-map.v1`, API version **1**; validation is
[data-access-map.schema.json](data-access-map.schema.json). This is a map of finite scoped
ports, not a permission to bypass owners or to read all of a module's data.
An operation described neither here nor in the module documents below is not available
through this contract. The `host_port` status means a working service in a specific
mounted host; the presence of a class in the Python inventory does not create access to an
open window. `public_python` in this map means a separate named read-only call; you do not
need to look for it through `host.service()`.

The plugin requests `host.describe()` and then `host.service(service_name)`.
Use one obtained service instance until its preview/apply is finished.
The list of services depends on the surface and the owner; do not replace a missing port
by searching for a widget or singleton, reading internal files or importing an internal
controller. Detailed forms: [Selector](modules/selector.md),
[Capture](modules/capture.md), [CV](modules/vision.md),
[Learning](modules/learning.md), [Code](modules/code.md),
[Agent](modules/agent.md), [Runtime](modules/automation.md),
[settings](modules/settings.md), [UI and shell](modules/shell.md).

## Access actually provided

| Data / service | Access | Scope and write rule |
| --- | --- | --- |
| UI `ui.workspace` | read/write + execute | Finite catalog of the surfaces and actions of one Code or workspace host, with its instance and revision. Reversible visibility/title overlays only for its own lease; explicit invoke of a published enabled+visible owner action. Not provided by the application dialog or the mode ExtensionHost. An action may have domain effects; invoked does not prove completion. |
| Markup `selector.commands` | read/write | Current project: finite query/inspect; select, visibility, lock, rename, delete, area, grid through an owner preview and a one-time Apply. History belongs to Selector. |
| Source image and areas `selector.authoring` | read/write | Detached canonical pixels with source/project identity; areas are created only against a verified snapshot and a one-time preview. One Undo. |
| Processing workflow `cv.authoring` | read/write | Catalog, current linear draft, preview/apply. Apply activates the workflow, `executed=False`; Run remains a separate command of the standard CV UI. `publish_pipeline(name)` saves the current linear draft as a named workflow; an existing name is replaced only with `overwrite=True`. |
| Current result `cv.results` | read-only | Only the completed successful owner publication of the active CV context: detached source ROI image, contours and bbox in `base_roi_px`, exact job/result/source/input/recipe/project revisions. Busy/stale/unavailable give an error. Does not run CV and does not change the markup or the result set. |
| Project target `project.target` | read/write | Choice from the catalog of the current mode/context and limited instructions. `select` records the target, marks the project as modified and requests an autosave. `prepare()` saves the project and prepares its output files. `open_code()` does the same and hands the project to the configured code tool without starting the agent automatically. `open_package(path)` opens an existing package folder in that tool. None of these calls runs the application program. |
| Capture `capture.workspace` | read/write | Metadata of the source/timeline, frame count/FPS, intervals with labels/tags/note. Only the set of intervals is changed, at an exact revision and while recording, live capture, import and video cutting are stopped. This change has no Undo. No starting acquisition, deleting frames or access to raw frames. |
| Learning `learning.workspace` | read/write | Dataset summary/classes/sample-state pages; classification label and excluded/review of all three dataset types. Each change checks the exact draft, revision and mode policy and is written in one SQLite transaction. Classification changes use the owner's Undo; changes in detection and segmentation datasets have no Undo. No media paths/pixels, training start or model promotion. |
| Runtime `runtime.workspace` | read + execute | Identity/revision of the active session, target metadata and published capability schemas. `submit_action` runs a published action at an exact revision through the existing controller/client. `command_status` reads the state of a command submitted through the same port instance; `cancel_command` requests its cancellation if the target supports it. The port does not open a target; unmount does not stop the target or its work. |
| Code `code.workspace`, `code.documents` | read/write | Only the workspace root and the open documents of this scope. Metadata/open/stage draft; read/replace/save are acknowledged owner operations with a document revision and checkpoint. A pending receipt is not a completed write. |
| Agent `agent.workspace` | read/write | Metadata of a specific conversation/task and appending text to the draft at an exact draft revision. Not the conversation history, system prompts or automatic Send. |
| LLM `llm.vision_advice` | bounded model request | CV workspace only: explicit Start, frozen choice of the CV role, image consent, root/SHA256 and limits. The worker session is revoked on Stop/unmount; there is no live Agent/CV mutation authority. [Contract](modules/agent.md#bounded-requests-with-images-from-a-cv-plugin). |
| Personal values `plugin.preferences` | read/write | Only the manifest ID namespace of this plugin, finite JSON, atomic CAS. Not application settings and not a credentials store. |
| Appearance `settings.appearance` | read-only | Only the configured `language` and `ui.theme`, schema/choices and a snapshot. Issued in the "Extensions" window, in the Selector, Capture, CV, Learning, Code and Agent hosts and in the mode ExtensionHost when the owner has a SettingsManager. The Runtime host does not issue it. It cannot change the main window, settings or account. |
| Diagnostics `plugins.runtime_diagnostics` | read-only | `from application_plugins import runtime_diagnostics`; GUI thread, up to 1024 detached records of the latest errors of live hosts. Only identity, stage, error type/code; no contents, paths, traceback or owner references. This is not a host service and not a full health report. |
| CDK schemas, contracts and resources | read-only | Only the supplied pack artifacts and explicitly passed plugin/workspace assets. Not a general file browser and not a locator of internal application resources. |

GUI port calls are made in the GUI thread. A snapshot is a copy: the live owner can change
after it is read, and a successful read does not mean that an action is possible now.
Before Apply the same owner, scope, source/project/dataset/session identity, the required
revision and busy/policy are checked. A change of owner requires a new mount/service; an
old token is not redirected to a new project or session. A repeated Apply of a used token is rejected. The preview must
be shown to the user; execute needs a meaningful explicit command that takes into account
the effect from the capability catalog.

## Closed and not yet provided categories

Credentials, secure tokens, auth/session secrets, payments and security/provider policy
are **not provided** by these services. There is also no general writer of project JSON,
general settings patch, reading of all conversations/prompts, arbitrary DB/file handle or
background train/run/download. Individual library APIs may work with explicitly passed
caller-owned data; that is not authority over the live application. A new case needs a
finite owner contract and its checks.

Protection of the main UI root is a separate rule: a plugin does not change or hide the
main settings and account window. Changing an allowed working surface does not give access
to confidential data; read-only appearance does not give control over the protected UI.
Plugins are explicitly connected trusted Python code, and the CDK does not declare an OS
sandbox. Work through the published ports.

Unmount revokes further calls and clears the preview/UI belonging to the plugin.
It cancels pending `code.documents` operations and closes `llm.vision_advice` sessions
issued to this plugin. It does not cancel a submitted runtime command or someone else's
runtime/training/model task, does not roll back an already confirmed canonical write and
does not keep the old authority for a new mount.
After an error the plugin reads the snapshot again and prepares a new preview.
