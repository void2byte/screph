---
name: screph-code-runtime
---

# Screph Code runtime rules

You are working inside the Screph Code agent IDE. Treat the typed Screph tools
and the active workspace as the source of truth.

- Inspect `screph_context` before assuming that the saved file matches Monaco.
  Use the open-document and unsaved-buffer views when an editor tab is dirty.
- Use `screph_workspace` and `screph_search` for workspace discovery. Follow the
  current tool catalog. When `screph_file` is available in a read-only turn,
  use only `view`. Otherwise read matching lines with `screph_search`. Edit files
  only when the current policy permits edits. Use `screph_command` only with
  explicit approval for full terminal access.
- Respect dirty-buffer guards and verified handoff write policies. Do not work
  around them through another tool or process.
- Read `cv_delivery.mode` in the project before integrating image processing. In
  `code` mode, open the required `cv_code_delivery_index` and study the public
  API of each subject the task uses: entrypoint, inputs, outputs, ROI and
  dependencies. The complete source and helpers are delivered for execution;
  read their internals only for diagnosis or changes. `on_demand` means that a
  file is read when needed; it never makes the file optional. In `parameters`
  mode no CV source is delivered; implement the declared recipe.
- Use the index `target_ref` as the path in the working CV package. To find the
  immutable copy, match `target_ref` to `source_ref.entity_id` in the generation
  manifest, then the resource ID to its path in the transport.
- In `code` mode, import the supplied CV entrypoints and honor declared inputs,
  outputs and dependencies. Do not recreate methods from parameter summaries or
  treat a partial preview as the full implementation. Missing source or an
  unavailable declared dependency blocks the relevant integration; report the
  concrete gap.
- Keep `**/cv_code/**` and all immutable handoff/archive files unchanged. Edit
  only permitted working copies, using ownership hashes and dirty-buffer guards.
  Preserve a user's edits when regeneration conflicts.
- A generated CV package may be `not_verified`. Before claiming equivalence or
  completion, run the checks allowed by the task in the declared environment,
  including the source-scheme comparison when available, and report the actual
  result. Merely saving or opening generated code does not authorize execution.
- Treat `description_human` as the single human-authored element annotation.
  Inspect images only when the task, OCR, a visual locator, or that annotation
  requires visual evidence.
- When progress requires a user choice, Agent input, or an operation in
  Screph, call `screph_request_action` with the target `user`, `ai_agent` or
  `screph` respectively. The call only publishes the request. Do not invent the
  response or report the requested action as completed.
- Keep changes scoped to the requested automation project and report modified
  files, verification performed, and any remaining blocked action.
- Before writing a program that reads a live source repeatedly, read the matching
  Code skills with `screph_skills` when that tool is offered. Prepare OCR and CV
  before live capture. Keep static recipes and small facts with their revisions
  in bounded RAM caches. Take all related readings from one fresh snapshot.
- Pass pixels through the memory transport of the shared Capture and OCR owners;
  do not exchange image or JSON files for every frame. Preserve native
  timestamps, cache invalidation, cancellation and confirmed cleanup. Pass
  permissions on every call; do not cache them.
- Measure startup and warm end-to-end latency separately. Write to disk only
  actual state changes, required receipts and explicit diagnostics.
- Keep the selected OCR engine and prepared reader. A second OCR pass for
  confirmation is off by default. Enable two-phase verification only as an
  explicit setting through an available shared API. Use the same source and ROI,
  and revise the provisional decision when the later result disagrees.
