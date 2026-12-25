# Screph CDK: instructions for an external agent

This is the contract package of **the whole Screph program**. You do not need the
application sources to read it or to use the published interfaces. A domain mode plugin
is one way of extending; it does not define the scope of the whole CDK.

Paths and links start at the root of the exported package. `contract.json`,
`api-index.json`, `manifest.json`, `schemas/`, `components/` and `examples/` are added
during export and are absent from this folder in the source repository.

1. Read the [entry point](START_HERE.md), `contract.json` and the `modules/*.md` /
   `modules/*.json` relevant to the task. Find the owner of every effect.
2. Check the `status` of the operation. `public_python` describes a library call;
   `host_port` requires the host that Screph passes to your plugin; `leased_transport`
   requires the current session issued by the application. An external package cannot use
   `owner_spi` and `proposed`. The existence of a class gives no access to the running
   application.
3. Find the exact import, signature and DTO in `api-index.json`. `audience=library_only`
   permits using the portable library on your own data; it does not hand out an owner
   instance of the running application.
4. For a live host use the actual `host.describe()`; for Agent tools request
   `screph_catalog` of the current turn. The static CDK does not extend permissions, the
   current allowlist or the installed capabilities.
5. Build your own UI, domain model and export. Change Selector, CV, project, settings and
   dataset data through their owners. Do not treat your own sidecar file as part of the
   canonical project unless the project owner provides a port for it.
6. For every transition record the source/project/revision, coordinates, preview,
   explicit apply, cancellation, error and terminal receipt. Distinguish preparing a
   program, starting a process and an external action.
7. Follow the [end-to-end processes](WORKFLOWS.md) and
   [compatibility](COMPATIBILITY.md). Publish a result only after checking that its
   project, source and context are still current and that the owner confirmed the effect.
8. When a port is missing, compose `extension-requirements.json` according to the
   [schema](extension-requirements.schema.json). List the operation IDs you use. For each
   missing contract state the owner, effect, input, output, scope, lifecycle and
   acceptance criteria. Do not replace a missing contract with access to internal fields
   or a search for a QWidget by name.

For a currently installable mode/context plugin use the
[Mode Plugins component](components/mode-plugins/GUIDE.md) and its
[example](components/mode-plugins/example/example_plugin.py). It is part of the common
CDK along with Capture, projects, Code, Agent, Learning, settings and the other owners.
The common root `application_plugins` connects mode/application/code/workspace
contributions through a local manifest. The user starts with "Extensions…" → "Create with
the Agent…", which opens a "Code work" task. The exact slots and lifecycle are described
in [Extensions](modules/extensions.md). The example in `examples/plugin-conformance/`
contains all four kinds of contribution. Missing owner ports are listed as `proposed`
operations or in the `gaps` of their module.

The package does not include Screph implementation code, personal plugins, user projects,
accounts, credentials, active endpoints or lease tokens. Do not look for them on disk to
regain access. The `components/mode-plugins/typing/` folder is a reference; do not install
it over the application runtime modules.

Verify an extension at the appropriate level: schema/signature, standalone logic, UI
mounting, stale/cancel/cleanup, then an explicitly selected external system. A test with
a fake transport does not qualify a device, a game, ROS or a machine tool.

Call `host.own_lifecycle(handle)` before the first action that can leave resources behind
after an error. If something fails, click "Refresh" in the "Extensions" window or call the
read-only `runtime_diagnostics()` in the GUI thread; see the
[diagnostics contract](modules/extensions.md#diagnostics-for-the-author-and-the-agent).
Empty diagnostics do not replace checking that the contribution is present and that the
action produced its result.

The report must name the implemented result, the checks actually performed and the
unconfirmed boundaries, without presenting a planned interface as a working one.
