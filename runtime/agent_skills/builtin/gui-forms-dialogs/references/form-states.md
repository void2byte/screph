# Classifiers of visible form states

## Data

Input: the current frame, the found active container, its controls and labels, and
reference examples of the visible states. Algorithm output: role, bbox, state,
features, alternatives, reason. Checked, focus, disabled, loading and occluded are
independent axes, not one bool.
Password bullets do not reveal the content. The data schema is not a new tool API.

## Container and label assignment

Localize the dialog/menu before its buttons. An OK button behind a modal is a
distractor. Build a matrix of admissible label/control pairs from alignment, distance
in text-height units, the common container and separators. Find a one-to-one
assignment in which a label or a control may stay unmatched. Choosing the nearest
neighbor fails in two columns and may assign one label to two fields. When candidates
are equal, do not invent a connection.

## Checkbox/radio/field

1. Find the checkbox or radio body, then take the inner ROI, inset from the border.
2. In this ROI measure ink occupancy, connected components and the shape of the mark:
   diagonal segments of a check mark, the central disc of a radio or the horizontal
   stroke of the indeterminate state. Compare them with the local background and
   calibrated references. A check mark outside the body does not count.
3. Determine disabled by separate features or references of the theme. Low contrast
   does not mean unchecked. Evaluate a radio within its group; report a contradictory
   selection as ambiguity and do not correct it automatically.
4. Analyze the value ROI of a field separately from label/helper/error. A
   placeholder is not entered text; missing OCR output does not prove an empty field.
   A password field gives only visible-nonempty. A focus border does not confirm input.
5. For a button, extract a stable interior and compare its contrast or template with
   the references. No universal brightness threshold determines disabled. With a
   spinner or overlay the state is loading or occluded; readiness is not confirmed.

Pseudocode, not an API:

```text
container = locate_active_surface(frame)
controls = locate_controls(container)
pairs = constrained_unique_label_assignment(labels, controls)
for control in controls:
    features = interior_border_text_features(control)
    scores = calibrated_state_comparison(features)
    emit pairs[control], decisive_class_or_unknown(scores)
         plus focus/disabled/loading/occluded flags
```

## Parameters and postcondition

Parameters: inset, contrast normalization, classification margin, group rules,
allowed themes and the number of fresh frames needed to leave the loading state. An
unknown theme gives unknown. A menu at the screen edge may open on the other side;
look for the item in the freshly opened container. After typing, read the value in
the field; after Apply, observe the effect in the container that must change. A
disappeared dialog does not by itself confirm saving. Keep error/validation text
separate from the value.

## Verification

Positive cases: checked/unchecked/indeterminate, empty/value, active modal,
confirmed change of value. Negative cases: focus taken for checked, placeholder for
value, disabled for empty, an icon's check mark, OK in the background, clipping,
loading. Compute the confusion matrix with an unknown class. Count false-enabled, a
disabled control classified as enabled, separately. A transition needs an after frame
of the same target; one screenshot confirms only an observation.

To implement the algorithm, first choose from the operations in
`cv.list_available_methods` and read their contracts with `cv.describe_operation`. If
they are not enough and a Python step is allowed, read its contract:
`cv.describe_operation(category='step', key='python_code')`. The pseudocode does not
permit controlling the interface directly.

## Technical basis for color/components

The standard `hsv_mask` step selects a colored mark by HSV limits. In an allowed
Python step you can use squared RGB distance:
D²=(r-r0)²+(g-g0)²+(b-b0)² ≤ tolerance². Convert the values to int32 before
subtraction: uint8 subtraction wraps around, and int16 cannot hold the sum of squares.

In a GUI project the `connected_components` step always uses 8-connectivity. Give it
the mask from the previous step; without a mask it thresholds the image itself.
`area_min` is 10 pixels by default: lower it for a small mark. In your own code
declare the connectivity (4 or 8) and the minimum pixel area.

The border inset excludes the outline of the body from the mask. The bbox center is
not the centroid, and either may lie outside the component; when a point on the mark
is needed, take a pixel of the component. A color hit does not mean checked without a
localized body and state examples.

References: [color components recipe](https://github.com/pengdev/claude-adb-skill/blob/7cba3bcfb265cc2e420d9ab4e118b990f1f0fb4d/tools/find_colors.py),
[Playwright actionability implementation](https://github.com/microsoft/playwright/blob/f992162f04ae0b0b5a0f4b6114b894215be98995/packages/playwright-core/src/server/dom.ts).
The first source uses RGB tolerance and 8-neighbor components; the second
separates the visible/enabled/stable/occluded preconditions. We adapt these
axes to verifiable pixels; the presence of a DOM or Android CLI is not assumed,
internal Playwright APIs are not called and no hidden UIA/DOM fallback is
introduced.
