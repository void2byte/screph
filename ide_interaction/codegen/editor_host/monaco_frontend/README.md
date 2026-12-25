# Screph Monaco Frontend

This folder contains the source for the active Monaco editor bundle used by
Screph Code.

The current bridge contract is v7. The number is set in two places:
`EDITOR_CONTRACT_VERSION` in `src/main.js` and `MONACO_EDITOR_CONTRACT_VERSION`
in `../configuration.py`. When the contract changes, update both and rebuild the
assets: the host rejects a bundle that reports another version.

The host supplies a publication identity in `version` and repeats it in
`generation`. Events from retired publications are ignored. The exception is
`selectionChanged`: it carries no publication identity, so the host checks only
its document ID and URI.

`reconcileDocuments` transfers text directly from the live browser models before
replacing file URIs. Open files moved to the trash become drafts without a file
path; saving such a draft requires Save As.

`captureSelection` reads the live selection when the user attaches code to feedback.
The command checks the document ID, URI, generation, publication version, document
version and UTF-16 offsets of the selection. The response contains the exact range and
the selected text with its original whitespace and line breaks. A selection larger than
8 KiB in UTF-8 is rejected, not truncated. The command does not change the model, the
selection, the undo history or the read-only state. Python runs one capture at a time and
waits up to 5 seconds for its response. The feedback attachment identifies the editor and
the document by random tokens instead of local paths.
`tests/test_codegen_feedback_webengine.py` checks this command in the built editor.

`revealRange` addresses one live document by its document ID, URI, immutable
publication generation, and current document version. In this request `version`
is the document version; the publication identity is in `generation`. Lines and
UTF-16 columns are one-based, and the end of the range is exclusive. Monaco sends
`rangeRevealed` with `success: true` only after it has selected and revealed the
exact range. For a stale, closed, or out-of-range request it sends
`success: false` and changes no model.

`configureNavigation` supplies the translated label of the context menu action
that shows linked objects. The action sends a `domainNavigationRequested` event
bound to the same document identity and does not replace language navigation.

`setNavigationLinks` publishes at most one Canvas label (CodeLens) per linked source
line. The command is bound to the current URI, generation and document version; a label
from a stale publication does not navigate. A click sends the same
`domainNavigationRequested` event with `inline: true`. The labels disappear when the text
changes, the publication is replaced or the document is closed.

`activateDocument` reuses a live model without replacing its text or undo stack.

`checkpointDocuments` makes the requested models read-only in the editor and returns
their current text and publication identities. `finishCheckpoint` then handles one
action per document:

- `saved` sets the new saved baseline and keeps any later edit;
- `reload` loads the supplied disk text;
- `edit` replaces the text as one undoable step;
- `close` checks that the document can be closed.

If a model to be reloaded, edited or closed changed after the checkpoint, Monaco
keeps the newer text and replies with `success: false`. Monaco does not close a
document itself: Python accepts the successful reply, sends `closeDocument` and then
`releaseCheckpoint`. After an error or a timeout Python sends only
`releaseCheckpoint`: the models stay open and the checkpoint no longer blocks editing.

External LSP completion maps Monaco's zero-based trigger kinds to LSP's 1–3
values. It preserves empty replacement text, Method kind (Monaco value 0),
separate insert/replace ranges and snippet placeholders. The Python LSP client
advertises these supported completion capabilities during initialization.

## Build

A source checkout contains no built editor. Until you build it, Screph Code and the
Python editor of the CV node report that the editor is missing; the rest of Screph works.

1. Install Node.js 20.19 or later in the 20.x line, or 22.12 or later.
2. Run two commands in this folder:

   ```sh
   npm ci
   npm run build
   ```

   The build writes `index.html` and `assets/` to `../monaco_assets`. Screph Code serves
   that folder itself through `../asset_server.py`. No other file is needed to run Screph
   from source. Open Screph Code again after the build.
3. Before committing a frontend change, test the built editor from the repository root:

   ```sh
   python -m pytest tests/test_codegen_monaco_range_webengine.py tests/test_codegen_file_operations_webengine.py tests/test_codegen_feedback_webengine.py
   ```

Git ignores the generated files; commit only the sources in this folder.

The packaging scripts of the Linux release are not part of the published source code.
They run the same build and also write `../monaco_assets/build-receipt.json` with the
hashes of every file in this folder except `node_modules`. After any change here,
including a change to this README, the release build must write the receipt again.

`tests/test_codegen_file_operations_webengine.py` runs the built editor without showing
a window. It delays WebChannel edits across rename/trash, Save, Reload and Close,
including a lost final acknowledgement and real Monaco Undo after Save. It requires local
Monaco assets and QtWebEngine, and does not launch an LLM or LSP child process.
