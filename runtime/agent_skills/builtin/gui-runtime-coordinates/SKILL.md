---
name: gui-runtime-coordinates
description: Verify the chain from CV source geometry to physical desktop, half-open boundaries, the interior action point and the fresh identity of the live target.
---

# GUI coordinates and the live target

For platform transforms read [Windows, Linux and Android mapping](references/platform-mapping.md).

1. Write out the spaces: crop/current/source, target-local and physical desktop. Establish the exact live claim.
2. Read the [mapping math](references/coordinate-gates.md); check the inverse chain, exclusive edges and the interior point.
3. Use the current startup resources. The project loader (`load_project` or `load_project_elements`) converts saved areas to screen coordinates; a moving target must be found on a fresh frame. Raw detections are not a ready input area. When working through a window port, keep coordinates relative to the frame: its owner converts them to the screen.
4. Before each action, refresh the target and its geometry. If the transform is unknown, the claim is stale or the point is out of bounds, send no input and report the reason.

For movement inside a narrow drop-down list, first bring the pointer to a point inside
the visible list. Then perform the action inside the `straightened_motion` context
manager; calling it without `with` changes nothing:

```python
from automation_runtime import click_in_area
from screph_input.input_devices.motion import straightened_motion

with straightened_motion(0.85, max_curvature=0.08, distance_jitter=0.02, candidate_count=3):
    click_in_area(item_area)  # (x, y, width, height) of the list item, physical pixels
```

The library selects recorded movements by curvature, excludes those that move backward
and straightens the selected one. If no recording fits, it raises an error before the
movement. After the click, verify the effect on a fresh frame. If the list has
disappeared, find the control that opens it again and check the state of the item before
repeating.

To halve the requested pointer travel time for one action, wrap it in
`with straightened_motion(0, duration_factor=0.5):`. The positive finite factor
scales the device's movement duration, including drags. Device pacing and step
limits still apply. Click intervals and pauses stay unchanged.

Use the resources of the current Code scope and the selected owner environment; preparing
code does not grant new permission to launch or to send input. External algorithm sources
do not replace the supplied API contract.
