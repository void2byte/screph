# Bars, segments, counters and state grids

## Contract

Input: current frame, the found container, the scale axis/direction and calibrated
features. Algorithm output: kind, bbox, value, unit, visibility, quality, issues.
An unavailable measurement differs from a real 0. These primitives suit
progress, battery, signal, operation state and repeating cells.
The schema and pseudocode are not new Screph APIs.

## What to annotate on the Canvas

Create the area of the full track and features of its start/end; designate the fill
area as changing inside the track. Connect the areas to anchors with the available
associations and describe the dependent edges. State the axis, direction of growth,
units and meaning of the full range. The current colored fragment does not set the
full length of the scale. If the scale changes size, its two edges must have their
own anchors or a confirmed dependency on the container.

For a counter create a stable feature of the label/icon and an area for the whole
number field with units; the width must accommodate the admissible values, not only the
text on the given image. For repeating cells separate the features of the body, the
content area and the state. In descriptions and the handoff to Code use real
IDs and explicitly distinguish geometry dependencies from the changing value.
Canvas saves this model; an association by itself does not compute a percentage or
a resize.

## Choosing how to measure a continuous bar

1. Find the full track/body, then remove the border inset. The denominator is
   the length of the full usable track, not the bbox of the colored fill.
2. Declare the horizontal/vertical axis and direction of growth. A nonlinear
   scale needs an independent calibration function; the fraction is not a physical
   quantity.
3. Extract the fill mask with the `hsv_mask` step: it limits hue, saturation and
   value. Hue runs from 0 to 179, and one step takes one interval. A color that
   crosses the hue boundary, such as red, needs two masks joined by the graph node
   `mask_combine` with the `union` operation. A gradient or several themes need
   several references; a single RGB pixel transfers poorly.
4. Project the mask across the axis; for a horizontal bar p(x)=mean(mask[:,x]). Look
   for a connected run from the start of the scale with sufficient coverage. Allow
   small gaps for text/glare within a fixed limit; a separate spot farther along the
   scale does not continue the fill.
5. Fraction=filled_length/usable_track_length. The quantization error is of the
   order of 1/track_length, plus localization errors. With a clipped/occluded edge
   the exact percentage is unknown. Visible color and length are different features.

No catalog operation returns the fill fraction of a straight bar. Compute steps 4–5 in
Code or in an allowed Python step; its contract is
`cv.describe_operation(category='step', key='python_code')`.

## Segments and cells

For a segmented indicator first find all bodies, regardless of activity.
Classify the interior of each; active/total is allowed only when every segment
that is counted is fully visible. For repeated cells estimate the centers, the pitch
and the deviation of the centers from a regular lattice. A missing/merged cell does
not automatically get the nearest index. In a cell separate occupied, empty, selected,
disabled, count and unknown. A missing count text does not mean one: this is a separate
rule that must be confirmed by references. For a number use a strict OCR grammar.

Pseudocode, not an API:

```text
track = localize_complete_container(frame)
if not fully_visible(track): return unknown_with_visibility_reason
mask = calibrated_fill_mask(interior(track))
coverage = cross_axis_projection(mask, declared_axis)
length = supported_run_from_origin(coverage, bounded_gap)
return fraction=length/usable_length, units, evidence
```

## Short arc of a circular indicator

The standard operation `GUI-Circular-Progress` measures the rim contrast
against the nearest radial background. It is available only in the GUI Automation
mode.

### Geometry

Mark the center, radius and a small sector that excludes artwork, captions and
decorative control parts. The center and radius are given in pixels of the operation
input; a center of -1 means the center of the input. Angles grow clockwise in image
coordinates: 90° corresponds to six o'clock, 120° to seven.

By default the radius is 29 px, the sector is 90–93.5°, the stroke half-width is
0.9 px, and the operation takes 3 angular and 5 radial samples. At the verified radii
of 29–33 px these samples occupy up to 3×3 px. Separate background points at r±2.5 px
are needed for contrast and do not widen the indicator area itself. If the sector or
the background points leave the input, the operation returns a configuration error,
not a negative observation.

For the button artwork use a separate inner circle, stepping back from the animated
rim; its pixels must not be part of the activity indicator.

### Thresholds and result

The thresholds are expressed in uint8 channel levels, not in probability. The
operation checks two independent channels; either one is enough for a positive result:

- White: the median contrast over the rays reaches `contrast_threshold` (default 25).
- Green: a green background by itself does not confirm a stroke. `green_threshold`
  (default 15) sets the absolute excess `G-max(R,B)`. `green_contrast_threshold`
  (default 5) sets how far this excess must exceed the excess on both radial sides.
  Both thresholds must pass on the same rays, and these rays must be a majority.

On a changing colored background check the green contrast
(`ray_green_local_contrast`) and the inner/outer background values
(`ray_green_inner`, `ray_green_outer`) ray by ray; `green_local_contrast` is only their
median. Choose the threshold together with positive examples of a faint stroke.

The output `mask` marks the pixels that passed a threshold, not the whole sampled
area. It may contain pixels of single rays even when `active_evidence=false`.

The value `active_evidence=true` is a positive sign on the current frame.
`state=unknown` does not mean idle: at the start or at an animation reset the stroke
may disappear. Confirmation of switch-off and the rules over time belong to the
scenario. Check the cycle phases, active/inactive originals and different
backgrounds: run the operation with `cv.run_current` and read the values with
`cv.read_run_result`. Then save the operation and its parameters on the element with
`cv.assign_current_workflow`.

## Time and parameters

Choose the coverage threshold, inset, color intervals, gap and admissible lattice
deviation on development frames. For a stable bool apply hysteresis: switch on above
theta_on and off below theta_off. Between the thresholds keep the last confirmed
state, but no longer than the declared time. A change of source identity resets the
history. An old observation of readiness does not confirm readiness now.

Processing each frame separately does not track an object. A measurement over time
needs a sequence method or a program that keeps the identity of the source, clock and
tracked object. A sequence method returns `typed_values` by its declared output
schema, with units, alignment and clock domain. Do not present arbitrary JSON as an
exact metric.

## Acceptance and Screph

Positive: 0%, full, intermediate fill, another size, allowed gradient,
real selected/empty cells. Negative: covered edge, flash, decoration,
colored text overlay, incomplete lattice, duplicate count and a new theme.
Compute the mean absolute error and the worst error of the fraction with its unit, and
the confusion matrix of the cells. Count false-ready, an unready state reported as
ready, separately. Agreement of color and length is a consistency check, not
independent ground truth. Create the annotation and the processing through the
Canvas and CV tools; confirm a dynamic measurement with a new frame.

## Sources and algorithm changes

Reference: [ALAS color_bar_percentage](https://github.com/LmeSzinc/AzurLaneAutoScript/blob/b9a965ceeedaeab5511f327ca4c2017c13ceb60e/module/base/utils.py),
[color components](https://github.com/pengdev/claude-adb-skill/blob/7cba3bcfb265cc2e420d9ab4e118b990f1f0fb4d/tools/find_colors.py).
These sources describe algorithms; they are not delivered operations.
ALAS measures the last column with a color match after crop/optional reverse.
Our recipe requires coverage/connected support from the start, so that a separate
spot at the end does not become a full bar. When RGB color distance is used, convert
the values to int32 before subtraction, otherwise uint8 wraparound gives a false match.
Convert an inclusive bbox with size max-min+1 explicitly to half-open xyxy.
We use the ideas, we do not copy GPL/external code and do not include the backend.
