# Data, privacy and feedback

Owners: `data_privacy_center`, `feedback`, `auth.chat`, `gui.feedback`.
Contract: [privacy.json](privacy.json).

## Inventory and cleanup

`DataSurfaceDescriptor` declares the area/owner ID, data class, scope, coverage
key and cleanup capability. `InventorySnapshot` contains the file, directory and byte
counts, the inventory generation, the status and the reasons for an incomplete
traversal. The statuses `incomplete`, `cancelled` and `error` do not mean that there is
no data.

`DataPrivacyService.inventory()` queries only the registered providers. The caller can
set the entry and time limits; the provider enforces them and defines how symlinks and
reparse points are handled. The center does not fall back to scanning arbitrary folders
and does not read the contents of inventory-only native histories/accounts.

`preview_cleanup(area_id, policy)` asks the owner for a `CleanupPlan` and returns it.
`execute_cleanup(plan)` passes that same plan to the owner and checks the
`CleanupReceipt`. The service verifies the area/owner/policy identity. It accepts only an
unchanged plan from its own preview, once and before the plan expires. If the saved
policy has changed since the preview, the call fails and a new preview is needed.

Before deletion the owner checks the plan expiry, inventory generation, digest, that the
files are unchanged and any active leases. An `inventory_only` area has no way to delete
data through this service. If the receipt cannot be saved after the cleanup, the deletion
is not rolled back; the returned receipt then contains the reason code
`receipt_persist_failed`.

The provider protocol is split:

- `DataInventoryProvider`: `provider_id`, `descriptors()`, `inventory(request)`.
- `DataCleanupProvider`: `preview_cleanup(area_id, policy)`,
  `execute_cleanup(plan)`.

`DataProviderRegistry.register()` and `validate()` apply to one explicit
registry instance. Provider/area IDs and coverage keys are unique; the parent area
exists. This is an `owner_spi`; the default composition is finite and there is no
external live registration service.

## Feedback draft and consent

`FeedbackDraft`, `FeedbackStore` and `export_context` are local library
APIs. An observation records the owner's native identity/revision at the moment of
capture. Identity must not be reconstructed from a class name, path, row index or
"last active" object. Reading the context does not start a computation.

Text, observations and approval of an image/selected code have separate
states. `delivery_context` and `delivery_media` are the single projection for
viewing, export and freeze. When `inline_references` is enabled, the projection contains
only the observations linked in the text: removing a link excludes its data from
delivery but does not delete the stored image. A new `FeedbackDraft` has this mode
disabled by default and delivers all its observations. Refreshing an observation revokes
the approval of its image. Generic QObject introspection and reading input fields, paths
and secrets are forbidden.

## Context for a Screph Code task

`FrozenTaskContext.from_draft(draft)` fixes
only the selected delivery projection. The draft text must not be empty. Run the next
calls in a worker. `publish_for_task()` copies the exact approved PNGs, writes the
document last and verifies the resulting package. `prepare_context_task(receipt)`
verifies a package that is already published. Both return an immutable
`PreparedTaskContext`. The package is limited to 1 MiB of JSON; media have their own
limits and SHA-256. `prepared.values()` checks the structure in memory and reads no
files, so the GUI can call it.

The GUI owner rechecks the draft revision. Editing the draft, changing the recipient or
task type, cancelling or closing the window revokes a result that arrives later. The handover creates a new task
draft without sending it to a model and without clearing the shared `FeedbackDraft`.

A code task receives the document and images as ordinary attachments with mandatory
digests. The worker rechecks them before model staging and rejects an attachment whose
file has changed or whose path has been redirected. A UI snapshot does not become a
Canvas frame, and a saved object reference does not grant live authority. The packages
stay in the local feedback area and are counted by its inventory. This area is
`inventory_only`: there is no published automatic deletion of this data.

`read_context_package(path, expected_sha256=...)` and `prepare_context_task(receipt)`
work with an explicitly passed package. Access to a live workspace or a user draft
requires composition by the corresponding owner; importing the library grants no such
access.

## Sending and retrying

A frozen `Submission` stores the exact wire bytes and the original draft revision.
`validate_wire(value, support=None)` checks the schema, policy and digest; when the
server capability is passed in `support`, it also checks the recipient and the server
limits. `validate_receipt` checks the response. Versioned context schemas
and closed metadata/media policies are supported; the client and the server check
them independently.

The helper uses `screph-support-chat.v1`: `protocol.describe`, `chat.fetch`,
`chat.send`, `chat.submit-context`, `chat.submit-context-media`,
`attachment.download`, `chat.shutdown` and typed errors. The HTTP API belongs to
`SupportChatHttpClient`. Its `submit_context()` takes the `submission.wire` dictionary and
sends context without images; approved images go through
`chat.submit-context-media`. `close()` closes only a session that the client created
itself.

A network send requires an explicit instruction. The CDK does not hand out the auth
context or a bearer token. An unknown send outcome requires an explicit retry with the same
bytes, idempotency key and recipient scope. Editing the draft does not change what is
pending; after recovery nothing is sent automatically. An auth/capability
error is not bypassed through the old text/image endpoint or a guest session.

## Gaps

Two contracts are missing. An external data area needs a host-issued port with coverage,
budgets, lease-aware cleanup and receipt persistence. External observations need a scoped
provider SPI with a closed metadata policy, native identity and separate
media/code approval.

The exports of `feedback.agent_context` have the `external` audience; the other Python
exports of this module are `library_only`. None of them gives access to a live draft, user
correspondence or arbitrary deletion.
