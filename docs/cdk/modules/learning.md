# Datasets, training and models

Owners: `learning_data`, `learning_workspace`, `training_experiments`.
Contract: [learning.json](learning.json). The Python APIs work with data that the
caller passes explicitly. A plugin reaches the dataset open in the Learning
workspace only through `host.service("learning.workspace")`.

The workspace entry point adds its panel to the `workspace.panel` slot. The panel
opens on a separate tab inside Learning, takes the available height and scrolls.
The original dataset and training controls stay on their own tab. After the last
panel is removed, the original layout is restored.

`host.describe()` lists the slots, including `workspace.toolbar`, the services and
the surface IDs `learning.datasets` and `learning.training`.
`host.service("ui.workspace").catalog()` returns the state of these surfaces and of
the actions `learning.annotate` and `learning.generate`.

## Data of the open workspace

`learning_workspace.dataset_workflow.LearningDatasetWorkflow` implements the service.
The host creates it with a check that the plugin mount is still active. Importing the
class does not give access to the current workspace. Every method must be called in
the GUI thread and needs an open dataset.

The instance is bound to one open dataset. After another dataset is opened, its calls
fail with `learning_dataset_changed`; request the service again. Old tokens do not work
with the new instance. The service does not expose a database handle, source or media
paths, images, or control of training and models.

`describe()` returns the available operations and limits. `label` is available only for
classification; `excluded` and `review` are available for classification, detection and
segmentation.

`snapshot()` returns `{owner_id,draft_id,context_revision,revision,task_ref,name,editable}`
and the counts available for the task. `context_revision` changes with the dataset, its
revision or the program mode. `editable` is false while the training data lock or the
mode policy forbids changes.

`classes()` returns `{draft_id,revision,classes:[{class_id,name,color,ordinal}]}`.
More than 2000 classes is an error.

`samples(*,after_ordinal=-1,limit=50,expected_revision=None)` returns
`{draft_id,revision,samples,next_after_ordinal}`. `limit` is 1..200. To read the next
page, pass `next_after_ordinal` as `after_ordinal` and the revision of the previous page
as `expected_revision`; `next_after_ordinal` is null when there are no more pages.
A sample contains only `sample_id`, `ordinal`, `width`, `height` and `state`. The state
contains `excluded`, `review_state` and the fields of the task: `label_id` for
classification, `disposition` with `object_count` for detection, `disposition` with
`instance_count` for segmentation. The returned data is a copy.

### Preview and apply a change

`preview_change(operation, {"sample_ids":[...],"value":...}, *, expected_revision:int)`
accepts 1..200 distinct existing sample IDs. Extra payload fields are forbidden.

| Operation | Value | Effect on other fields |
| --- | --- | --- |
| `label` | class ID from `classes()` or null | The review state becomes `unreviewed`. A class ID also clears `excluded`. |
| `excluded` | bool | Classification: the review state becomes `unreviewed`. Detection and segmentation: the same, but only for `true`. |
| `review` | `unreviewed`, `needs_review` or `approved` | None. |

The preview is `{token,draft_id,revision,operation,sample_ids,value,before,undo_available,
atomic:true}`. It shows the current state and the requested value, not the side effects
from the table. The owner may still reject Apply, for example `approved` for a sample
with unfinished annotation. The service keeps at most 32 previews and drops the oldest.

`apply_change(token)` must be called on the same instance. It checks the exact dataset
revision, the program mode and the owner's current permission to change the dataset,
including the training data lock, and then runs the existing SQLite commands. A token
works once; if Apply fails, create a new preview. `discard(token)` drops a preview.

The receipt is `{draft_id,revision_before,revision,changed_count,undo_available,
atomic:true,samples}`. The whole batch is atomic: an error on a late sample leaves all
samples and the revision unchanged. A classification change enters the same Undo history
as a change made in the UI. Detection and segmentation changes have no Undo. The open
panels show the new sample states.

The port does not import samples, change geometry or the class list, start training,
download or promote models, or stop someone else's task.

## Stages of data and model

`draft → frozen DatasetVersion → experiment/run → candidate → promoted →
active → explicit final-program opt-in` are different states. Check each state
separately: an earlier one does not prove a later one. Accepting a proposal also does
not complete the QA of a sample.

