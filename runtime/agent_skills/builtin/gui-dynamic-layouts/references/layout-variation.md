# Dynamic layout: anchors, viewport and fresh structure

## Contract and model choice

Input: reference/current frames of one declared surface, stable
anchors, allowed scale/translation, body/header ROI and semantic keys.
Algorithm output: fresh anchor boxes, transform hypothesis, residual/coverage,
viewport keys and valid/relocalize/unusable. This is a schema, not a Screph API.
A resize with wrapping of rows and columns is reflow, not a single scale.
Perspective requires a separate available method with a proven spatial contract.

## Anchors and ROI

1. Find a stable anchor of the current container by a template with a finite scale
   range. First apply a presence gate, then check uniqueness.
2. Backproject the box from the resized working ROI through scale and origin. Do not
   move the reference bbox by the window size without a new detection. Do not
   include a changing counter/text in the anchor template.
3. If several independent anchors are available, compare the relations between
   them: the translation/scale hypothesis must explain distances and sizes
   within the allowed error budget. Spatial coverage matters more than the number
   of neighboring anchors. Unknown/contradicting anchors require relocalize.
4. A fixed header and a scrolling body have different motions; declare separate
   scopes. On reflow extract containers/separators again, then the target.
   Do not "fix" text wrapping by changing the scale or a coordinate label.

## Scrollbar as an auxiliary metric

Find the track and thumb on the current frame, independently of the body content.
For a thumb of length l, usable track length L and thumb center m measured from the
start of the track, the relative position is `(m-l/2)/(L-l)`. With L-l≈0 the
scrolling range is undefined; do not divide by zero.
The measurement makes sense only with a complete visible track/unique thumb.
Fixed-resolution constants and a disappeared scrollbar do not prove success.

In the final program scroll is limited by the task budget. After each permitted
action observe new semantic viewport keys and their overlap. The target must
appear/change in the body. The scrollbar fraction may confirm motion,
but not the identity of a record and not the full end of the list. If the keys did
not change, distinguish loading, end, failed input and unreadable frame; do not
repeat endlessly.

Pseudocode, not an API:

```text
anchors = fresh_multiscale_anchor_search(current_frame, finite_ranges)
if missing_or_ambiguous(anchors): return unusable
geometry = check_independent_anchor_relationships(anchors)
structure = known_structure(geometry)
if contradictory_or_reflow(geometry): structure = fresh_structure_detection()
viewport = extract_fresh_semantic_keys(body)
return anchor/structure/viewport evidence with explicit visibility
```

## Time, parameters and Screph

The start of a change and a stable ROI are checked separately by frame difference,
threshold and stability window. A stable wrong surface is not a postcondition.
An external monotonic deadline is mandatory if the frame stream has stopped.
Parameters: scale range, anchor presence/margin, residual pixel budget,
minimum coverage, frame-difference threshold and viewport step/time budget.
Fix all of them before running the checks.

Read the parameters and `spatial_behavior` of the operation with
`cv.describe_operation`.

- `template_match` searches one scale by default. Set `scale_min`, `scale_max` and
  `scale_steps` for a multiscale search.
- `text_anchor_region` finds text anchors with OCR on the current image and builds
  one region from them. A missing or repeated anchor gives no region.
- `layout_regions` builds named regions from the found elements. It rejects an image
  that was geometrically transformed earlier in the recipe or has no spatial state.
- `python_code` keeps the raster size and returns geometry in input space; an
  internal resize must be inverse-mapped.

DPI/Qt logical/physical is a separate runtime mapping; Canvas zoom is not source
scale.

## Verification and references

Positive: shift, allowed scale, body scroll with a fixed header, stable anchors
after resize. Negative: reflow, repeated icons, overlay, partial scrollbar,
full-length thumb, stalled frames, new theme/target and same keys after input.
Evaluate target localization error, correct rejection and semantic progress;
two screenshots do not qualify physical scroll.

Reference: [Airtest multiscale search](https://github.com/AirtestProject/Airtest/blob/d729c631d2032521be1e2168a249a2a89d79af2a/airtest/aircv/multiscale_template_matching.py),
[ALAS scrollbar observation](https://github.com/LmeSzinc/AzurLaneAutoScript/blob/b9a965ceeedaeab5511f327ca4c2017c13ceb60e/module/ui/scroll.py),
[stb-tester transition observation](https://github.com/stb-tester/stb-tester/blob/e0ddb71bab2371e5e64ee9e74e0add2a3e42d9ab/_stbt/transition.py).
Some of these sources rely on a fixed resolution or treat disappearance as success.
This recipe requires fresh evidence of structure and content; the source
implementations are not included.
