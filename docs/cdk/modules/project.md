# Projects, artifacts and the target environment

Owners: `project_core`, `schemas`, `screen_selector.selector.persistence`, `mode_plugins`.
Contract: [project.json](project.json).

The CDK distinguishes two canonical project formats. The program saves and opens the canonical Selector JSON **0.3.0**. The foundation envelope **1.0.0** belongs to the library toolkit and to frozen snapshot export; it does not replace the Selector reader and writer. Both formats have `json_role="canonical_project"`. In addition, `schemas.project_validation` and `project_core` export constants with the same names, for example `CANONICAL_PROJECT_SCHEMA_VERSION`, but with different values. Identify the format by `$schema` and `schema_version`.

A current canonical document contains the schema URI in `$schema`, `json_role="canonical_project"` and the exact `schema_version="0.3.0"`. The schema uses JSON Schema Draft 2020-12; the schema files it references must match the reader. Structural validation does not save the project, does not resolve a live target and does not prove that all external files exist.

`host.service("project.target")` reads and changes the target platform of the current project for the active mode and context. The Selector and CV workspace hosts and the mode ExtensionHost provide this service. After the source, project or target changes, prepare the output and its receipt again. Selecting Code or passing a package does not run the application program.

The storage, path, hash and lock APIs of `project_core` are useful for your own sidecars and for artifact writers approved by the owner. They do not give an external plugin the right to overwrite the open canonical Selector project. The storage scope and root must belong to the calling owner.

Publication has separate outcomes: canonical commit, derived export, Code/Handoff delivery and actual execution. Report partial success as such; do not reduce these outcomes to one boolean. [Selector authoring](selector.md) and [runtime execution](automation.md) use different guards.

## Statuses and access

`public_python` means an existing callable Python API. `host_port` means a scoped service of the active host. `owner_spi` denotes an internal integration seam: it has no promised external access or public stub in this module. `library_only` in the API inventory allows you to use a library instance and promises no connection to the owner of the current application.

## Operations and limitations

### project.current_selector_schema

Status: `public_python`. Scope: `saved_selector_project`. Thread/lifecycle: `caller`.

The current production reader accepts a `canonical_project` document with schema 0.3.0 and the URI `https://screph.local/schemas/screph-project-0.3.0.schema.json`.

Access: `schemas.project_validation`

Contract: `validate_canonical_project_schema(payload, *, max_errors=100) -> tuple[str, ...]; canonical_project_schema_validator(schema_version='0.3.0')`.

Effects: `read_schema_resources`, `validate_json`.

- `validate_canonical_project_schema` returns the error messages; an empty tuple means that no errors were found. An unsupported version is returned as an error. `canonical_project_schema_validator` raises `ValueError` for it.
- The Draft 2020-12 schema files and local referenced resources must be shipped consistently.
- Structure validation does not perform Save, does not resolve a live target and does not confirm all external assets.
- Do not substitute the foundation v1 envelope for the current format and do not declare two parallel readers of the current project.

### project.project_target

Status: `host_port`. Scope: `active_plugin_project`. Thread/lifecycle: `gui`.

The port selects the target platform, prepares the output and opens Code. The `PlatformSpec` catalog belongs to the plugin; the selected target is saved with the project.

Access: `host.service('project.target') -> ProjectTargetPort`

Contract: `location(); project_identity(); current(); describe(); select(selection); prepare(); open_code(); open_package(path)`.

Effects: `read_target_metadata`, `change_project_target`, `prepare_derived_output`, `open_code_workspace`.

