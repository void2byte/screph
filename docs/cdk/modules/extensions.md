# Screph extensions in the common CDK

This module describes connecting external Python code and the UI/lifecycle boundaries. The CDK covers the whole program; the existence of a module contract does not mean that every internal mechanism is already available to an external host. The machine-readable companion is extensions.json. The current mode API version is 1, the additive contract revision is 3.

## Main path: a personal plugin through the Agent

Open "Extensions…": it is in the "Tools" menu of the main window, the "File" menu of
Selector and the "Extensions" menu of Screph Code. "Create with the Agent…"
prepares a new folder outside the core checkout with `AGENTS.md`, `UI_TASK.md`,
a manifest, a scaffold and the verified CDK. A **"Code work"** task opens
in Screph Code. Preparation does not send a turn and does not connect code. After
checking, connect the folder in the same window with "Connect folder…"; changes take
effect after a restart.

You can create the folder yourself. Put the manifest `screph-plugin.json` in its root:

```json
{"format":"screph.plugin.v1","id":"personal.example","title":"My interface","api_version":1,"entry_points":{"code":"my_plugin:plugin"}}
```

The allowed keys of `entry_points` are `mode`, `code`, `application`, `workspace`. For mode the factory
returns `mode_plugins.api.PluginSpec`. For the others it returns
`application_plugins.api.PluginContribution(id, title, install, ...)`.
The `id` of the returned object must equal the `id` of the manifest, otherwise the
contribution is not loaded. The full schema is `schemas/screph-user-plugin-1.0.0.schema.json` in the CDK root.

The manifest is read without executing Python. Explicit connection trusts local
code; no sandbox is promised. Imports inside the package must be relative:
the loader uses an isolated namespace and does not change `sys.path`.
The Screph API and installed dependencies are imported by the ordinary absolute path.
There is no pip, no download from the network and no automatic search of user folders.
A changed manifest requires connecting again; an unknown or faulty
package stays in the diagnostics. Test Lab with `SCREPH_CONFIG_DIR` has its own catalog.

## Additional path: Python distribution

An installed package declares an entry point:

```toml
[project.entry-points."screph.mode_plugins"]
inspection = "my_package:plugin"
```

The factory `plugin() -> PluginSpec` passively returns a descriptor. Import it from `mode_plugins.api`; `PlatformSpec` is also published in `mode_plugins.platforms`. Do not copy the runtime modules from the reference typings of the CDK into your package.

`PluginSpec(id, mode, title, context="default", ..., policy=..., install=...)` adds a mode/subcontext on top of an existing engine domain: general, gui_automation, industrial, uav, ground_robotics. Domain and workflow readiness differ: declaring a catalog does not make an experimental workflow ready. ID and context match `[a-z][a-z0-9_.-]{0,127}`. The mode/context pair and id are unique; an unknown API version is rejected. The built-in plugins already occupy `context="default"` in every domain, so set your own context.

The descriptor has the fields `cv_profile`, `selector_profile`, `agent_provider`, `temporal_providers`. Their deep SPI belongs to the built-in composition and is not published in the current external CDK. Leave them empty without a separate owner contract. The presence of a field in the type does not permit importing an internal provider.

Installing or removing a distribution takes effect at the next launch. An incorrect descriptor is isolated. An unknown saved context stays unavailable; launch is blocked until an available one is explicitly chosen. You must not substitute default for it or extend the list of permitted operations. Hot reload/live unload, a sandbox and a marketplace are not promised. Loading external Python packages in a frozen EXE is not separately qualified.

## Host and UI

`install(host) -> PluginHandle` runs in the GUI thread. `host.parent` is used only as a Qt parent. Create a QWidget or QAction and call:

- `host.add_widget(widget, slot="cv.header")` for a compact contribution;
- `host.add_widget(widget, slot="cv.workspace")` for a working group;
- `host.add_action(action, slot="shell.file")` for a command of the current Selector File menu.

These are slots of the specialized Mode host. The common work areas publish
`workspace.panel`, `workspace.toolbar`, `workspace.menu` according to
their `describe()`. A panel becomes a dock in Selector and "Run and inspect", a tab in
Learning and a part of the layout in the other areas. Do not obtain additional connection points
through private fields, singletons or a QObject search.

In the Mode host `host.describe()` returns a detached description of the contract revision, slots, services with their methods and the surfaces that can be hidden. `available_block_surfaces` shows the blocks of a specific panel. Do not invent IDs and do not consider a missing block available because of an entry in the policy. The common shell is described in [shell.md](shell.md).

