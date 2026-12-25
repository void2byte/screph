---
name: industrial-part-counting
description: Count separate components in a binary mask, checking area and merging of neighbouring parts.
---

# Counting parts by mask

For touching or overlapping parts, read [components and instance hypotheses](references/touching-instances.md).

Read the [technical recipe](references/recipe.md), then prepare inputs, parameters,
the expected result and an independent check for the current scenario.
Use the operations registered in Screph. Distinguish four outcomes: no components
found, an ambiguous count, a contract error and a count outside the expected range.

Fix the source/ROI/recipe revision before checking. Mark real photos and
controlled alterations separately; a synthetic oracle does not confirm
industrial accuracy. Save the metrics, limitations and verified inputs.

The Industrial workflow currently has maturity `foundation` and `workflow_ready=False`.
Candidate decisions and changes to the canonical annotation have their own readiness
flags. This skill grants no authority over equipment, PLC/CNC or production export and
adds no dependencies.
