# Template search: scale, presence and ambiguity

## Contract

Input: a BGR/gray frame, a stable template, a permitted ROI, a finite set of scales and
a mask that excludes changeable pixels. Output of the algorithm: candidates with bbox,
score, scale, container and the outcome unique/absent/ambiguous/unusable. `unusable` means
that the search could not be evaluated: for example, the template is constant and the
metric is normalized correlation, or the template is larger than the ROI at every scale.
It does not mean `absent`. This data scheme and the pseudocode below do not introduce a
new Screph API.

## Algorithm

1. Separate the icon from the counter, hover and dynamic background. Check the template
   variance: almost constant data is poorly conditioned for normalized correlation. Do
   not add artificial contrast pixels to get around this limitation; choose another
   feature/metric and a separate presence rule.
2. For each permissible scale, skip a template larger than the ROI. Set compatible
   dtype/channels and method. Check mask support for the real method in the selected
   environment. The mask has the size of the template.
3. OpenCV `matchTemplate` returns a score map. A position in the map is the top-left corner
   of the template window. For TM_SQDIFF lower is better; for correlation higher is better.
   Discard NaN/Inf, then extract local extrema, including the runner-up.
4. **Before NMS**, apply the presence threshold to all candidates, including a single
   one. A score is not a probability. NMS does not establish presence: some
   implementations bypass confidence filtering with a single candidate/requested object.
5. Build `[x,y,x+w,y+h)` and suppress responses of the same object at close scales
   through IoU NMS. Do not merge two neighboring objects on proximity alone.
6. Check the container, size, aspect ratio and semantic key. Two identical icons are
   distinguished by the panel/row they belong to and by the OCR key. After geometric
   filtering, require separability of the best and the second independent object; equal
   matches give ambiguous, not the first one in the sort order.

Pseudocode, not executable API:

```text
if not metric_supports(template) or no_scale_fits(roi): return unusable
for scale in scales_that_fit(roi, allowed_scales):
    candidates += finite_local_peaks(template_response(roi, template, scale))
candidates = presence_filter(candidates, metric_direction, frozen_threshold)
candidates = iou_nms(backproject_boxes(candidates), overlap_limit)
eligible = enforce_container_and_semantic_key(candidates)
return absent / ambiguous / unique using frozen runner_up_rule
```

## Parameters and rejection

Choose a finite scale range by the permissible zoom, the threshold by positive/hard
negative response maps, overlap_limit by object sizes, the runner-up margin by
distractors. A universal threshold such as 0.8 is not an acceptance criterion. Store the
template size, ROI origin, scale, rejection scores and mask identity. Theme, antialiasing,
compression and clipping require separate examples. A mask does not fix the absence of
stable geometry; too broad a search raises the number of false maxima.

## Verification

For model proposals, keep the original geometry/text separately from the generated
caption. A caption does not confirm an enabled/clickable state. In
[OmniParser utils](https://github.com/microsoft/OmniParser/blob/master/util/utils.py)
the function named IoU also uses the intersection/area of each box. Therefore its
threshold is not equal to an ordinary IoU NMS threshold, especially for a label nested in a
button. The model and its weights have not been evaluated here; do not copy its suppression
rule without your own check.

[Robocorp finder 634fbbf](https://github.com/robocorp/rpaframework/blob/634fbbfeab8f33175b435cba20db5dafce469e19/packages/main/src/RPA/Desktop/keywords/finder.py)
explicitly rejects multiple matches when searching for a single element. Our recipe
likewise does not make the first bbox the target.
[UIED v3.3 proposals](https://github.com/MulongXie/UIED/blob/v3.3/detect_compo/ip_region_proposal.py)
are component proposals; role and current state require separate evidence.
A list of boxes may be unordered: this is also explicitly noted in
[RICO Semantics 6e1a71f](https://github.com/google-research-datasets/rico_semantics/blob/6e1a71f1490a68cc1f4f3109397adeca7c6b58df/README.md).
Neither array order nor annotation class is permission for an action.

Positive: new position, permissible scale, different counter and background. Negative:
the same icon in another panel, disabled, absent, duplicate key, clipped and flat
template/ROI. Evaluate bbox IoU/center error, precision/recall and correct rejection of
ambiguous separately. The template and thresholds are frozen before holdout.

## Screph and sources

Read `canvas.describe_feature_tools` and `cv.describe_operation` of the current catalog.
The external sources below explain the algorithm; they are not available operations.
Add the origin of `source_box` to crop-local coordinates and use the result with
`parent_image_id`. A pattern feature requires a saved project. An authored frame does not
prove fresh localization.

The `template_match` operation covers steps 2–5 only in part:

- **Template.** In single-method mode, `cv.set_reference_image` assigns a crop of the
  attached frame; save the project first. In a graph, connect an image to the `template`
  input.
- **ROI.** `cv.set_input_scope` limits the input to the selection.
- **Scale.** The default is one scale, 1.0. Set `scale_min`, `scale_max` and `scale_steps`.
  A scale at which the template is larger than the input is skipped. Angles are not searched.
- **Score.** Higher is better for every method: for `sqdiff_normed` the operation returns 1
  minus the OpenCV value. The default `threshold` of 0.85 is not calibrated for your target.
- **Mask.** The mask is the alpha channel of the template; fully transparent pixels are
  excluded. Only `ccorr_normed` and `sqdiff_normed` with `use_edges` off apply it. The
  default `ccoeff_normed` ignores alpha.
- **Constant template.** `ccoeff_normed` returns no matches for it. Treat this result as
  `unusable`, not `absent`.
- **Result.** Positions at or above the threshold pass through IoU NMS (`nms_iou`, 0.25 by
  default); at most `top_k` boxes remain (20 by default). The operation does not decide
  uniqueness. Keep `top_k` at 2 or more and apply step 6 to the returned boxes.

`feature_match` tolerates rotation because it matches local features, but it returns at most
one box and therefore cannot reveal a duplicate. An angle search around a found place needs
an allowed Python step.

Reference: [Airtest multiscale implementation, pinned commit](https://github.com/AirtestProject/Airtest/blob/d729c631d2032521be1e2168a249a2a89d79af2a/airtest/aircv/multiscale_template_matching.py),
[MTM NMS, pinned commit](https://github.com/multi-template-matching/MultiTemplateMatching-Python/blob/4f6f9723b7296d70a415dfaf9db5a4de85257cc6/MTM/NMS.py).
Airtest does not implement find_all_results for multiscale search; the peak enumeration and
IoU NMS here are a proposed composition. The ordinary Airtest matcher suppresses a rectangle
of the response map, which is not identical to IoU NMS. MTM suppression does not resolve
semantic identity. The presence threshold and variance gate are our explicit checks; the
original implementations and dependencies are not included in the pack.
