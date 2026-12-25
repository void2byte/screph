# LLM and Agent

Owners: `llm`, `ai_agent`, `runtime.agent_hosts`, `runtime.agent_skills`, `feedback`.
Machine-readable contract: [agent.json](agent.json).

## One Agent, two task types

The user sees one "Agent". The task types are "Work in the main interface" (`program`) and
"Code work" (`code`); the short badges are "Main interface" and "Code". `TaskKind` and the
mappings `task_kind_for_agent`, `skill_agent_for_task`, `task_kind_for_competence` are
published in `runtime.agent_skills`. The internal names `assistant` and `code` remain
transport roles. The task type selects knowledge only: permissions, providers, leases and
conversations stay separate.

`SkillLibrary(..., task_kind=TaskKind.CODE)` selects which skills are admitted. Without the
argument the type is derived from the internal role. The setting
`agent_skills.agent_policy` controls the filter by task type:

| Value | Name in the settings | Effect |
| --- | --- | --- |
| `specialized` (default) | "By task type" | Follows the `agents` metadata of the skill package |
| `shared` | "All skills" | No filter by task type |
| `assistant_includes_code` | "Code skills are also available for application work" | As `specialized`, plus code skills for `program` tasks |

The filter applies to the skill catalog in the prompt, list/read, explicit `$skill` mentions
and native attachments of the current model turn. `list_skills()` serves the settings UI: it
also returns unavailable rows with `enabled=False`, so it is not the model allowlist. Its
output contains `task_kind` and `task_profile_policy`.

A previously saved `shared` value is kept, and the UI reports that filtering by task type is
disabled. Rules for individual skills take precedence over this setting. The program mode,
the enabled sources and the native on/off state still apply. A change of task type, account,
project or policy revokes the current skill turn. A skill does not execute commands and does
not grant additional authority.

## Preparing a user plugin

The built-in skill `screph-plugin-authoring` is available to both task types. It explains the
common CDK, the source-free API, domain UI, packages outside core and checks. For a
repeating process the Agent may propose a custom plugin. A proposal by itself does not
create a package and does not start generation.

On an explicit implementation request the current catalog of the `application` competence
may provide `plugins.prepare_authoring`. First request `screph_catalog`; if necessary,
choose the competence with the standard `agent.use_competence`.

```json
{"plugin_id":"example.inspection","title":"Inspection","objective":"Create an inspection UI","host":"code"}
```

`plugin_id` matches `[a-z][a-z0-9_.-]{0,127}`, `title` is 1..160 characters, `objective`
is 1..4000; `host` is `mode|code|application|workspace`, default `code`. Arbitrary paths,
commands and CDK roots are not accepted. The package is created in the folder `<plugin_id>`
inside the plugin folder of the user's home; this folder must not exist yet.

1. Preview writes no files.
2. Apply requires the current scope and permission and the exact one-time preview. Stop and
   a change of owner revoke the preview.
3. Apply returns `APPLIED` with `state=pending`, an opaque `operation_ref`,
   `connected=false` and `task_submitted=false`. This means that the work is accepted. The
   package is not ready yet and Code is not open.
4. The standard Qt worker prepares the package files, the verified CDK and the text of the
   UI task.
5. The original live task waits for the worker and opens the approved draft in Code.

`plugins.authoring_status({operation_ref})` reads the saved state in the same context:

| Field | Value |
| --- | --- |
| `state` | `pending`, `prepared`, `completed`, `failed` or `cancelled` |
| `prepared` | Receipt of the created package |
| `code` | Receipt of opening the draft in Code |
| `error_code` | Error code, empty on success |
| `connected`, `task_submitted` | Always `false` |

This read-only tool never opens Code, even when repeated. `operation_ref` only identifies
the operation and gives no permission for a GUI effect. The draft can be opened once, and
only by the waiter of the original live task. The waiter first checks the current grant and
task, session, project, context, opt-in and owner. The right to open the draft cannot be
transferred and is not part of the JSON API. `completed` requires `code.opened=true` and
`task_submitted=false`.

Stop or revocation before opening gives `state=cancelled`. A folder that was already created
stays, and its receipt is available in `prepared` after the worker finishes. A failure while
opening Code gives `state=failed`; it also keeps the receipt and is not retried. An approval
from history without the original live task may prepare the files but cannot open Code.

