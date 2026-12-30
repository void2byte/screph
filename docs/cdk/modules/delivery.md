# Documentation, translations and runtime delivery

Owners: `gui.docs`, `i18n.translation_manager`, `runtime.dependencies`.
Contract: [delivery.json](delivery.json).

## User help

The saved offline help is a fixed catalog of user pages with their images. Read it through
`gui.docs.data`:

- `load_doc_pages()` returns all pages;
- `get_doc_page(page_key)` returns one page;
- `get_doc_page_content(page_key, language_code)` returns a page and the media used by its
  text in the given language;
- `normalize_doc_target(page_key, anchor=None)` returns the key of an existing page and an
  existing anchor.

An unknown page key resolves to the `index` page. An anchor that the page does not have
becomes `None`. If the saved copy is missing or invalid, reading first restores it from the
copy supplied with the program.

The online site and the saved copy have different catalogs and are updated separately. An
internal document does not become a user page automatically.

`get_documentation_service()` from `gui.docs.service` returns the only
`DocumentationRefreshService` of the application. Call its methods in the GUI thread.
`start(*, force=False)` refreshes the saved copy from the site in a worker thread. The call
does nothing if a refresh is already running. With `force=False` the worker does not use the network if the last attempt was less
than an hour ago or if a valid copy was refreshed less than a day ago. `force=True` skips this
check. An extension must not start a refresh from a descriptor or a passive UI update.

The worker receives plain data, not Qt objects. It publishes text and media together in one
atomic step. `shutdown()` revokes the right to publish: a blocked network request may finish
later, but it can no longer write the cache. The application calls `shutdown()` on exit, and
the service cannot be started again after that.

There is no external `register_doc_page` or provider hook. Do not add the help of an extension
by editing the common cache. A finished text, a deployed site and a page in the installed
offline copy are three different facts; confirm each one separately.

## Translations

`get_translation_manager()` returns the only `TranslationManager` of the application. The
application creates it by passing its settings manager in the first call. Before that, a call
without a settings manager raises `ValueError`.

The manager provides `get_current_language`, `get_available_languages`, `change_language`,
`register_widget`, `unregister_widget`, `update_registered_widgets` and `cleanup`.
`change_language` switches the whole application and by default saves the choice, so only the
owner of the language setting calls it.

Registration of an observer has the status `owner_spi`: parts of Screph use it, an external
package cannot. The widgets of an extension handle the ordinary Qt `LanguageChange` event. The
configured language can be read through `settings.appearance` if the host issues this service,
see [Settings](settings.md).

`register_widget(widget)` accepts a live QObject and does not become its lifetime owner. After
a language change the manager calls `retranslate_ui()` on every registered object that has
this method. Registration itself does not call it. The code that registered a surface calls
`unregister_widget` when it closes the surface. It must not call `cleanup`, which stops the
shared manager for the whole application.

Both `retranslate_ui()` and the handling of `LanguageChange` must preserve the task state, the
selected model and the active runtime session.

New strings, tooltips and accessible names must be statically extractable in the context of
their owner. Do not translate IDs, `objectName`, paths, schemas and provider or model
identifiers. An ordinary UI change is not a reason to extract, compile or translate all
catalogs. There is no hook for registering the catalog of an external package.

## Runtime readiness

`RuntimeDependencyService(settings_manager=...)` uses the environments selected by the user.
Without a settings manager it uses the default selection from the component manifest, which
can differ from the user's choice.

`load_snapshot()` returns the saved state and does not probe the components. If there is no
saved state or it belongs to another platform, the snapshot is built from the manifest and its
`last_probe_at` is empty.

`refresh_status(...)` is a separate explicit probe. It starts interpreters and executables to
check them, so call it in a worker thread. Its keyword parameters are:

- `component_ids=None`: the components to probe; `None` means all of them;
- `save=True`: write the snapshot to the shared saved state;
- `notify=True`: call the subscribers synchronously in the calling thread. A worker passes
  `notify=False` and returns the snapshot to the GUI owner through a queued result;
- `cancel_check=None`: a function called between the steps; it cancels the probe by raising an
  exception;
- `python_probe_timeout_sec=15`: the time limit for one Python probe, from 1 to 60 seconds.

The user selects one source for each component. An extension must not replace this choice.

| Source | Meaning |
| --- | --- |
| `local` | An environment installed and managed by Screph |
| `global` | An environment that already exists on the computer |
| `custom` | A path chosen by the user |
| `install_global` | Resolved in the same way as `global`; the installer creates no targets for it |
| `skip` | The component is not used |

`python_command_for_component(component_id)` returns the Python command for the selected
source. For `local` and `custom` this is the configured path. For `global` the method probes
the interpreters found on the computer and returns the first suitable one, so it can block. If
the component is disabled or skipped, or its environment is missing, the method raises
`RuntimeDependencyServiceError`. It never falls back to another source.

Report an unavailable runtime as a blocker. A failed import must not trigger an installation.
Neither a probe nor the readiness of a capability gives permission to repair anything.

## Installation and qualification

`RuntimeDependencyInstaller` prepares an installation in three steps:

1. `build_targets(snapshot, *, include_valid=False)` creates targets for the enabled components
   with the source `local` that are not ready. `include_valid=True` adds the ready ones.
2. `validate_target_payloads(targets)` returns the problems found in the payloads. This check
   can unpack a selected runtime pack into the cache.
3. `create_install_operation(targets, *, component_states)` creates an operation but does not
   start it. `component_states` maps component IDs to their states from the snapshot.

`run()` of the operation performs the installation and blocks the calling thread, so call it in
a worker. An operation runs only once. `request_stop()` requests Stop. The operation owns Stop
and cleanup: keep the object until its `cleanup_complete` is `True`. For removal use
`build_remove_targets(snapshot, *, selected_component_ids)` and
`create_remove_operation(targets, *, snapshot)`; the same rules apply.

The component, its packages and the manifest are bound to the version, platform, required
files, digest, signature and selected source. Do not introduce a second package installer and
do not install packages by guessed names.

Download, installation and removal are separate effects, and each needs its own permission.
Installing `codex.runtime` or `ocr.neural.runtime` can also download the payload. Obtain both
permissions before you call `run()` for them.

Source tests, qualification of a runtime pack, the frozen build, the assembly of the installer
and publication are verified separately. A fix in the source does not update an EXE or a
runtime pack that is already built. Reading the CDK or a descriptor does not start a full
build, a download, a publication or an update.

## Gaps for an external extension

Three separate scoped contracts are missing:

- a catalog of the extension's own help pages and resources;
- registration and revocation of its translation catalog;
- registration of a runtime component and its repair action.

Acceptance checks IDs and locales, the URL and media policy, atomic offline publication,
provenance and signatures, the user's source selection, and Stop and drain. Until these
contracts exist, the `library_only` exports describe reusable mechanisms. They give no
authority over the shared delivery, the language setting or the runtime installation of the
running application.
