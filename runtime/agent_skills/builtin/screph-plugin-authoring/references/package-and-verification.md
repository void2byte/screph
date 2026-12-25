# External package and a verifiable result

## Package

First check the target folder: it must be permitted, belong to the user's
extension and be outside the Screph core. Do not overwrite someone else's package.
Create only your own new files or agreed changes.

`plugins.prepare_authoring` and "Extensions…" → "Create with the Agent…" create a
package in `~/ScrephPlugins/<plugin_id>`:

- `screph-plugin.json`: the personal manifest;
- `plugin_src/plugin.py`: a minimal working contribution;
- `README.md`, `AGENTS.md`, `UI_TASK.md` and `CDK_GUIDE.md`;
- `cdk/`: the verified CDK. Keep these files unchanged.

Both ways open a draft in Code and do not send it. Inside the program they use the library
functions `application_plugins.authoring.prepare_authoring` and
`application_plugins.cdk.export_for_agent`. In a "Work in the main interface" task use the
typed tool; do not call these functions or write the files directly.

Add the domain code and tests to the package. In `README.md` and `AGENTS.md` name the actual
host of the plugin and the surfaces and services available to it. In a package you create
yourself, borrow the entry point and public signatures from the example of the supplied CDK
and keep the exact API versions. `pyproject.toml` is needed only for the other delivery path:
a Python distribution with the entry point `screph.mode_plugins`.

Domain entities, presets and scenarios belong to the
package. Connection settings, project documents, runtime results and secrets
have their own owners; do not merge them into a global store.

## Manifest and entry point

`screph-plugin.json` has exactly five fields: `format="screph.plugin.v1"`, `id`,
`title`, `api_version=1` and `entry_points`. `entry_points` maps a host kind to
`package.module:factory`:

| Host kind | The factory returns | Slots |
| --- | --- | --- |
| `code` | `application_plugins.api.PluginContribution` | `code.sidebar`, `code.panel`, `code.menu` |
| `application` | `PluginContribution` | `application.workspace`, `application.menu` in the "Extensions" window |
| `workspace` | `PluginContribution` | `workspace.panel`, `workspace.toolbar`, `workspace.menu`, if the work area publishes them |
| `mode` | `mode_plugins.api.PluginSpec` | `cv.header`, `cv.workspace`, `shell.file` |

The `id` of the returned object must equal the `id` of the manifest, otherwise the
contribution is not loaded. Take the other fields from the API index of the supplied CDK.
Check the slots with `host.describe()`; do not invent their IDs from a section name.

Use relative imports inside the package: Screph loads it in an isolated namespace and does
not change `sys.path`. Connecting a folder does not install dependencies, so check that the
required ones are present in the target environment.

## Lifecycle and data

The description factory is passive. Import and discovery do not open windows, devices or the
network and do not start a worker, model or input. `install(host)` creates Qt UI in the GUI
thread and returns a `PluginHandle`. Call `host.own_lifecycle(handle)` before the first
action that can fail and leave resources behind, and return the same handle.
Hide, re-entry, context change and shutdown have different meanings. A background job stays
with its owner until it has actually finished (drain). For such jobs use the public
`mode_plugins.jobs` if the supplied CDK contains it; do not write a new
scheduler. A worker receives detached data; check the scope again before publishing its result.

The full source image and the CV ROI differ. Obtain the image and source identity from
one owner contract. Apply annotation and CV through preview, token and apply,
checking project, source, revision and policy; the UI shows what Apply replaces.
Saving a sidecar is not a canonical Save. Applying a CV preset does not start
CV or input. The application program uses `automation_runtime` and the backend
chosen by the user, checking a fresh target and the postcondition of each external action.

## Checks

Choose the minimal checks that cover the real risks:

- metadata, schema and import;
- standalone logic;
- Qt mount, re-entry and a partial install;
- stale data and token reuse;
- a restricted CV catalog;
- a single Undo;
- preservation of the visibility chosen by the user;
- cancel, shutdown and drain.

A test with a fake transport does not qualify real input.

The package must remain readable and verifiable without a checkout of the Screph sources.
Check that it uses only public imports and contains no private owner imports or internal
source paths. Check the required dependencies and the installed target environment. One test
from dev Python does not prove that a frozen EXE loads external packages.

## Connection and report

The user connects the package:

1. Open "Extensions…": it is in the "Tools" menu of the main window, the "File" menu of
   Selector and the "Extensions" menu of Screph Code.
2. Click "Connect folder…", select the package folder and confirm trust in the local code.
3. Restart Screph. The plugin runs only after the restart.

If `screph-plugin.json` changes after connection, connect the folder again. "Refresh" in the
same window shows connection and host errors.

The public function that opens the window is
`application_plugins.launcher.open_plugin_manager(parent, settings_manager=...)`.
Do not take its dependencies from private fields. If the supplied CDK does not have a named
API, report this limitation.

Connecting trusted Python is an independent effect. Do not activate unknown code during
preparation, do not install the package covertly and do not present written files as an
installed or connected plugin.

The final report contains the prepared files, the implemented effects, the results of
targeted checks, the actual connection state and, separately, the unverified external systems.