The action does not send a new model turn and does not install or execute the plugin.
The user connects the folder separately in "Extensions…"; this requires a restart.
Preparation, connection, launch and the external postcondition are distinct. Installation
details and host scopes are in [Extensions](extensions.md).

## Verified UI context of a new Screph Code task

The Screph agent and connected agents get a message of the "Interface context" window directly;
that port is internal to the application. A new Screph Code task gets a verified package instead.
Prepare it in a worker, in one of two ways:

- `FrozenTaskContext.publish_for_task(*, root=None, media_store=None, checkpoint=...)`
  publishes the package and verifies it;
- `feedback.agent_context.prepare_context_task(receipt)` verifies a package that is already
  published: the document of format `screph.reviewed-ui-context.v1` and its PNG files.

Both return `PreparedTaskContext`. The receipt has exactly the fields `path`,
`document_sha256`, `draft_id`, `revision`, `media_count`. `receipt.path` is
issued by the package owner and is not a model argument.

`PreparedTaskContext(receipt_json: bytes, document: bytes, image_paths: tuple[str, ...])` is
frozen. The constructor and `values()` verify in memory the digest of the document,
identity/count and the fixed media paths. `receipt` and `payload` return detached dicts.
The object is not a permission token. The files may change after the worker, so the check of
the approved image digest at dispatch remains mandatory. The GUI part,
`open_codegen_context_task`, is described in [Code](code.md).

The verified UI pixels are frozen evidence. They do not confirm the current state of Canvas
or a window for input.

## Access from the current agent turn

The existing `ApplicationMcpServer` serves **the lease issued by the host for the current
turn**, not a global administrator session of the application. The CDK contains no
endpoint, bearer or way to join someone else's session. Do not create a second MCP server
to obtain authority.

| Tool | Input | Result and effect |
| --- | --- | --- |
| `screph_catalog` | `{}` | Fresh `tools` with names, execution modes and exact argument schemas |
| `screph_call` | `{name, arguments}` | Owner-validated payload; when images are permitted, native image content |
| `screph_skills` | `{command: "list"}` or `{command: "read", skill_ref, relative_path?}` | Catalog of the current turn or bounded text inside the selected skill |

Read the current catalog before a call: a change of competence may replace it.
The `execution` field of a catalog row has one of three values:

- `read` returns data;
- `prepare_for_confirmation` creates a proposal for the standard review;
- `execute_on_user_request` permits playback only after an explicit request of the user.

`AgentApplicationToolService` itself does not apply a proposal: after the first proposal
further calls are suspended until the review. Stop, closing and revocation of the lease
forbid new calls. A tool name or a confirmation in JSON/history does not restore a
permission.

`screph_skills` executes nothing. `skill_ref` belongs to the current turn; reading the text
does not permit installing dependencies, enabling MCP or changing rights. An unavailable
tool cannot be replaced by an arbitrary shell/Python.

## Reusable libraries

### Bounded requests with images from a CV plugin

The CV workspace publishes `host.service('llm.vision_advice')` if the composition has a
SettingsManager. `selection()` in the GUI returns only `profile_id`, `label`, `model_id` of
the selected CV role, without credentials and endpoint.
After an explicit Start and consent to images, the plugin calls
`open_session(expected_selection=..., image_root=..., allow_images=True,
max_calls=10, timeout_seconds=120, expires_seconds=3600)` in the GUI.
The permitted ranges are 1..100 for `max_calls`, 1..180 for `timeout_seconds` and 1..86400
for `expires_seconds`. The selected profile and model are fixed; if the selection changed
before opening, the call is refused.

The returned session has the worker method
`advise(system_prompt=..., user_prompt=..., images=[{'path':..., 'sha256':...}],
cancel_requested=...)`. Each call takes one to four PNG/JPEG files from `image_root`, up to
16 MiB in total. Before sending, the SHA256 is checked and the exact bytes are copied.
Requests go through the common LLM runtime with `expected_profile`, without fallback, tool
passthrough or hidden retries. `max_calls` counts attempts, including failed requests.
The response requires `image_sent=true`; the model text remains untrusted data.
The advice serves the plugin's own experiment and gives no authority over the live Agent or CV.

