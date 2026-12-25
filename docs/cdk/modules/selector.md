# Selector: canonical annotation through the owner port

Selector gives an external plugin two services:

- `host.service("selector.authoring")` reads the source image and creates annotation regions. It is available to mode plugins and in the Selector and CV workspaces.
- `host.service("selector.commands")` finds existing elements and changes them. It is available only in the Selector workspace.

Both services work only in the active GUI context and are bound to the current project. Only Selector writes the canonical annotation and keeps its Undo history.

## Finite annotation commands

`selector.commands.describe()` returns the JSON Schemas of `query` and `inspect_objects`,
the limits and the list of operations. `snapshot()` returns `{owner_id,project_id,
project_generation,revision,source_revision,coordinates:"source_image_px"}`.

A service instance is bound to the Canvas, DataManager, project ID and history generation
that were current when it was issued. If any of them changes, the instance rejects all
calls: request the service again. An external plugin gets the port only from the host;
`SelectorCommandsPort` created by hand does not find the running application.

`query(filters)` returns `{query_ref,total_count,displayed_count,truncated,
units,next_offset,elements,statistics}`. `query_ref` refers to all matches, while
`elements` contains only the first page of up to 50. More than 5000 matches is an error.
`read_query_page(query_ref, offset=0)` returns another page: pass `next_offset` as
`offset`. The page is available while the project revision is the same as in the query.
An instance keeps the last 32 queries.

An element must match all the given filters; `{}` matches every element. Filters:
`element_ids` (1..5000 distinct IDs), `element_type` from the schema,
`name_contains` (1..160 characters), `visible`, `locked`, `selected_only`; up to 16
`conditions:[{metric,operator,value}]`, where metric is width/height/diagonal/area/
x1/y1/x2/y2, operator is lt/lte/eq/gte/gt, value is a finite number.

`inspect_objects({"object_kind":"all","offset":0})` returns up to 50 structural records
without images or artifact paths. `object_kind` is `all`, `element`, `feature` or `edge`.
For the next pages pass `next_offset` as `offset` and the `revision` of the first result
as `expected_revision`. The plugin receives plain data, not domain objects.

All these calls except `describe()` reject a project with more than 20000 elements,
features and relations in total.

To change elements, call `prepare(query_ref, operation, arguments) -> {token,...preview}`
and show the preview to the user. The handler of an explicit Apply button then calls
`apply(token) -> receipt`. `discard(token)` cancels the preparation.

The plan covers the full query result, including elements that are not on the displayed
page. It is bound to the exact source, annotation and history revision and to the matched
objects themselves. The selection is read once, when `query` runs. Changing the returned
dict does not change the plan. An instance keeps the last 32 previews; a used token is
rejected. `prepare` and `apply` are rejected while a CV job is running.

| operation | arguments | Effect |
| --- | --- | --- |
| select | `{}` | Select the full query result; no Undo. |
| visibility | `{"visible":bool}` | Show or hide the elements; one Undo. |
| lock | `{"locked":bool}` | Lock or unlock the elements; one Undo. |
| rename | `{"mode":str,"text":str}` | `mode` is `replace`, `prefix` or `suffix`; `text` is 1..160 characters. Each resulting name must also be 1..160 characters and not blank. One Undo. |
| delete | `{}` | Delete exactly these elements with the resources they own and their relations. Remaining children are detached. One Undo. |
| area | `{"padding":int}` | Create a structural Selection Area around the elements; padding is 0..10000 source pixels. Selector validates the topology. One Undo. |
| grid | `{"rows":int,"columns":int}` | Split one element into child areas: 1..100 on each axis, at most 100 cells, each at least 1 source pixel wide and high. One Undo. |

Locked elements cannot be renamed, deleted or used for area and grid. Delete is also
rejected if an element belongs to an annotation group or if its parent, child, feature
or relation is locked. Area and grid accept only elements of the current source frame.
If the elements of an area command include a dataset area, Selector may open a dialog
about their relation; if the user cancels it, the command is rejected.

The receipt of `apply` is `{operation,element_ids,count,undo_available}`. Two operations
differ: area returns `{operation,created_ids,member_ids,undo_available}` and grid returns
`{operation,created_ids,parent_id,undo_available}`.