- `select(selection)` accepts a dict with the required `platform_id` and the optional strings `custom_name` (up to 120 characters) and `custom_instructions` (up to 8000). The platform ID `custom` requires a non-empty `custom_name`. The call records the target, marks the project as modified, requests an autosave and returns the target description.
- `current()` returns the saved selection, or the default platform of the active mode if nothing has been selected. If the saved platform is no longer available, `current()` still returns it, and `describe()`, `prepare()`, `open_code()` and `open_package()` raise an error. No default is substituted.
- `prepare()` saves the project and builds its output files. `open_code()` does the same and hands the project to the configured code tool without starting the agent automatically.
- Both calls return a boolean. `False` can also mean that the canonical project was saved and a later step failed. `True` from `open_code()` does not confirm that the code tool accepted the project.
- `open_package(path)` requires an absolute path to an existing folder that is not a symlink. It returns `None`, so it does not confirm that the folder was opened.
- `project_identity()` raises an error if the project has no identity. The port does not mark earlier results as stale: after a change of project, target or source, discard them and prepare again.
- None of these calls sends input or starts an SDK, hardware or the application program.
- A file export receipt does not prove runtime execution; a plugin's own sidecar does not become the canonical writer.

### project.artifact_paths_and_hashes

Status: `public_python`. Scope: `library_artifact_documents`. Thread/lifecycle: `caller`.

A Qt-free toolkit for bounded canonical JSON, safe artifact refs, case-insensitive uniqueness of refs and SHA-256.

Access: `from project_core import ArtifactRef, ProjectPathService, validate_artifact_ref, resolve_artifact_ref, canonical_json_bytes, canonical_json_digest`

Contract: `validate_artifact_ref(value); resolve_artifact_ref(root, ref, ...); canonical_json_bytes(value); canonical_json_digest(value)`.

Effects: `validate_refs`, `read_files`, `calculate_digests`.

- Artifact refs are relative to the artifact root. The root must be an absolute path to an existing directory that is not a link. The checks for leaving the root, links and names that differ only in case cannot be turned off.
- The encoded hash, decoded pixels and SourcePublication identity are different checks.
- The library API gives no permission to change the currently open project.

### project.artifact_storage_and_locks

Status: `public_python`. Scope: `library_owned_storage_root`. Thread/lifecycle: `owner_thread_with_explicit_locks`.

Library consumers can use the shared interfaces for bounded storage, atomic publication, locking and frozen snapshots.

Access: `from project_core import ArtifactStore, AtomicFileStore, ProjectWriterLock, export_frozen_project_snapshot`

Contract: `ArtifactStore(root); AtomicFileStore(root); ProjectWriterLock(...); export_frozen_project_snapshot(destination_directory, *, project_id, module_freezers, ...)`.

Effects: `write_owned_files`, `acquire_locks`, `atomic_publish_and_verify`.

- The project/module writer remains the sole owner of its artifacts; do not overwrite the canonical Selector project from an external plugin.
- Publication writes a staged file, reads it back, checks the hash and holds a lock. A conflict, a failed rollback, a changed root and a changed source are separate errors.
- For `export_frozen_project_snapshot`, `destination_directory` must not exist yet, and its parent folder must exist.
- Each callback in `module_freezers` returns a `ProjectModuleSnapshotContribution` with the owner, module, version and artifact hash. The callback is not registered as a runtime module of the current Selector.
- Destination and resource ownership are explicit; cleanup and error handling do not hide partial effects.

### project.foundation_v1_envelope

Status: `public_python`. Scope: `foundation_contract_and_frozen_snapshot`. Thread/lifecycle: `caller`.

The foundation root envelope with schema 1.0.0 contains the project ID, revision, previous project digest, artifact root and exact module registrations.

Access: `from project_core import ProjectEnvelope, ProjectModuleRegistration`; `schemas.contract_validation`

Contract: `ProjectEnvelope.from_mapping(payload, *, supported_material_modules, required_module_ids=()); ProjectModuleRegistration; contract_schema_errors(resource_name, payload)`.

Effects: `validate_foundation_artifacts`.

- This is an accepted contract for the foundation and frozen snapshots. The production reader of the canonical Selector 0.3.0 does not accept it.
- The consumer passes the supported material modules and their exact contract versions in `supported_material_modules`. An unknown material module or version is rejected.
- Project, module and actor identities, revisions, hashes and the material/derived attribute are distinguished explicitly.