`session.close()` revokes new requests and passes cancellation to the one in progress.
The host revokes all issued sessions on unmount. The plugin keeps the existing
`QtJobController` and lifecycle blocker until the worker finishes and does not create a
second scheduler. A late response after Stop is not applied. The install hook and refresh
are passive: they do not open a session and do not send images. Only a real request shows
whether the selected transport supports images; the presence of a profile does not.

Source checks: `tests/test_plugin_vision_advice_port.py`. Connecting a model, the quality
of its observations and the built package require separate evidence.

### LLM requests and connections

`llm.core` exports request/response/profile/role/usage DTOs and
`invoke_llm(request, *, profile_service=...)`. An explicitly injected `LLMProfileService`
is required. `LLMRuntimeRouter` has a synchronous `invoke` and an asynchronous `ainvoke`.
This is a library API for the caller's own scope, not a right to change the profiles of a
running Screph.

`LLMInvokeRequest` fixes `profile_id`, `feature`, prompts, the selected model, response
parameters, images and the cancellation callback. With `expected_profile` the request is
rejected if the profile differs from the one permitted earlier. The response contains `text`,
the actual `profile_id` and `model`, `usage`, `latency_ms`, `warnings`, `request_id`,
`image_sent` and `error_code`. Usage is not a full billing/audit receipt.

`LLMConnectionService` provides connection definitions, state and role-filtered models.
An explicit `refresh_models` may make a network request. The connections form a finite
catalog. A custom OpenAI-compatible endpoint is a setting of an existing adapter, not a
registration of a new engine.

Fix the role, profile, model and data consent before a network call.
A provider error does not permit fallback. Credentials stay with the secure-store owner;
the existing Python secret getters are not CDK tools.
A native host is reused through separate leases; a shared process does not combine the
account, history, tools and permissions of consumers.

## Interface and task draft

A `workspace` contribution in an Agent window receives `workspace_kind='agent'` and the port
`host.service('agent.workspace')` for the task "Work in the main interface". Call the port in
the GUI thread. `snapshot()` returns `workspace_id`, `session_id`, `generation`, `task_id`,
`task_kind`, `phase`, `draft_revision`, `draft_chars`, `max_draft_chars` and `busy`.
`task_kind` is always `program` in this port. History, system prompts, provider credentials
and permission state are not issued.

`stage_task(message, expected_draft_revision=...)` appends text to the current draft,
keeping what was typed earlier. Pass the `draft_revision` from a fresh `snapshot()`. The
common Code/Agent limit is 1 Mi characters (1048576), including the previous text and the
separator; exceeding it is rejected without truncation. The method returns
`task_submitted=false`; it does not change the model, skills or permissions and does not
send a request. The call is rejected while the window is busy, after a change of session or
context, and with an old draft revision. After a change of session or context, call
`host.service('agent.workspace')` again to obtain a new port.

Qt may normalize CRLF line breaks and paragraph separators. The receipt returns
`editor_normalized`, `requested_sha256` of the whole requested draft and `draft_sha256` of
the actual composer text after appending.

User-selected UI elements and approved images are passed through the existing Feedback
review and PreparedTaskContext. Raw plugin JSON does not replace the confirmed package.
A Code task has a separate scoped `code.workspace` and `code.documents` — [Code](code.md).

## Owner composition and gaps

`AgentActionRegistry.register(ActionSpec)` and
`AgentActionRouter(registry=..., adapters=..., policy=...)` let an owner assemble a specific
runtime. `ActionSpec` contains stable kind/competence, adapter key, risk, permission/policy
flags and input schema. `AgentAdapter` separates `preview`, `apply`, `revert`; a mutation is
re-validated by the domain owner. This is `owner_spi`, not an external way to register into
the live Agent.

Two external contracts do not exist yet:

- A host-issued port for contributing an ActionSpec/adapter. It requires finite schemas, an
  owner lease, revocation, policy/revision guards and Stop.
- Discovery of an external provider/backend for a new engine. It requires a passive factory,
  account/endpoint scope, cancellation, usage and fail-closed admission.

History and native tool metadata grant no new rights. Saved images are checked again for
consent and model capability on every turn.
