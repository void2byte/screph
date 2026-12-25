---
name: gui-visual-targets
description: Localize GUI targets with templates, masks, multi-scale search and semantic constraints; resolve ambiguous matches.
---

# Visual targets and reference features

Decide from the context whether the target may already be annotated in the required window
or module. If in doubt, read `canvas.inspect_objects` and check the family of related
elements in that window. If the window is known to be annotated for the first time, go
straight to its elements. Search again when signs of a match appear or the context changes.

The annotation agent's chat maintains the shared annotation base. Use the existing chat of
the project; create one if there is none. If an element already solves the task, return
its name or ID, the required window and anchor, the revision and an example of calling the
anchor. For example, answer a repeated request for a launch button with the existing button.
A separate variant is justified when a different shade, state or context changes
recognition or the meaning of the action. Verify this on representative frames, save the
variant in the element's family and explain when to choose each one.

1. Choose the stable part of the target; leave out the counter, the hover highlight and the background. Describe the container and the distractors: similar objects that may be mistaken for the target.
2. Read `canvas.describe_region_tools`, `canvas.describe_feature_tools`, `canvas.inspect_objects`; examine a small detail with `canvas.inspect_crop` using the `image_id` of the attached frame.
3. Read the [template algorithm](references/anchors.md). Choose the metric, scales, presence gate and ambiguity rule.
4. Find the operation in `cv.list_available_methods` and read its contract with `cv.describe_operation`. Template search is `category='step', key='template_match'`; its limits are listed in [Screph and sources](references/anchors.md#screph-and-sources). Author Canvas/CV, then evaluate fresh localization on frames without the target and on frames with repeated targets.
5. When the target rotates, changes size or is partly covered, apply the usual search optimizations:
   - First find a feature that does not change: a round core, a color or a pixel grid. For the grid, use the share of matched points instead of requiring all pixels. Then search for the angle and scale around the found place.
   - Remember the found angle, scale and place. Try them first in the next search.
   - Under occlusion, search by any visible part of the target.

Changes go through the Canvas/CV owner, the attached `image_id`, source/revision guards and the current task policy. External sources describe algorithms, not available tools or permission to install a backend.