`ProcessingPolicy.allowed_steps=None` adds no restriction, a frozenset permits only the listed step IDs. An empty set forbids all operations. Parent/context policies are intersected, hidden surfaces are united. The check applies to catalogs, dispatch and export. An incompatible draft is preserved with the reason for refusal. Hiding a button does not replace admission.

For CV blocks temporary hiding is independent of owner availability and of the user's open/collapsed/hidden. A plugin does not rewrite the user layout. A change of context hides/disables the contributions but keeps their draft.

## Images and owner ports

`host.require_active()` rejects an action of a disconnected context. `host.image_snapshot()` returns a detached read-only BGR/gray ndarray and `source_ref, source_revision, rect`. It may be the selected ROI; its local coordinates are not coordinates of the full source.

For the current owner ports use `host.service("selector.authoring")`, `host.service("cv.authoring")`, `host.service("cv.results")`, `host.service("project.target")`. The Mode host also issues `plugin.preferences` and, when `describe()` lists it, the read-only `settings.appearance`. The full canonical image for creating boxes is given by `selector.authoring.capture()["image"]`. Obtaining a service does not give the plugin the right to change the owner through private objects.

Keep one service instance from capture/preview to apply/discard. Tokens are one-time and belong to the instance. After a change of context obtain a new scoped service. The owner checks the source/project/revision/busy conditions relevant to the operation; do not get around an error by repeating the operation in another context.

The port industrial.program belongs to a specialized built-in composition. A common external contract for it is not promised here.

## Lifecycle and background work

A passive install creates UI and does not start computation, an agent, an SDK, a device or the network. Before a potentially partial mount register `host.own_lifecycle(handle)`. The handle contains:

- `refresh() -> None`: passive update;
- `transition_blocker() -> str | None`: the current busy reason;
- `shutdown() -> None`: idempotent termination of your own resources.

Hide does not mean shutdown. A late worker response must not be published into a new project/context. Do not stop someone else's shared Agent session.

`mode_plugins.jobs` publishes the existing QtJobController and DTOs. `start(operation, execute, context_revision=..., timeout_seconds=...)` returns a JobRequest; `execute(request, cancellation_token)` runs outside the GUI. Use checkpoint and do not pass QWidget/QPixmap. Finished arrives in the GUI; check JobResult.ok and that the source is still current. Cancel requests Stop, and is_running stays true until drain. The timeout is cooperative.

The common `PluginHandle` is declared in `application_plugins.api` and re-exported
by the Mode API. Code, the workspaces and the "Extensions" window each create an instance
of the common `QtPluginHost`. It shuts a plugin down in this order: revocation of ports → Stop → waiting for `transition_blocker() is None` → dismount and close ack.
Do not introduce a second supervisor in place of the acting owner. If shutdown or
cleanup ends with an error, the owner is retained with diagnostics.

A partial installation error also starts Stop/drain. UI already created
is hidden and disabled, issued ports are revoked, but a worker is not deprived of
its Qt objects before it finishes. Dismounting and removal of the overlays belonging to the
plugin happen after drain, even while the work area stays open.
Healthy contributions keep working. The same rule applies in the Mode host;
an unknown result of Stop or cleanup keeps closing blocked.

`own_lifecycle` must be called **before** the first action that can leave
resources behind after an exception. Without an early handle the host cannot learn about a
thread created by the plugin. Return the same handle from `install`: the Mode host keeps
only the last handle it received, the other hosts stop every registered handle. The drain check must read the same worker instance
to which Stop was sent, even if the owner binding has already been replaced.

## Diagnostics for the author and the Agent

In the "Extensions" window the "Refresh" button rereads the connections and shows
the errors of all registered live hosts: application, Code, mode and workspace.
A row contains the plugin ID, host type, work area, instance ID, stage, error code and
error type.
Errors are separated from the result of the last connect/disconnect operation.

A passive read is available from GUI-thread code:

```python
from application_plugins import runtime_diagnostics
issues = runtime_diagnostics()
```

The record form is `{plugin_id, host_kind, workspace_kind, instance_id, stage,
error_type, error_code}`; the exact
[JSON Schema](../schemas/screph-plugin-diagnostics-1.0.0.schema.json) is supplied
in the CDK. The stages are `install`, `refresh`, `revoke`, `shutdown`, `drain`, `cleanup`.
A known code is kept without an arbitrary suffix; an unknown error
receives `plugin_<stage>_failed`. Exception text, traceback, paths,
document contents and owner references are not part of this API.