### project.canonical_save_and_tree_modules

Status: `owner_spi`. Scope: `open_selector_canonical_project`. Thread/lifecycle: `gui_owner_with_save_workers`.

Selector persistence owns canonical serialization, source publication, history, output adapters and the export of a compact subtree to a tree module. The export already works in the application: it prepares a derived document of the selected branch and does not register an application plugin.

Access: The current public plugin API has no shared Save/Load/CRUD module registration port.

Contract: internal SPI; no external callable contract is published.

Effects: `save_canonical_project`, `write_derived_modules`, `publish_source_history`, `prepare_code_handoff`.

- `tree_module_registry` must not be treated as an extension registry of arbitrary runtime modules.
- After the canonical commit, derived export/Handoff may complete separately; the receipt must preserve partial success.
- A change of source/pixels/revision revokes prepared bindings. An identical image identity (SHA-256 of the normalized RGBA8888 pixels and the image size) does not by itself transfer authority.

`TreeModuleBuilder` takes a root element and its hierarchy descendants. The slice keeps the features owned by these elements, the relations inside the subtree and those feature matches all of whose features are in the subtree. Relations that cross the boundary are stored separately in `boundary_relations` with a reference to the outside object. The document also records the coordinate contract, the source images, and the file name and SHA-256 of the source project. The builder can accept CV context, but the application export does not pass it, so the exported document has no top-level `cv` section.

The writer creates `module.json`, `<ClassName>.py` and `README.md` in `<artifact_root>/modules/<slug>/`. The document has `json_role=tree_module` and schema **0.1.0**. This is a separate format of a derived slice; it is not a canonical Selector project, an installed plugin or a foundation `ProjectModuleRegistration`.

The generated helper class reads the adjacent `module.json` and provides `load()`, `elements()`, `relations()` and `boundary_relations()`. It does not install an extension, run CV, send input or synchronize the open project. It also does not check the schema or freshness of the file. The generator owns the helper and overwrites it on every export.

By default `asset_mode=refs_only` keeps references to project assets. The `self_contained` mode copies the asset files to `assets/` inside the module folder and records `module_asset_ref` and `module_asset_sha256` for each copy. A missing asset or one outside the project folder stops the export with an error. The original references and the link to the source project remain in the document. Copying assets creates no plugin manifest or runtime registration.

The module registry is stored in the canonical project. An entry contains `root_element_id`, the module and class file references, `source_project_sha256` and `source_tree_hash`. Do not judge freshness by `source_project_sha256`: the project is saved again right after the export.

An export sets the status `fresh`. When the project is opened, the application rebuilds the hash of the current subtree and compares it with the saved one: a match gives `fresh`, a difference gives `stale`. Later edits do not change the status until the project is opened again or the module is exported again. The other statuses are:

- `orphaned`: the root element is no longer in the project;
- `missing_file`: `module.json` does not exist;
- `invalid_json`: `module.json` cannot be decoded as UTF-8 JSON;
- `schema_invalid`: the document fails validation or the hash cannot be calculated. Duplicate module or root IDs and a module path outside the project folder also get this status, each with its own diagnostic.

These diagnostics are warnings and do not prevent the project from opening. `fresh` does not mean live readiness. The validator does not restore a missing module and does not import its contents back as canonical annotation.

## External contracts not yet delivered

### project.public_project_session_commands

Required: A scoped project session port: open/save/reload/close, revision preconditions, locks, async receipts and partial commit semantics.

Acceptance: An external consumer executes commands through the single canonical owner without a private DataManager and without dual readers; the result explicitly distinguishes commit/export/handoff.

### project.external_project_modules

Required: A versioned, owner-approved registration contract for an external durable module with readers/writers/migrations/unknown-module retention.

Acceptance: An external module is installed without editing the core; exact versions, materiality, artifact hashes and unavailable states are checked on Save/Load.

These items describe a missing contract. The CDK does not declare them implemented and does not recommend a workaround through internal objects of the application.
