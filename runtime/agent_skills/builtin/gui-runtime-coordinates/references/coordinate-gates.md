# Transform chain, half-open geometry and live claim

## Inputs/output

For every geometry declare space, origin, raster size, source/target identity and
freshness. Crop-local, operation-input/current, source-frame, presentation, Qt logical,
target-local and screen_physical_px are distinct. The output of the algorithm is a
physical area/point with a proven mapping/current claim, or a blocked reason. For a
window port the output stays in frame pixels: the port owner converts it to the screen.
Canvas zoom is not source scale; a remote frame is not the desktop of the controlling
computer.

## Math

Crop without resize: p_source=p_crop+origin. Scale s: p_source=p_work/s+origin.
For affine use a homogeneous 3×3 T; homography requires dividing x,y by w, checking for a
non-zero finite w. Compose matrices in the actual order; the inverse chain goes through
the reverse order, it is not a sum of offsets after a warp.

Transform a BBox by its four corners. The axis-aligned envelope after rotation includes
pixels outside the target. If the region is not convex, even the center of the envelope
may be outside it. Choose an interior point of the real region. Half-open xyxy requires
x1<x2,y1<y2; xywh width=x2-x1, height=y2-y1. A covering frame floors minima/ceils maxima;
an action point is rounded with a repeated inside check. The center of a bounding box is
not the centroid of a mask and is not guaranteed to be inside a concave connected
component.

Pseudocode, not API:

```text
geometry = proven_source_geometry(observation)
claim = current_exact_target_claim()
T = owner_resolved_source_to_physical_transform(claim, observation)
point = choose_verified_interior_point(geometry)
physical = apply_transform(T, point)
assert finite and inside_target_and_connected_monitor(physical)
recheck claim/freshness immediately before selected_input_dispatch
```

## Screph runtime contract

`evaluate_project_cv` returns `source_regions`: source-frame `bbox_xyxy` with the ROI
offset already added. They are present only when `coordinate_mapping` is `identity`; any
other value names the reason why the mapping is unavailable. Raw detections are not a
mouse area; mask_extent is diagnostic only. `target_bbox_xyxy` is set only when the result
contains exactly one text_anchor_region. A scaled authored ROI limits the pixels that CV
processes; it does not localize a moving target on a fresh frame.

`open_project_window_binding(project_path)` is a context manager. For a window project
the user selects the window in a dialog; for other projects the result is `None`. Pass
the result to `load_project` or `load_project_elements` as `window_binding`. Cancellation,
a lost window and a project file changed before loading raise an error; old coordinates
are not used. `window_hint` does not permit selecting a similar target automatically.

`GuiElement.area` is `(x, y, width, height)` and `center` is `(x, y)`, both in
screen_physical_px. `source_bounding_box` keeps the coordinates saved in the project.
For a window project, every read of `area` and `center` uses the current window
geometry; a tuple saved earlier becomes stale after a move or resize. For a monitor or
screen region project, coordinates are computed once at load; after a change of monitor
layout, load the project again. The loader only shifts and scales the saved rectangle to
the current position and size of the window or monitor. If the application rearranges its
content, localize the target again on a fresh frame.

The local `click_in_area` and `move_to_area` choose a random pixel of the passed area, so
every pixel of it must belong to the target. For an exact point pass `(x, y, 1, 1)`. For
a non-convex region pass `{"shape": "polygon", "points": [...], "holes": [...]}` with
integer vertices. Pass the final target check as `before_dispatch`: the library calls it
before the movement and before each button press.

Do not multiply physical pixels by DPR again. Negative x/y are correct for a monitor to
the left/above. The input library rejects a point outside the connected monitors, in a
gap between them, or outside the monitor selected in the input settings. Do not clamp
such a point: clamping hides the error and selects a different object.

## Parameters and acceptance

Observation age, mapping residual, target bounds and interior margin are chosen according
to the hit region size/surface speed. Check roundtrip, corners and independent interior
control points in declared pixels.
Cases that must pass: crop offset added once, inverse scale, negative origin, physical
pixels without extra DPR, refresh after a window move. Cases that must be rejected: mixed
source IDs, unknown transform, stale claim, offset or DPR applied twice, zero-size bbox,
NaN, bbox center outside the component.
A verified mapping does not prove that input is delivered; an action requires a separate
postcondition. Algorithm sources give no permission for live input and no new API.

## Sources of edge cases

Reference: [uiautomator2 pos_rel2abs](https://github.com/openatx/uiautomator2/blob/657c5d791075945cc21e78e125b220461c8ae99c/uiautomator2/__init__.py),
[color-component geometry](https://github.com/pengdev/claude-adb-skill/blob/7cba3bcfb265cc2e420d9ab4e118b990f1f0fb4d/tools/find_colors.py).
In pos_rel2abs a value strictly <1 is treated as normalized, exactly 1 as a pixel; the
closure may cache sizes. In Screph the space is set explicitly and the target transform
is fresh, not guessed from the number. The color source bbox has inclusive ends and the
bbox center is floored; adaptation requires explicit exclusive edges and an interior
check. Android device coordinates are not the physical desktop of our target. These
sources explain the risks; dependencies/implementations are not supplied.