`learning_data` exports three task-specific stores:
`ClassificationDraftStore`, `DetectionDraftStore`, `SegmentationDraftStore`.
Classification stores the class assignment; detection stores boxes and the explicit state
of an empty scene; segmentation stores exact binary masks and instance identity.
Mutation uses `expected_revision`. The mutable SQLite stays with the owner
and is not passed to a training worker for editing.

`freeze_classification_version`, `freeze_detection_version`,
`freeze_segmentation_version` and `freeze_dataset_catalog` publish immutable
contracts. They preserve source evidence, media hashes, classes, sizes and split groups.
Samples whose source evidence names the same split group always get the same split role,
so neighboring frames of one source do not become independent train/validation data.
An image without source evidence forms its own group.

Detection drafts support COCO and YOLO; segmentation drafts support COCO. Import adds
annotations to samples that are already in the draft. YOLO import reads only a Screph
export with `screph-yolo-manifest.json`. Segmentation import keeps RLE masks exactly and
rejects polygons unless the caller passes `polygon_policy="rasterize"`. COCO crowd
regions are rejected.

## Training and recovery

`publish_vision_experiment(VisionExperimentRequest)` prepares an experiment for the
existing owner; publishing the spec does not mean that training has started. The immutable
spec fixes the exact DatasetVersion, recipe, task, model, backend and device. It does not
store the mode policy: the owner checks the current program mode when training starts.
A readiness check or a recipe preview does not replace the owner's checks at start.

`training_experiments.run_control` exports `RunControlStore`,
`RunControlSnapshot`, states/transitions and the DTOs for execution ownership, recovery
and cleanup. The existing supervisor owns the lease, process identity and terminal
publication. The managed `ml.runtime` is selected explicitly; an unavailable environment is not
replaced by a global Python, another device or model.

Cancel publishes a request. The run is cancelled only after its processes have actually
stopped and cleanup is confirmed. Closing a panel does not mean that the process has
finished. Recovery checks the process birth and the exact attempt identity; a PID without
this data is not proof of ownership. Reading or refreshing the catalog does not start
a supervisor, training or model downloads.

## Promotion and delivery

| Function | Result |
| --- | --- |
| `promote_candidate` | Publishes the model, creates its application profile with `include_in_final_program=False` and makes the model active for its task. If only activation fails, the model stays published and the result has `is_active=False` and `activation_error`. |
| `set_active_promoted_model` | Makes another published model active. |
| `create_model_application_profile` | Creates the first profile. It fails for a model published by `promote_candidate`, which already has one. |
| `update_model_application_profile` | Changes an existing profile. To include the model in the application program, set `include_in_final_program=True` and fill in `input_source` and `output_usage`. |
| `export_promoted_model` | Exports one published model to a separate folder. The model does not have to be active or included in the program. |
| `materialize_active_model_deployments` | Prepares the active models whose profile includes them in the program. Returns `None` if there are none. |

One artifact root has at most one active model per task. The owner checks the
compatibility of the application profile and the runtime. Promotion does not include
a model into the application program automatically.

The CDK `schemas/` folder contains the JSON schemas of the dataset annotation/head,
catalog/version, experiment spec/catalog, run command/event, promoted model
registration/export, application profile and model deployment/index. The current
run-event is **2.0.0**, run-command is **1.0.0**. Schema validity does not prove the
quality of a trained model.

The recipe advice functions are in `training_experiments.autotuning`.
`advise_training_recipe` returns a deterministic recipe patch bound to the digests of its
inputs; it does not apply the patch. `require_training_recipe_advice_applicable`
checks again that these inputs have not changed.
`build_training_agent_context` builds the sanitized context for the training assistant,
called AC-1 in the contract. It is textual and read-only, contains no media or artifacts
and has an empty action allowlist. The closed test split is not used automatically for
advice or a simple promotion.

## Gaps

There is no external registration of a task, model, backend or executor. The catalogs are
finite. Each entry is qualified as a whole: runtime probe, worker validation, metrics,
checkpoint, output/deployment schemas, compatibility and evidence. A raw model
remains a preview until this qualification is done.

There is no training/run port for plugins. It needs separate contracts for the run
lifecycle and policy; `learning.workspace` does not give such access. Importing
a library or a dataset file also does not permit hidden training or Stop.