Apply does not call the project Save command and does not run CV or input. There are no
general setters for properties, relations or project JSON. If a call fails because the
data is stale, a job is running or the scope has changed, read the data again and prepare
a new preview. If Selector rejects a command, the port raises an error and does not report
partial success.

## Creating regions

1. Request `host.service("selector.authoring")` once and keep this instance: snapshots and tokens belong to it.
2. Call `capture()`. Specify coordinates in pixels of the original image (`source_image_px`) within its `width` and `height`.
3. Call `preview_regions(snapshot_id, regions)` and show the person the normalized preview.
4. Only the handler of an explicit Apply button calls `apply_regions(token)` on the same instance.
5. On cancel, call `discard(token)`. If the source, project or annotation changes, get a new snapshot. If the context changes, request the service again first.

An instance keeps the last eight snapshots and eight previews. `preview_regions` and
`apply_regions` are rejected while a CV job is running or while a mode plugin reports a
`transition_blocker`.

Example of preparing a preview:

```python
port = host.service("selector.authoring")
snapshot = port.capture()
preview = port.preview_regions(snapshot["snapshot_id"], [{
    "name": "Target",
    "purpose": "element",
    "shape": "rect",
    "markup_type": chosen_type_id,  # from snapshot["markup_catalog"]["types"]
    "box": [x_in_source, y_in_source, width, height],
}])
```

This code does not call Apply. For `markup_type` take a `type_id` from the catalog that `capture()` returned. Do not pass coordinates of a thumbnail, contact sheet or local panel preview as source pixels.

In a mode plugin, `host.image_snapshot()` returns an image for CV. It does not replace the snapshot from `capture()`. The [CV port](vision.md) changes the processing draft separately; the [project target](project.md) manages the preparation and delivery of the result.

## Statuses and access

`public_python` means an existing callable Python API. `host_port` means a scoped service of the active host. `owner_spi` denotes an internal integration seam: it has no promised external access or public stub in this module. `library_only` in the API inventory allows you to use a library instance and promises no connection to the owner of the current application.

## Operations and limitations

### selector.commands

Status: `host_port`. Scope: `active_plugin_owner`. Thread/lifecycle: `gui`.

