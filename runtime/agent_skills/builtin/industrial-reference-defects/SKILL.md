---
name: industrial-reference-defects
description: Register the current frame against a reference, limit the overlap and measure the change mask with an independent oracle.
---

# Deviations from a reference

To set thresholds and evaluate quality, read [holdout and empty cases](references/holdout.md).

Read the [technical recipe](references/recipe.md), then prepare inputs, parameters,
the expected result and an independent check for the current scenario.
Use the operations registered in Screph. Distinguish four outcomes: no changes found, an
ambiguous result, a contract error and an inspection FAIL.

Fix the source/ROI/recipe revision before checking. Mark real photos and
controlled alterations separately; a synthetic oracle does not confirm
industrial accuracy. Save the metrics, limitations and verified inputs.

The Industrial workflow currently has maturity `foundation` and `workflow_ready=False`.
Candidate decisions and changes to the canonical annotation have their own readiness
flags. This skill grants no authority over equipment, PLC/CNC or production export and
adds no dependencies.
