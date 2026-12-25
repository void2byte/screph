# Screph Code and IDE

Owners: `ide_interaction`, `ide_interaction.codegen`,
`ide_interaction.agent_handoff_v2`. Contract: [code.json](code.json).

## From opening to execution

Four effects have separate signs of success: opening a document, delivering immutable
context, sending a model turn, executing the application program. Opening an editor or
acceptance of a URI by the operating system does not confirm the other stages.

To open a file in a workspace you specify, call
`open_codegen_workspace_file(workspace_root, file_path, project_json=None,
settings_manager=None, parent=None)` in the GUI thread of an existing QApplication.
The file must exist inside `workspace_root`. The call keeps unsaved edits of an already
open document and does not start an agent.

A connected mode plugin opens a prepared package through
`host.service("project.target").open_package(absolute_path)`. Obtain the port again for
each action. The exporter must check the receipt, source/review/draft and target before the
call: the port does not repeat this check. The package opens in the code tool selected by
the user. The call returns `None`, so it confirms neither the opening nor a model dispatch.

## External tabs and tasks

The Code window accepts a registered `PluginContribution` through the common
`application_plugins`. `host.describe()` lists the slots, services and surfaces that are
actually available. `host.add_widget(widget, slot=...)` mounts your own QWidget as a tab of
the side panel (`code.sidebar`) or of the tools panel (`code.panel`).
`host.add_action(action, slot="code.menu")` adds a QAction to the "Extensions" menu.
The "Extensions…" command in the same menu opens the common manager of local packages.

Register a `PluginHandle` through `own_lifecycle` before any installation step that can
fail. When the window closes, Code first asks about unsaved documents. If the user cancels,
the plugin keeps running. After closing is approved, Code revokes the ports, requests Stop
and waits until `transition_blocker` returns `None`; only then does it remove the tabs.

A contribution can hide built-in surfaces through `PluginContribution.hidden_surfaces`.
The allowed IDs are `code.files`, `code.objects`, `code.runtime`, `code.terminal`,
`code.plan`, `code.changes`, `code.tasks`, `code.requests`, `code.materials`, `code.agent`.
When the contribution is removed, the previous user state is restored.

`host.service("code.workspace")` issues a port of one workspace and generation.
`snapshot()` returns `workspace_id`, `root`, `project_path`, `generation`, `task_kind`,
`task_type`, `busy`, `active_document`, `documents` and `documents_truncated`.
`documents` contains up to 100 open documents inside the workspace root. Documents outside
the root, including those reached through a symlink/junction, are excluded; if such a
document is active, `active_document` is `None`. Document metadata contains `document_id`,
`path`, `version`, `dirty`, `language`; there is no text.

`open_file(relative_path, expected_generation=...)` opens an existing file through the
editor owner and keeps unsaved edits. It rejects an absolute path, a drive, `..`, a
symlink/junction in the path, leaving the root, a stale generation and a busy window.
The window is busy during a document operation, an agent request, a Desktop handoff or
the execution of a program. To change or save a document, use `code.documents`, described
below.

`stage_task(message, expected_generation=...)` appends text to the task draft without
sending it. The generation and busy checks are the same as in `open_file`. The common
Code/Agent limit is 1 Mi characters (1048576), including the previous text and the
separator. Exceeding it is rejected without truncation. The call returns `opened`,
`task_submitted=False`, `task_kind="code"`, `generation`, `requested_sha256`,
`draft_sha256`, `editor_normalized`. Qt may normalize CRLF and paragraph separators:
`requested_sha256` refers to the whole requested draft, `draft_sha256` to the actual text
of the composer after appending.
Backend, model, permission mode and terminal approval remain the ones chosen by the user.
In the interface it is the single "Agent", badge "Code", task type "Code work"; no
additional process is created.

The public `open_codegen_plugin_task(workspace_root, message,
settings_manager=None)` opens an explicitly specified existing workspace and calls the same
staging without sending. It also returns `workspace_root`.
If an earlier opened window has switched from this folder to another one, a separate window
is opened for the original folder; the previous draft and documents are preserved.
An existing QApplication and the GUI thread are required.

`open_codegen_context_task(*, prepared, settings_manager=None)` opens a task with a
reviewed UI context. It accepts a `feedback.agent_context.PreparedTaskContext`, which a
worker prepares through `prepare_context_task` or `FrozenTaskContext.publish_for_task`.
Create the frozen context with `FrozenTaskContext.from_draft(draft)`.
The GUI uses only immutable memory values: there is no PNG decoding or packet reading here.

The call creates a new workspace `feedback/agent_tasks/code-<uuid>` in the Screph user data
folder and never reuses the last Code window. `context.json` and the approved PNG files
become ordinary file attachments with an expected SHA-256; no Canvas identity is invented
for them. The approval is bound to the attachment path exactly as written. If a
symlink/junction later redirects this path, the expected SHA-256 still applies and the
attachment is rejected.
Before dispatch a worker checks the bytes, rejects links and changes, and writes a verified
copy through the existing `StagedArtifactManager`. The selected model and the backend
consent are kept; the task is not sent. The result contains the `stage_task` fields and
`workspace_root`, `context_sha256`, `media_count`.

