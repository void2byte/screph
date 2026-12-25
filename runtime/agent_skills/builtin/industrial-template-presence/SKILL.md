---
name: industrial-template-presence
description: Check for the presence of a characteristic reference fragment, match coordinates and ambiguity.
---

# Part presence by template

For a label or a machine-readable code, read
[presence and marking content](references/mark-observation.md).

Read the [technical recipe](references/recipe.md), then prepare inputs, parameters,
the expected result and an independent check for the current scenario.
Use the operations registered in Screph. Distinguish four outcomes: absence,
ambiguity, a contract error and an inspection FAIL.

Fix the source/ROI/recipe revision before checking. Mark real photos and
controlled alterations separately; a synthetic oracle does not confirm
industrial accuracy. Save the metrics, limitations and verified inputs.

The Industrial workflow currently has maturity `foundation` and `workflow_ready=False`.
Candidate decisions and changes to the canonical annotation have their own readiness
flags. This skill grants no authority over equipment, PLC/CNC or production export and
adds no dependencies.
