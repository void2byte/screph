# Screph shell: windows, menus and panels

This module tells a plugin author who has no source code which parts of the desktop shell can be extended and how. The machine-readable companion is shell.json. The `owner_spi` status marks an internal mechanism: its name and signature explain the integration, but a plugin must not import it or search for the corresponding QWidget.

## Available external contributions

An external mode plugin gets `cv.header`, `cv.workspace` and `shell.file` through
ExtensionHost. The last slot adds a QAction to the File menu of a specific Selector
window. The common manifest additionally supports application and Code
contributions: `application.workspace/menu` in the "Extensions" window,
`code.sidebar/panel/menu` in Screph Code. For the list and lifecycle see
[Extensions](extensions.md), for the workspace port see [Code](code.md).

The `workspace` entry connects Selector, Capture, CV, Learning, Agent and Runtime
through their own roots. `workspace.panel` adds a dock or a contribution to a layout,
`workspace.toolbar` adds a compact widget/action, `workspace.menu` adds a QAction
when the owner has such a menu. Code keeps `code.sidebar/panel/menu`.
Do not invent IDs and do not use tab indices/objectName instead of the contract ID.
The `host.describe()` catalog determines the real slots, surfaces and services.

The root of the main settings/account window, its navigation and the shared settings controls
are protected as `settings.main`. They cannot be extended, hidden or renamed
through the CDK. The "Extensions" window is independent and accepts contributions.
A workspace can be nested in the window of another owner: Learning is a tab
of the Selector window. Its owner issues a separate finite scope without access
to the outer window. A Qt parent by itself does not change the scope of a host.

### Current host kinds and mounting

| Manifest entry | host_kind / workspace_kind | QWidget slots | QAction slots | ui.workspace |
| --- | --- | --- | --- | --- |
| application | application / application | application.workspace | application.menu | Not provided in the "Extensions" dialog. |
| code | code / code | code.sidebar, code.panel | code.menu | Provided. |
| workspace | workspace / selector,capture,cv,learning,agent,runtime | workspace.panel; workspace.toolbar, when declared | workspace.toolbar, when declared; workspace.menu, currently in Selector, Agent and Runtime | Provided. |
| mode | no host_kind / cv; a separate ExtensionHost of the current mode/context | cv.header, cv.workspace | shell.file of a specific Selector | Not provided; limitations are set by ProcessingPolicy and the mode host catalog. |

`workspace.panel` is mounted as an owner-approved dock in Selector/Runtime,
as a separate tab in Learning or as a contribution to a layout in other owners.
The mounting form does not permit creating an arbitrary dock outside this slot.
Every `install(host)` call must first check `host.describe()`: a specific instance
may lack a service or slot from the table.

## Reversible changes and actions

`ui = host.service('ui.workspace')`; `ui.catalog()` returns `instance_id`,
`workspace_kind`, `revision`, `surfaces` and `actions`. A surface has `id`,
`title`, `visible`, `enabled`, `title_editable`. An action has `id`, `title`,
`enabled`, `visible`, `agent_invocable`, `context_revision`. `agent_invocable` tells
whether the Agent's own workspace tools may call the action; it does not limit
`invoke_action` of a plugin. `context_revision` is the owner's state snapshot for
the action or null. The metadata contains no QWidget/QAction refs.

Call `set_surface(id, expected_revision=revision, visible=False, title=...)`
to overlay the presentation. Title is permitted only when `title_editable`.
`reset_surface(id, expected_revision=revision)` removes your own overlay.
Hiding changes only the presentation: availability at the owner and the user's
own changes are kept. Overlays of several contributions combine: `visible=True`
or a reset does not reveal a surface that the owner or another contribution
still hides.

If several contributions set a title, priority follows the order in which they
first obtained `ui.workspace`: the last one wins. Calling `service` or `set_surface`
again does not raise the priority. The title parameter is non-empty text of up to
160 characters. Reset and cleanup remove only the plugin's overlay, returning the remaining
title overlay or the owner's current name. This port does not write the layout
to disk and does not create a canonical Undo. A preview token is not required here:
the mandatory current catalog revision is checked on every change.

`invoke_action(id, expected_revision=revision)` calls only a published
action of the owner, if it is enabled and visible. The receipt
`{invoked:true, revision}` confirms the call, not the completion of the task. There is no generic Qt invocation or setProperty.
On a change of language, visibility, action availability and overlays, re-read
the catalog and its revision. Shutdown revokes the port before Stop/drain and dismounting.

### Named surfaces and actions

Below are the finite IDs of the current compositions. The actual `catalog()` may contain
a subset: a missing control or an undeclared action cannot be derived
from a caption, objectName or tab number.

| workspace_kind | surfaces | actions |
| --- | --- | --- |
| selector | selector.tools, selector.inspector, selector.image_work | selector.toggle_tools, selector.toggle_inspector, selector.toggle_image_work |
| capture | capture.source, capture.options, capture.statistics, capture.export | No declared owner actions. |
| cv | cv.method_parameters, cv.automatic, cv.point_prompt, cv.pipeline, cv.preview, cv.overlay, cv.result_actions, cv.diagnostics, cv.secondary, cv.segments | No declared owner actions. |
| learning | learning.datasets, learning.training | learning.annotate, learning.generate |
| agent | agent.history, agent.transcript, agent.composer | agent.clear_draft, agent.skills |
| runtime | runtime.targets, runtime.viewport, runtime.inspector | runtime.attach, runtime.detach, runtime.start, runtime.stop, runtime.refresh |
| code | code.files, code.objects, code.runtime, code.terminal, code.plan, code.changes, code.tasks, code.requests, code.materials, code.agent | code.toggle_agent, when published. |

