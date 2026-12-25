# Saved project → application ROS package

In a Handoff first read START_HERE, the task, the transport and generation manifests and the
mandatory resources. The canonical project, the immutable delivery, the editable
workspace and execution results have different owners. Keep subject IDs, the
project ID and revision, hashes and the selected output key in the working configuration of
the package. The object name and the last picture in the editor do not define the algorithm.

## What the workspace contains

Screph can prepare ROS files in the workspace. Look for them before creating a package:

| File | Meaning | Action |
| --- | --- | --- |
| `ROS_PACKAGE.json` | A generated package exists in `src/`: a node, launch files and exact CV source. | Read `ROS_PACKAGE.md` and extend this package; do not create a second one. The subjects, ports and settings are in its `package_manifest.json` and `config/ros.yaml`. |
| `ROS_PROGRAM_INTENT.json` | Only a task with the input, topics, domain and QoS. The project has no saved executable CV, and the `node.py` named in the file does not exist yet. | Develop the program from the annotations and these settings. Do not present it as a transfer of saved processing. |
| `ros_target.json` | Materials for a new package: topics, domain and QoS. The ROS distribution, OS and Python are `null`. | Determine the `null` values from the task and create the package. `SCREPH_CV_EXPORT.json`, if present, lists the exact CV source in `cv_methods/`. Without it no CV source was supplied: do not invent the algorithm. |

A Handoff may also contain the resource `ros_program_contract`
(`ROS_PROGRAM_CONTRACT.json`) with the saved input, domain, output topics and QoS of the project.
Use these values unless the task changes them.

## Portable CV source export

If the delivery contains `cv_delivery.json` in `code` mode, `SCREPH_CV_EXPORT.json` or a generated
package, use the exact supplied source and the `manifest.json` of the selected subject. The
manifest lists the input, outputs, source map and dependencies.

Each subject has its own package with `pipeline.run(image)`. The registry
`cv_methods` maps subjects to these functions: `CV_METHODS[subject_id](image)`.
A generated `main.py` may also define `run_cv(subject_id, source_image)`.
Read the actual entrypoints and do not assume the same signature for all resources.
In `ros_target.json` the registry key is `cv_code_subject_id`; `subject_id` there is the
selected project object.

The export works on the CPU with one frame at a time and keeps no state. It supports only
image, mask and contour outputs. It checks the shape and dtype of the source, then performs
the saved presentation operations and the saved crop. Supply the full
uint8 BGR or GRAY source according to the manifest, without your own
ROI crop, resize or enhancement. The code cannot detect a wrong channel order: RGB pixels
passed as BGR give a wrong result without an error. If the input geometry differs, correct the
configuration or set up the project for the new geometry; do not stretch the frame silently.

In the returned bundle `source` and `ports` describe the result;
`ports[chosen_key]` contains `kind`, `state`, `coordinate_space`, `units`,
`roi_offset`, `value`. Read exactly the chosen port. Distinguish the states `absent`,
`empty` and `present`: a missing mask is not a correct empty mask.
Pixels and contours remain ROI-local; `roi_offset` gives the position of the ROI in the source.
If the bundle has another `schema_version`, read the contract supplied with it.

The ROS wrapper must not re-implement the supplied processing. If
only parameters are delivered, state explicitly that the implementation is new and verify it
separately. If the export does not support an operation, do not import all of Screph onto
the robot instead. Models, OCR, custom Python and temporal processing are not part of this export.

## Existing SDK runtime

When the task explicitly uses `automation_runtime.evaluate_project_cv`, read
the supplied `PROJECT_CV_RUNTIME.md` and the resources that name the host and CV interpreters.
This is a different contract. `ProjectCVObservation` is a dataclass; `.to_dict()` gives
a mapping. `source_regions` are in pixels of the supplied frame and already include the ROI offset:
do not add it again. Raw `detections` keep the coordinates of the CV output.
An SDK on the working computer does not confirm that it is available
in the ROS or Linux environment.

## Separate delivery of a trained model

The resource `ml_model_deployment_index` lists the models explicitly included in the program,
with the role of each model, the use of its output and the identifiers and hashes of its files.
The `deployment.json` of a model defines its classes, preprocessing, output contract,
checkpoint loading and runtime dependencies. This path is independent of the CPU
export: adding a model name to a ROS template does not make the model supported.

The original model files are read-only. A package that runs separately needs its own copy of
the selected weights. Record the copies in `screph-model-assets.json` according to the
`integration_ownership` rule of the index.
Keep the preprocessing (RGB, normalization, resize or letterbox and the inverse
transform of boxes), the threshold and the class meanings. Take the checkpoint loading parameters
from `runtime.checkpoint_loading` in `deployment.json`: `map_location`, `weights_only`,
`state_dict_key` and `strict`.
Do not call a state_dict file ONNX. If you convert it to ONNX, verify the conversion separately.

## One working configuration

In the final package keep the ROS mapping together with the task-specific code:
subject or model identity, input and output topics and types, expected size and encoding,
selected output key, ROI meaning, class map if present, QoS, target
distribution, OS, Python and dependencies. This configuration is part of the program.
It is neither Screph metadata nor a new ROS section of the canonical project.
After a change of the saved workflow or model, obtain a new delivery and repeat the comparison.