This is the latest error per plugin and host, up to **1024** records in lexicographic
order of plugin/host/workspace/instance/stage. The snapshot is detached from the registry;
changing the dictionaries changes nothing in the application. Fully drained and removed
hosts are skipped, the registry does not retain a QObject. A worker receives
`plugin_diagnostics_requires_gui_thread`. Importing the function does not mount UI,
does not call discovery and does not issue a service/lease. It is not a full log,
not a list of installed plugins and not a confirmation of health when the result is
empty. Manifest/discovery read errors are shown by the manager separately.

If a contribution does not appear, check the manifest and whether a restart is needed,
the actual `host.describe()`, then the workspace/instance and the stage of the error.
On `plugin_surface_unavailable` use only the surfaces of this host.
On stale/revoked do not repeat Apply with the old token: get a current service
from the acting host and a new preview. On shutdown/drain/cleanup do not forcibly delete
the Qt owner; check Stop and the completion of your own worker.

## Application and Code contributions

The common `ContributionHost` publishes `describe()`, `service(name)`,
`add_widget(widget, *, slot)`, `add_action(action, *, slot)`, `require_active()`
and `own_lifecycle(handle)`. `PluginContribution.hidden_surfaces` accepts
only IDs from `host.describe()["surfaces"]`. They are separate from
`ProcessingPolicy.hidden_surfaces` of the Mode host.

| Host | QWidget slots | QAction slots | Services |
| --- | --- | --- | --- |
| application | `application.workspace` in the "Extensions" window | `application.menu` | `plugin.preferences`, `settings.appearance` |
| code | `code.sidebar`, `code.panel` | `code.menu` | `code.workspace`, `code.documents`, `ui.workspace`, `plugin.preferences`, `settings.appearance` |
| workspace | `workspace.panel`, `workspace.toolbar`, if published | `workspace.menu`, `workspace.toolbar`, if published | `ui.workspace`, `plugin.preferences` and owner ports |

The factory of an entry is called once per program start. `install` of the `workspace`
entry is called separately for every opened Selector, Capture, CV, Learning, Agent and
"Run and inspect" area. Check `host.describe()['workspace_kind']` and
return an empty `PluginHandle` if the area is not needed for your task. Code
uses its own entry. The main settings and account
window has the protected root `settings.main`; contributions are not installed
there. The "Extensions" dialog is an independent permitted host: its contributions are
installed when the window opens and shut down when it closes.

At present `hidden_surfaces` is checked **before** `install`. Therefore a common workspace
descriptor must not list surfaces that exist in only one
area. For conditional hiding first choose the area in install, then obtain
`ui.workspace` and use its current catalog. A declarative filter of areas
and requirements is not implemented; it is described as the gap
`extensions.workspace_targeting` in extensions.json.

`ui.workspace` is provided to Code and the listed workspace hosts; the "Extensions"
dialog does not have this service. It gives a finite catalog of surfaces/actions, reversible
visibility/title overlays and invocation of standard owner actions with the current revision.
Exact forms, named IDs and effects are in [Shell](shell.md). The restrictions of the mode host
are set by its ProcessingPolicy; a separate ExtensionHost does not issue ui.workspace.
`plugin.preferences` stores only the own values of the manifest identity with
an atomic write. All kinds of access and operations are in the [data map](../DATA_ACCESS_MAP.md).

`code.workspace` gives metadata and guarded workspace operations, `code.documents` works
with the open documents; the contracts are in [Code](code.md). The application workspace is currently located in the extension manager
and does not automatically create a new page of the main settings window.

A package is discovered by the common catalog, and the slots are mounted by the respective
owners. The catalog is not a canonical store of documents, a job queue or an
action router. A new effect needs an owner port with a verified scope and
cleanup. A generic invoke and a mutable application singleton are not published.
The main settings window is not extended by plugins. For types and the settings library see [Settings](settings.md).

## Preparing a personal project

`application_plugins.authoring.prepare_authoring(...)` creates a new package and
delivers the CDK; `authoring_draft(path)` prepares `{path, message}`. Both operations
read or write files and are called in a worker. After checking that the source task is
still current, the GUI owner calls `open_authoring_draft(draft,
settings_manager=...)`. This stage appends to the Code draft without sending a model
request. Do not combine reading a tree/archive and opening a window in one GUI callback.

The manager is opened through
`application_plugins.launcher.open_plugin_manager(parent, settings_manager=...)`
in the GUI thread of the current QApplication. Prefer the standard command "Extensions…";
importing the function gives the Agent no additional tool or live owner.
