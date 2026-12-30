# Typed CV publication and independent evaluation

## Design contract

Declare the input dtype/channels/ROI, the output kind/units/coordinates, success,
absence, ambiguity and runtime failure. A linear workflow is a sequence of steps;
a graph has typed branches. Take the kind of a value from its declared port; an
array shape does not define it. A method in the catalog does not prove that its
model or runtime is present: an `unknown` dependency in `cv.describe_operation`
is not ready.

Read `cv.list_available_methods` for `graph_node_types` (frame) and
`temporal_node_types` (sequence). Use exact keys with
`cv.describe_operation(category="node", key=...)`. Check actual node ports and
`validation.input_ports_by_node` in `cv.inspect_graph`. Fan out any output.
For a `multi_input` port, repeat `connect` with different source outputs.
`merge_image.images` averages all connected images with equal weights.
`merge_mask.masks` takes the pixelwise maximum. Use `image_blend` for weights
or `mask_combine` for binary operations on A and B.

The order at each input comes from zero-based `input_order`, including
disabled wires. To change it use `move_edge` with `edge_id` and `input_order`
in `cv.patch_graph_spec`. Inspect both endpoint keys and order after copying.
On insertion use `input_port_key` and `output_port_key` to distinguish equal kinds.

Use `collect_detections` to retain every finding from aligned detectors,
including overlapping boxes. Inspect `origin` for the node, port and local ID.
Feed the findings and parent image into `roi_map`. Use `place_roi_masks` with
that same image, the batch on `values` and the desired `mask_key`. Check
processed, skipped and error counts. Test a shifted crop and an absent target.

For a nested edit, read the current definition, then use `patch_definition`
with `node_id`, `expected_revision` and body `operations`. Each declared output
has its own `key`, `kind`, `label`, producer `node_id` and `port`. Two masks
can have different coordinates. Check `output_spatial[key]` per ROI.
Compare `cv.summarize_runtime_trace` with the selected trial or variant
using its publication and frame index. Matching descriptions alone cannot
establish pixel equality.

For a VLM request (`ai_request`), set `params.instruction` and
`params.contract` in `add_node` or `update_node`. Give each branch its own
input and connect each key explicitly in the same patch. The graph
can send several images and receive several named text or geometry outputs
in one request. Use the actual keys from the instance contract. Repeated
geometry kinds use port-qualified selection IDs in the request so two
detectors can both supply an object with the same ID. The operation returns
the original records. Image upload still requires explicit permission.

## Choosing operations

First read the catalog and the contracts of suitable CV/ML operations. Implement
color extraction, morphology, components, contours, OCR, detection and segmentation
as standard steps if they are available and suit the task. Keep parameters,
connections and intermediate results editable in the CV panel. For example, to
select parts by color and shape, use the linear chain Color (HSV) → Connected
Components → Shape Analyze (`hsv_mask`, `connected_components`, `shape_analyze`)
and do not move it into Python. Check its applicability and quality on new inputs
separately.

Code is needed for a specific gap that cannot be expressed with the existing
operations. Explain this gap and isolate it in a separate step.
Composite code with several CV/ML stages or calls to existing methods
may be created or added only on the user's direct instruction for
such a solution. Without it keep a visible workflow; if composite code is needed,
explain the limitation and request a decision before adding it. A saved
code variant or several Python blocks do not get around the rule.
A general automation task, full_access, delegated mode and permission to execute
do not mean consent to hide the processing in code. A strict ban on Python in the
task also holds for small steps.

## Python owner contract

After choosing an allowed code solution read
`cv.describe_operation(category='step', key='python_code')`.
The entry point is exactly one synchronous `process(inputs)` without decorators or
other parameters. The worker supplies no context or helpers and adds no imports:
import every module explicitly. `inputs` contains only the connected declared
ports; the returned dict contains exactly all declared output keys. The keys are
defined by the contract of this step, not by an example.

- `image`: uint8, H×W or H×W×(1, 3, 4); color channels are in BGR order.
- `mask`: uint8, H×W.
- Raster outputs keep the dimensions of the first connected raster in declaration
  order, or the working frame if none is connected.
- Coordinates are in the working pixel space of the connected input. After an
  internal upscale or warp, map the geometry back to that space.
- `values` preserves 0/False/None. Empty geometry is `[]`, empty text is `''`.
- `elements`: a record with OpenCV data has `geometry_format`, `data` and an
  optional `label`. The formats are `rect_xywh`, `rotated_rect`, `polygon`,
  `points`, `line_segments`, `hough_lines`, `circles`, `ellipses` and `keypoints`.
  The format is not inferred from the ndarray shape.

