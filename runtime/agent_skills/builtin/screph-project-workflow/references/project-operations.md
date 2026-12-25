# Canvas structure and project publication

Read the current arguments through `screph_catalog`. The table only names the
operations; it does not replace their schemas. After `agent.use_competence` the
catalog changes.

| Intent | Tools and order |
| --- | --- |
| Read the structure | `canvas.inspect_objects` for elements, features, relations and the revision; `canvas.inspect_features` for feature details. Keep the object IDs, relation IDs and the revision |
| Find elements | `canvas.query_elements`; `query_ref` refers to all matches, even if the displayed list is truncated. Read the rest through `canvas.read_query_page` |
| Create regions | `canvas.describe_region_tools`, then `canvas.create_regions` with the `image_id` of an image attached to the task and source image coordinates |
| Rename, delete, change visibility/lock | `canvas.rename_elements`, `canvas.delete_elements`, `canvas.set_elements_visibility`, `canvas.set_elements_locked`; use the `query_ref` of a fresh query and check the preview |
| Change geometry | `canvas.set_object_bbox`, `canvas.move_objects`, `canvas.align_objects`, `canvas.distribute_objects`; pass source image pixels, not window or scaled-preview coordinates |
| Create/change a feature | `canvas.describe_feature_tools`, `canvas.create_feature`, `canvas.update_feature`; a `pattern` feature requires a saved project and an image attached to the task |
| Change the hierarchy | `canvas.describe_relations` lists the permitted relation types and endpoints. `canvas.create_relation` with `relation_type=hierarchy` reparents the child; `canvas.remove_relation` with the relation ID from `canvas.inspect_objects` detaches it |
| Assign a feature owner | `canvas.assign_feature_owner` links an existing feature to a structural Selection Area. This is ownership, separate from an `association` relation |
| Work with tree modules | Read `tree_module.explain_freshness` and `tree_module.summarize_context`, then use `tree_module.create`, `tree_module.refresh` or `tree_module.remove_registry_binding` with owner review. A tree module does not replace the canonical JSON of the whole project |
| Save | `project.save_current(name, expected_revision)`; the application host chooses the output root when the task is opened. The saved receipt contains a verified publication identity |
| Verify | `project.explain_schema_status`, `project.explain_artifact_validation`, `project.validate_artifacts`; then read the current document or the saved project again |
| Prepare a view/handoff | `project.export_for_ai_agent`, `project.export_for_automation`, `project.handoff_to_code`; pass the issued saved receipt to Code unchanged, then read `project.handoff_status` |

Do not edit the saved JSON behind the back of an open Canvas: the next Save may
overwrite the changes, and references and Undo will describe another document.
Artifacts, the root UUID, feature ownership, the hierarchy, CV bindings and
source provenance are changed through their owners. A successful tool response
does not prove that Code has finished generation or run the program.

If a needed operation is missing, first check the competence and the current
catalog version. Name the missing operation explicitly; the skill creates no API
and does not permit running arbitrary code inside Screph. A contextual UI action
is allowed only through a published owner/dialog port with its revision.