Reads the annotation structure and applies the reviewed commands select/visibility/lock/rename/delete/area/grid. The forms, limits and argument table are in [Finite annotation commands](#finite-annotation-commands).

Access: host.service('selector.commands')

Contract: `describe(); snapshot(); query(filters); read_query_page(query_ref, offset=0); inspect_objects(arguments); prepare(query_ref, operation, arguments); apply(token); discard(token)`.

Effects: `read_structural_markup`, `issue_one_use_preview`, `explicit_canonical_command`, `owner_undo_except_selection`.

- The arguments are stored in the preview; the caller does not pass them again at Apply.
- The port has no arbitrary setters, raw project JSON, Save, export or run.

### selector.authoring_capture

Status: `host_port`. Scope: `active_plugin_and_project`. Thread/lifecycle: `gui`.

Returns snapshot_id/project_id, width/height, source/sha256, a detached read-only image, coordinates, the current markup_catalog and the allowed purposes/shapes/limit.

Access: host.service('selector.authoring') -> SelectorAuthoringPort

Contract: `capture() -> dict; is_current(snapshot_id: str) -> bool`.

Effects: `copy_canonical_source_pixels`, `issue_scoped_snapshot_token`.

- Keep the same service instance until apply/discard.
- image is the original source uint8 BGR array; the other fields are JSON metadata. sha256 is the digest of the source pixels in RGBA order, not of this array or an image file.
- A snapshot grants no authority to change annotation or to use an arbitrary preview as a canonical source.
- is_current returns False after a change of the source, project or revision and raises an error if the context is no longer active. It does not replace the owner check at Apply.

### selector.region_proposal

Status: `host_port`. Scope: `active_plugin_snapshot`. Thread/lifecycle: `gui`.

The owner checks geometry/purpose/markup_type and returns a preview token and normalized regions. The annotation is not changed before an explicit Apply.

Access: host.service('selector.authoring').preview_regions

Contract: `preview_regions(snapshot_id: str, regions: list[dict]) -> dict`.

Effects: `validate_region_draft`, `issue_one_use_preview_token`.

- 1..100 regions. name, purpose and shape are required; name up to 160, class_label up to 80, markup_type up to 80, description up to 4000 characters.
- purpose: element/selection_area/dataset_area; shape: rect/ellipse/polygon.
- markup_type defaults to REGION; if the catalog has no REGION, specify a type. For a selection_area omit the field: Selector sets the area type itself.
- Rect/ellipse use box=[x,y,width,height] in source_image_px; polygon uses points with 3..256 [x,y] pairs. A region must fit inside the source image and be at least 1 pixel wide and high.
- The plugin must show the preview to a person; the token scope is the same service instance and the original snapshot.

### selector.apply_regions

Status: `host_port`. Scope: `reviewed_preview_token`. Thread/lifecycle: `gui`.

An explicit Apply command accepts a one-use verified draft. The receipt reports created_ids/count/image_id/undo_available/dataset_imported.

Access: host.service('selector.authoring').apply_regions / discard

Contract: `apply_regions(token: str) -> dict; discard(token: str) -> None`.

Effects: `mutate_canonical_markup`, `create_single_undoable_owner_transaction`, `possible_dataset_import`.

- Source/project/markup/context revisions are checked again.
- A stale/used token is not re-executed; a context change does not carry authority over.
- The current implementation never performs `possible_dataset_import`: a dataset_area only marks the region for a later explicit import in Learning, and dataset_imported is False.
- Do not write Canvas objects directly or edit the canonical JSON next to an open project.

### selector.generic_image_snapshot

Status: `host_port`. Scope: `active_cv_material`. Thread/lifecycle: `gui`.

The extension port returns the detached selected ROI or full input with source_ref/source_revision/rect.

Access: ExtensionHost.image_snapshot()

Contract: `image_snapshot() -> ImageSnapshot`.

Effects: `copy_selected_cv_input_pixels`.

- Only the host of a mode plugin has this method; workspace hosts do not.
- The snapshot is input for CV and gives no permission to change the canonical annotation.
- ImageSnapshot.image is BGR/gray; rect and source lineage are preserved.
- To create canonical regions, use SelectorAuthoringPort.capture. ImageSnapshot has no snapshot_id that preview_regions would accept.

### selector.geometry_library

Status: `public_python`. Scope: `owner_neutral_geometry`. Thread/lifecycle: `caller`.

A neutral geometry value library; it does not manage the current project, UI or persistence.

Access: from visual_authoring import GeometryBounds

Contract: `GeometryBounds`.

Effects: `compute_geometry`.

- A Qt-free primitive is not a service for changing Selector state.

### selector.internal_selector_services

Status: `owner_spi`. Scope: `canonical_editor_state`. Thread/lifecycle: `gui_with_owned_workers`.

Detailed areas, relations, selection hierarchy, durable history and Save are performed by the current internal application/domain services.

Access: There is no shared external access to MainWindow/DataManager/canvas/controller/UndoService.

Effects: `mutate_markup`, `undo_redo`, `save_project`, `publish_source`.

- Do not treat the presence of a Python class as a supported external extension point.
- A digest of PNG bytes does not replace the separate Canonical Source/SourcePublication revisions or the source pixels.
- New annotation methods must get a narrow owner port with validation/review/Undo, not private editor access.

## External contracts not yet delivered

### selector.general_selector_commands

Required: Additional owner commands for arbitrary properties/relations/hierarchy and general history navigation. The finite select/visibility/lock/rename/delete/area/grid are already provided by selector.commands.

Acceptance: Every mutation has preview/validation where needed, one writer and an undoable transaction; the plugin does not import private editor services.

### selector.project_save_owner_port

Required: A separate public Save/output command contract with canonical_written, output/handoff receipts and an async lifecycle.

Acceptance: A source-free consumer distinguishes canonical commit, derived export and launch; partial success does not mask the saved canonical revision.

These items describe a missing contract. The CDK does not declare them implemented and does not recommend a workaround through internal objects of the application.
