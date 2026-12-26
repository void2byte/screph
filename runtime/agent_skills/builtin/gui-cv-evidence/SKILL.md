---
name: gui-cv-evidence
description: Author and evaluate GUI CV workflows by typed ports, an independent reference, hard negatives and source/recipe provenance.
---

# GUI CV algorithm and result verification

To compare skills or models, read [the effect evaluation protocol](references/skill-effect.md).

1. Declare the input, the output kind, units and coordinate space, and what counts as correct, including the absent, ambiguous and error outcomes.
2. Read [the evaluation cycle](references/evidence-loop.md), then `cv.list_available_methods` and `cv.describe_operation` for the specific operations.
3. Assemble the processing from existing CV and machine learning operations into a visible chain or graph. Parameters, connections and intermediate results must remain editable in the GUI; do not replace ready-made methods with Python code.
4. A narrow Python step is allowed for a specific missing operation after explaining the gap in the catalog. Create or add composite Python code that includes several CV/ML stages or wraps ready-made methods only on the user's direct instruction for such a solution. This also applies to saved code operations; several Python steps must not hide the same workflow. A general request for automation, full_access, delegated mode and permission to execute code do not replace such an instruction. Follow any stricter restriction set by the user.
5. For an allowed Python step first read the `python_code` contract. Use `publish_code` in `cv.patch_pipeline_spec` for a linear step or in `cv.patch_graph_spec` for a graph node. Connect the published ports by key. Request `cv.review_pipeline_code` for the exact target and both digests under the active review policy. Permission to choose a code solution does not make the published version trusted.
6. Freeze the recipe before running it on independent inputs (the holdout). Read the terminal receipt and the typed output of each run. A holdout example used for a correction becomes a development example.

Make changes through the Canvas and CV tools with the attached `image_id`, the source and revision checks and the task's active policy. External sources describe algorithms; they do not add tools or permit installing a backend.
