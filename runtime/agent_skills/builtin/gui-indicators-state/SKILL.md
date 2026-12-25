---
name: gui-indicators-state
description: "Annotate on the Canvas scales, counters and cell states: stable anchors, dependent areas and changing measures with units, visibility and uncertainty."
---

# Indicators and cell states

1. Choose the primitive: continuous bar, segments, counter or occupied/selected cell; declare the units and the full container.
2. Read [indicator annotation and measurement](references/indicator-primitives.md). On the Canvas create features for the stable anchors, areas for the track and the value, and the relations between them; separate the fill from the border, text and decorative effects.
3. Describe which edges/sizes depend on the anchors and which measures change inside an area. Choose CV operations from `cv.list_available_methods` and read their contracts with `cv.describe_operation`. Rules over time belong to a sequence method (`cv.sequence.list_methods`) or to the program in Code.
4. Check the zero, full and partial cases, clipping and overlay. Pass to Code the saved IDs, dependencies, units and unknown conditions; one observed number does not become a constant property of an area.

For a circular indicator mark a short arc segment separately from the full
container. In the GUI Automation mode use `GUI-Circular-Progress`; read its contract with
`cv.describe_operation(category='method', key='GUI-Circular-Progress')`. The operation
measures local contrast against the radial background and publishes values
and a mask. After `cv.select_method` check `params_kept_from_previous_use`: the center and
radius may remain from another element. Save the configured operation on the element
with `cv.assign_current_workflow`. A missing stroke means unknown, not a proven
switch-off: it also disappears at the start and at a cycle reset.

Changes go through the Canvas/CV owner, the attached `image_id`, source/revision guards and the task's active policy. External sources describe algorithms, not available tools or permission to install a backend.
