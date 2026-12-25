---
name: gui-dynamic-layouts
description: Annotate on the Canvas reference features and dependent areas of a GUI with changing position, size and composition; define relations under scroll, resize and reflow for later implementation in Code.
---

# Scrolling, scale and dynamic interfaces

1. Name what changes: position, width/height, edges, composition of repeating elements or a value inside an area. Separate this from the stable features.
2. Read [authoring dependent areas on the Canvas](references/canvas-dependencies.md). Get the available types from `canvas.describe_region_tools`, `canvas.describe_feature_tools` and `canvas.describe_relations`, and the current IDs and revision from `canvas.inspect_objects`.
3. Create real features, areas and relations; describe which anchor determines each changing boundary. Each change is prepared as a preview and applied after confirmation. Check the created objects and save the project.
4. To choose a CV way of matching the anchors also read [transform and reflow](references/layout-variation.md). An authored frame on one image does not by itself prove dynamic localization.
5. Pass to Code the saved IDs, feature roles, area dependencies and the conditions of an unknown result. Code implements the execution of the dependencies; the result of this skill is the Canvas annotation and its understandable contract.

When scrolling, read [overlap and re-search](references/scroll-overlap.md). For animations, loading and scrolling verify [frame freshness and the meaning of the result](references/temporal-evidence.md).

Changes go through the Canvas/CV owner, the attached `image_id`, source/revision guards and the task's active policy. External sources describe algorithms, not available tools or permission to install a backend.