A graph Python node may declare its own ports at module scope using literal
dictionaries such as `INPUTS = {"left": "image", "right": "image", "roi": "mask?"}`
and `OUTPUTS = {"light": "mask", "dark": "mask"}`. Use a unique key per port
in each direction. Omit a dictionary to keep that side of the current
contract. An optional unconnected input is absent. Use `INPUTS = {}` for a
generator. Use `"image+"` to collect one or more images as a list on one
input. For an optional list use `"image*"` and `inputs.get(key, [])`. These
suffixes apply to all Python input kinds. List order follows source node ID
and output key. Name the ports separately when order matters. Repeated kinds,
list inputs and generators need a graph.

Publish via `publish_code` with `source` and the current `expected_source_revision`
(0 for a new node). Use `cv.patch_pipeline_spec` with `step_id` for a linear step
or `cv.patch_graph_spec` with `node_id` for a graph. A graph batch may add the
node with `as`, publish via `$alias`, then connect the declared ports by key.
Read the actual node ID and both digests from `code_publications`.
Use `cv.review_pipeline_code` with exactly one of `node_id` and `step_id`,
plus `source_digest` and `source_contract_digest` to authorize that version
under the current policy. Publishing resets trust. The model cannot set
`trusted_code`.

An unsupported runtime is an explicit blocker, not permission to install a backend
or choose the global Python.

## Algorithm evaluation

1. Separate the development set from the independent holdout, including empty cases
   and hard negatives. Declare the range of conditions, subject identity
   and task output before measuring.
2. Ground truth (GT) is source boxes, an exact key, a class, a scalar with its unit
   or an expected transition. Do not draw the evaluator's annotation on top of the
   algorithm input.
3. Freeze the recipe, parameters, assets and runtime. For each case keep the status,
   typed output, provenance and failed gate. Count a runtime error separately from
   a CV miss.
4. `cv.read_run_result` lists at most 16 detections and 16 elements and does not
   mark a shortened list. Compare it with `detections_count` and `elements_count`
   from `cv.explain_result_artifacts` before counting matches.
5. Match predicted and GT boxes one-to-one by a predefined IoU.
   One GT does not count several predictions as TP. Precision=TP/(TP+FP),
   recall=TP/(TP+FN); with a zero denominator the metric is undefined, not 100%.
   For a scalar report MAE, the worst error and the coverage of measurable cases.
   Keep unknown results in the denominator.
6. Analyze FP, FN and ambiguity. An ablation without the mask, the geometric
   filter or the OCR key shows what each of them contributes. A change after viewing
   the holdout makes these frames development; a new independent set is needed.

Pseudocode, not an API:

```text
freeze(recipe, runtime, assets)
for case in independent_cases:
    prediction = execute_owner_recipe(case.input)
    record status, typed_payload, provenance, comparison_to_hidden_truth
aggregate task_metrics and failure_groups without dropping_hard_cases
```

## Owner evidence

Use `cv.run_status`, `cv.read_run_result` and `cv.summarize_runtime_trace` to
check the terminal status, issues, input and recipe identity and the presence of
output. `code_failures` holds up to 16 records with `scope`, `step_id` and
`diagnostics`: fix the exact step, publish a new revision and verify it. An empty
`code_failures` list does not prove success. When a run failed, was replaced or came
out empty, read it with `cv.inspect_runs` (`run_id` is the `job_id`, for an adopted
publication its `runtime_job_id`): `problem_step` names the step that failed or lost the data.
Preview, saved result, attached evidence and canonical markup are different states.
To add found boxes to the markup, use `cv.apply_result_regions`; it checks the
Canvas revision. A method or a runner does not edit the markup.

Positive cases: typed 0/False/None, empty geometry, correct coordinates, unique
target. Negative cases: stale source or recipe, wrong channels or port, NaN,
ambiguity from duplicates, unavailable runtime and cancellation. Tests of the source
code do not qualify a model backend or physical input. This evaluation procedure
uses Screph tools; the external sources below do not add a runtime API.

## Reference for observable output

[MTM presence/NMS implementation](https://github.com/multi-template-matching/MultiTemplateMatching-Python/blob/4f6f9723b7296d70a415dfaf9db5a4de85257cc6/MTM/NMS.py)
shows why a single survivor is not proof of presence:
the branches for a small number of hits can bypass the threshold. Such a hard
negative checks the final decision, not merely the existence of a bbox.
[stb-tester stable transition](https://github.com/stb-tester/stb-tester/blob/e0ddb71bab2371e5e64ee9e74e0add2a3e42d9ab/_stbt/transition.py)
separates the start and stability timeouts. This is an indirect observation: it
measures neither CV accuracy nor business success. The code of these sources is not
included in the package.
