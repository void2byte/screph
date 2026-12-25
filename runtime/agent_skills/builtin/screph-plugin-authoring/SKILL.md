---
name: screph-plugin-authoring
description: >-
  Create user plugins for Screph with the program-wide CDK without the application sources: domain interface, annotation and CV, external package, verification and explicit connection. Suggest a plugin for a repeatable domain process with its own controls, presets or scenarios; use when an extension of Screph is requested and when preparing a UI subtask in Screph Code.
---

# User plugin with the Screph CDK

The CDK describes the contracts of the whole program. The mode/context API is one of its
components. Work in the chosen Screph Code workspace. An external package does not need
the Screph sources.

## When to suggest a plugin

If the user regularly repeats a domain process that benefits from its own
controls, CV presets, annotation or scenarios, suggest a separate plugin with a short
description of the result. Rely on the task and the permission already given. A one-off script
or a parameter change does not by itself require a new extension. Suggesting
a plugin does not start a new model task and does not connect a Python package.

## Working process

1. **Prepare the package.** In a "Work in the main interface" task, use
   `plugins.prepare_authoring` when the user explicitly asks to implement a UI. The tool
   belongs to the `application` competence. Read `screph_catalog`, select the competence
   with `agent.use_competence` if necessary, and call the tool through `screph_call`.
   If the tool is not in the current catalog, report the limitation; the skill does not
   grant a shell. In a "Code work" task, start with step 2.

   Pass `plugin_id`, `title`, `objective` and `host`: `code` (default), `application`,
   `mode` or `workspace`. You cannot choose the path: Screph creates the new folder
   `~/ScrephPlugins/<plugin_id>`, which must not exist yet.

   The call first creates a proposal and writes no files. After the proposal is approved,
   the package is prepared in the background:
   - The action returns `state=pending` and `operation_ref`. The work is accepted, but the
     package is not ready yet.
   - The original live task waits for the package and opens its draft in Screph Code once.
   - `plugins.authoring_status` only reads the state and never opens windows. `prepared`
     means that the package is ready; `completed` means that the draft is also open in Code.
   - Stop or revocation before opening gives `cancelled`. A folder that was already created
     stays, but Code does not open.
   - `task_submitted=false` means that the request in Code has not been sent. The user
     sends the draft with the ordinary Code controls.
2. **Find the CDK in Code.** A package prepared by Screph contains it in `cdk/`, together
   with the archive `cdk/screph-cdk-v1.zip`. Otherwise use the directory or archive that
   was passed to you. A CDK contains `START_HERE.md`, `contract.json`, `api-index.json`,
   `manifest.json` and `modules/`. In a checkout of the Screph sources the documents are in
   `docs/cdk/`; the three JSON files are added only on export.

   Do not infer the location of the CDK from the current folder and do not look for private
   sources. If there is no CDK, prepare the domain model and the UI task, and name the
   missing artifact before implementing anything against the API. The user can get a
   package with the CDK through "Extensions…" → "Create with the Agent…".
3. **Choose the contracts.** Read [choosing a contract](references/cdk-workflow.md) and
   match every effect with an operation ID. `DATA_ACCESS_MAP.md` and `DATA_ACCESS_MAP.json`
   show which data can be read or changed, what can be started and what is closed. For a
   live API check the current host or tool catalog.
   - The `workspace` host serves the Selector, Capture, CV, Learning, Agent and Runtime
     work areas. Check `host.describe()['workspace_kind']` and mount UI only in the areas
     the user needs. Code has its own `code` host.
   - The main settings and account window is protected; a plugin must not change it.
   - Change data through the ports of its owners. Keep your own settings in
     `plugin.preferences`. For reversible changes of published surfaces use `ui.workspace`,
     which only the `code` and `workspace` hosts provide.
   - Obtain a new service after a change of project or session; an old port does not
     restore authority.
   - `owner_spi` and `proposed` operations are not callable; they require a new owner
     contract.
4. **Build the external package.** Keep it in a permitted user folder outside the Screph
   core. If Screph prepared the package, extend its template: `screph-plugin.json` and
   `plugin_src/plugin.py`. Otherwise start from a public example in the CDK. Prepare the
   manifest, a passive description, install/lifecycle, the domain model and standalone
   checks. Do not install the CDK typing stubs over the runtime and do not copy core
   implementations.
5. **Describe the UI.** Prepare a [UI subtask](references/ui-task.md) inside the current
   Screph Code. A package prepared by Screph already has `UI_TASK.md` with the objective of
   the user: add to it and keep the objective. In another package, read the template
   `assets/UI_TASK.md.txt` through `screph_skills` and write it as `UI_TASK.md` with the
   standard file tool.

   If the current catalog has a published Code subtask tool, use its exact schema, the
   current policy and the already permitted budget. Otherwise perform the UI as a stage of
   the current task. Writing a file does not create a child agent; do not claim that it did.
6. **Implement the UI** through published surfaces and scoped owner services.
   [Package and verification](references/package-and-verification.md) lists the boundaries
   and the checks. The corresponding owner applies annotation, CV, project and settings data.
7. **Hand the package over for review and connection.** The user opens "Extensions…",
   clicks "Connect folder…", confirms trust in the local code and restarts Screph.
   Preparation does not connect unknown Python. The public function that opens this window is
   `application_plugins.launcher.open_plugin_manager(parent, settings_manager=...)`; the UI
   owner passes the dependencies. Check that it is available in the supplied CDK. The Agent
   uses only the real tools of the current catalog. Do not install the package covertly from
   a shell and do not present a written file as a connected plugin.
8. **Report** the package path, the implemented UI and effects, the checks, the connection
   action required from the user and the unverified external systems. A file, a preview, a
   connection, a launch and a confirmed external result are different receipts.

The skill supplies knowledge. It does not add tools, permissions, model turns,
a scheduler, global application state or permission for input or equipment.
Stop and revocation of the current task apply to reading and actions as before.
