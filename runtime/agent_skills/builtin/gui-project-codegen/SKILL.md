---
name: gui-project-codegen
description: Build a GUI program from the saved Canvas annotation and the selected Handoff files; implement dependent areas, a verifiable geometry cache and fresh values through typed automation_runtime.
---

# Code from a saved GUI project

Take into account what is already implemented in the required window or module. If this
is unclear from the context, check the most likely place: the script, its handler or the
family of annotation elements. Choose the search depth to suit the task. Use the solution
you find or extend it. When the context makes it clear that the task is new, start the
work.

For the shared annotation base, use the existing chat of the annotation agent. If there is
no such chat yet, create one for the project. In the request, describe the goal, the
context and what is already known about the module. The annotation agent explains how to
call an existing anchor or why a separate variant is needed.

If the task is to act in the interface yourself and to build the script from these actions,
start with the fast direct walk: `references/direct-action-exploration.md` of the
`screph.project-workflow` skill. It takes priority over annotating each screen before
the first action. The saved frames and positions then go through the steps below.

1. Read `START_HERE` (`semantic_role=project_navigation`), `generation_manifest.json`, the startup resources and the API documents of the current Handoff. If the project has CV bindings, also read `PROJECT_CV_RUNTIME.md` (`semantic_role=project_cv_runtime_contract`). Delivered resource files are named by `resource_id`: find them by role in `transport.json`.
2. Read [program composition](references/runtime-contracts.md). Separate validation/loading, perception, decision, mapping and execution.
   For dependent areas read [geometry computation and cache](references/dynamic-region-runtime.md). The annotation defines IDs and relations. The program defines the order of actions and the success criteria.
3. When porting a finished program, keep its entry point, algorithm and progress log. Change the [library connections](references/runtime-contracts.md#resource) in the adapters of the program itself. Do not create a second script in Screph. The device, input mode and layout are determined by the user's assignment.
4. For repeated actions use [prepared models and in-memory data](references/runtime-contracts.md#preparation-and-the-repeating-loop). A group of observations belongs to one fresh frame. The cache is bounded and tied to a revision.
5. First verify the solution on recordings. The device owner is responsible for delivery and release. The program verifies the success of the application action.

## Sources and partial copy

Check `project_file_policy.copy_categories` in `transport.json`: by default the source
files are passed, and the selected categories receive separate working copies. The created
program opens the current files through
`ProjectFileView.open_current(Path(transport_path), Path(workspace))` from
`ide_interaction.agent_handoff_v2.project_files`. Use `view.canonical_path` and
`view.resolve_project_ref(ref)`; pass `project_files=view` to `prepare_project_cv`,
`evaluate_project_cv`, `load_project` and `load_project_elements`. `validate_project` and
`open_project_window_binding` do not accept it; see
[program composition](references/runtime-contracts.md#inputs-and-composition). Do not
assemble a resource path from the folder of the project document: the document and the
images may use different copy variants. A file reference added to the project after the
Handoff was prepared requires a new Handoff.

`task.write_policy.project_files` lists the exact files that may be changed,
`read_files` the read-only inputs. Writing to the original changes the project on disk;
an open Canvas must be reconciled or reread before its next save. Changes to a working
copy are not returned to the original automatically. Do not change the content-addressed
store (CAS) or the service documents of the Handoff. For model files, resolve `resource_id` through `transport.json` and
`project_files`; additional copying of weights is needed only for a separately ordered
standalone delivery.

Use the resources of the current Code scope and the selected owner environment; preparing
code does not grant new permission to launch or to send input. External algorithm sources
do not replace the supplied API contract.