`invoke_action` has the effects of the command being called: for example, Runtime attach/start
and Learning generate are not read-only UI metadata. The call must follow
the user's explicit intent and owner admission. Removing an overlay or unmounting
does not cancel an already invoked command; the result and Stop/drain are checked with
the domain owner. Getting the catalog does not invoke these actions.

## Existing owners

The application has different windows and compositions:

- Selector contains the Canvas and the docks "Tools", "Information", "Image workspace" (the Capture dock in shell.json) and "Action annotation review". The tabs of "Image workspace" are "Capture", "Computer vision", "Features", "Image Inspector", "Frame sequences" and "Datasets and training". Mounting them belongs to the Selector shell; the Learning owner adds its own tab.
- The settings window contains side navigation and pages, most of them created when first opened: account, general settings, hotkeys, components and environments, tray, model connections, computer vision, training, YOLO models, annotation, input emulation, Code and IDE, ROS 2, speech recognition, logging, Agent, project storage and documentation. Their factories and connections are composed by the settings GUI owner.
- Code, Learning, Agent Workspace and "Run and inspect" have their own lifecycle and domain owners. Opening their UI does not create a new copy of a document, process or queue.

The internal MenuBuilder/DockBuilder create the standard QAction/QDockWidget and connect them to owner commands. In the settings GUI, internal page factories create a page, connect signals, load configuration, translations and Agent bindings. None of these composers currently publishes an external registration port.

A basic settings widget with load_config/get_config/retranslate_ui does not by itself become a registered page. A settings key does not create a page either. Direct changes to the internal page lists and monkey patching of the main window are forbidden by the external contract.

## Navigation of an existing Agent lease

The program already has an explicit registry of connected application surfaces. It holds weak refs to live Qt owners and issues an ephemeral `surface_ref`; the known window kinds are settings and selector. It does not enumerate arbitrary desktop windows and does not find widgets through the global tree.

If an external agent already has an issued Screph application-tool lease, it reads `screph_catalog` and calls `screph_call` with the published tools:

```json
{"name":"application.list_surfaces","arguments":{}}
```

```json
{"name":"application.open_surface","arguments":{"surface_ref":"<reference from current catalog/read>"}}
```

For each window the list returns `surface_ref`, `kind`, `title`, `visible`, `minimized`, `maximized`, `fullscreen`, the geometry and the current screen. It also returns the available `screens` and their common `screen_revision`. Open shows and raises the exact window. To move the window to another screen, also pass `screen_ref` and `expected_screen_revision` from the same list; one without the other is rejected. A reference may become unavailable between reading and acting. Do not save it in a portable project.

The presence of these tools does not issue a new lease to a plugin. The CDK does not publish a permanent endpoint, bearer or a way to connect to someone else's turn. Use only the exact current schemas and availability of screph_catalog. Opening a window does not start CV, recording, training, input or an application program.

## Visibility and layout state

The Selector local-state owner saves the geometry of the window and docks, sizes, floating/docked state and manual visibility. This data belongs to the machine/presentation, not to the canonical markup of the project.

Distinguish user visibility/collapsing, availability at the domain
owner and temporary extension policy. A restriction is lifted without overwriting
the manual layout. Only surfaces from `host.describe()` of a specific
mode/Code/application/workspace host are available. Universal hiding of an arbitrary QWidget
is not provided.

Do not save a temporarily hidden arrangement instead of the user's one. Do not call show() for an unavailable owner. An invisible panel may own an active job; hide does not mean Stop.

## Shutdown

The existing application shutdown barrier coordinates Quit and the holding of resources until cleanup is confirmed. It keeps the Qt event loop running and does not execute blocking I/O in a GUI callback. Domain owners keep the obligation to request Stop and prove the release of a resource.

This barrier is not published as an arbitrary external service. Mode, Code,
application and workspace contributions shut down their own resources through
PluginHandle and the existing QtJobController. You must not introduce a second
application-level supervisor or stop someone else's Agent/Code session.

Hide, Close, Stop and Quit have different effects. The common QtPluginHost uses
the close barrier of the window owner; the window closes after a confirmed drain.

## Missing contract

Adding UI outside the listed mode, Code, application and workspace slots
requires an owner adapter: finite IDs, window/project scope, translation,
availability and revocation of contributions. For the surfaces already listed,
a reversible overlay is provided by ui.workspace; a new surface requires
a separate explicit declaration by its owner.

Until implemented and verified, such an adapter has the status `proposed` or `owner_spi`. This package does not list future shell IDs. Describe a requirement for a new slot through the user effect, owner, contribution type and cleanup. Annotation, settings, Agent tools and execution go through their own ports, even if a new button is located nearby.