## Production Handoff

`prepare_agent_handoff` accepts an explicit workspace, canonical project path, adapter
profile, objective and delivery resources. It returns an `AgentHandoffPreparation` bound to
one saved publication.
Production versions: Handoff **2.0.0**, task **3.0.0**, transport **2.1.0**.

Main types: `AgentTask`, `GenerationManifest`, `GenerationPointer`, `ResourceDescriptor`,
`AgentCapability`. Resources form a verifiable immutable closure. Do not replace the
session/request identities, acknowledgement and control records with your own mailbox or a
folder of JSON files. `projection_strategy_id` accepts only strategies from a finite catalog.

A prepared context does not permit automatic sending. Backend, role, model, permission mode
and terminal approval are fixed by the owner of the new request.
A path from redacted history is a display value and gives no authority over a file. Use the
exact saved/delivery receipts issued by the owner and a current generation.

## Application program

`build_python_final_code_launch_spec` creates an immutable launch spec for a `.py` file. It
fixes the source, the interpreter, the program arguments and the environment.
`FinalCodeExecutionService` accepts this spec and provides `start`, `snapshot`,
`subscribe`, `stop`, `wait_terminal`, `close`. A subscription has its own `close()`.

Starting a program requires a separate permission. `start` and `stop` return before the
process finishes. After `stop`, call `wait_terminal`, check the terminal receipt in the
returned snapshot, then call `close`. A separate process is not an OS sandbox.
Keep working sources, generated context and execution outputs in separate stores.
Filesystem mutations keep journal/conflict checks and an access area visible to the user.

## Documents of the current Code workspace

`port = host.service('code.documents')` works only with the open documents of this
workspace; the global registry of editors is not exposed. `documents()` returns up to 100
rows with `document_id`, `title`, `revision`, `read_only`, `can_save`, `dirty`.

`read(document_id, expected_revision=...)`, `apply_replace` and `save` return
`operation_ref` and `state='pending'`. Check `operation_status(operation_ref)` until the
state is `completed`, `failed` or `cancelled`. The editor performs one operation at a time:
a new one is rejected while the window is busy or another operation is pending.
A completed read returns the exact text after the checkpoint. A document longer than
120000 characters is not truncated: the read fails.

`preview_replace(document_id, text, expected_revision=...)` gives a one-time
`preview_token` and a bounded diff and does not change the buffer. The text is limited to
120000 characters, and a port keeps up to 16 previews.
`apply_replace(preview_token)` passes the change to the existing Monaco owner; `completed`
requires confirmation by the editor. A later edit by the user after the preview causes a
stale refusal. A rejected call also consumes the token: create a new preview to retry.
`discard_preview(preview_token)` removes the candidate.

`save(document_id, expected_revision=...)` separately saves the document through the
standard workflow; editing by itself does not write the file. A replacement changes the
revision: for the next call take `revision` from the completed `operation_status`.
Native Undo stays with the editor.

`cancel(operation_ref)` applies only to the operations of this port instance.
When the plugin closes, the port is revoked before Stop/drain and its own pending jobs are
cancelled. `mutation_applied=None` on a cancellation means that the change had already
started and its result is unknown; it does not guarantee a rollback. The port is bound to
the workspace generation; after switching, obtain a new service.

Saving a file and the Monaco response are separate stages. If the file was written but the
editor confirmation ended with an error, the status has
`state='failed', mutation_applied=True`. The file is not rolled back. Immediately before
writing, the worker checks again that the port is not revoked and the generation is
current. The workspace scope and document revision are checked when the operation is
accepted and at the checkpoint.

Code also publishes `ui.workspace`, `plugin.preferences` and the read-only
`settings.appearance`; see [Shell](shell.md), [Settings](settings.md).

## IDE and language services

`CodeInteractionManager` selects an existing integration. `set_mode(mode)` returns the
integration for `codex_cli`, `pearai`, `codex_vscode`, `codegen`, `trae`,
`window_commander` or `generic_manual` and does not save the choice. `get_backend()` and
`get_display_name()` follow the mode saved in the settings. There is no external
`register_backend`.

`MonacoLanguageServiceRegistry(external_providers=...)` accepts an
`ExternalLanguageServiceProvider` with `capability`, then provides `capabilities()` and
`require(language=..., feature=...)`. The registry describes capabilities and does not start
a process. Pass it to the editor host constructor; this is `owner_spi`, and a running editor
accepts no registration.
The Monaco contract is **7**. An LSP process belongs to the owner that created it; URI,
document generation/version and UTF-16 ranges are checked before a response or a change of
a dirty buffer.

## Gaps for an external extension

There is no discovery and host registration of a new IDE/editor/backend. A passive
descriptor, workspace authority, availability and teardown are needed.

Importing Python names gives no authority over an already running editor or native agent
session. In the contract the exports are marked `library_only`, except `CodeWorkspacePort`
and `CodeDocumentsPort`, which are marked `external`. Obtain these ports through
`host.service(...)`.
