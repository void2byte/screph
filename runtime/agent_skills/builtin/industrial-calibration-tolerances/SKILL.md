---
name: industrial-calibration-tolerances
description: Separate pixel/world measurements, fix the scale and check asymmetric tolerances without false metrological qualification.
---

# Calibration and tolerance checking

For the direction of transforms and a qualified decision, read
[error budget and limits of tolerance checking](references/error-budget.md).

Read the [technical recipe](references/recipe.md), then prepare inputs, parameters, the
expected result and an independent check for the current scenario.
Use the operations registered in Screph. Distinguish four outcomes: nothing found, an
ambiguous selection, a contract error and a tolerance FAIL.

Fix the source/ROI/recipe revision before the check. Mark a real photo and controlled
changes separately; a synthetic oracle does not confirm industrial accuracy. Save the
metrics, limitations and verified inputs.

The Industrial workflow currently has maturity `foundation` and `workflow_ready=False`.
Candidate decisions and changes to the canonical annotation have their own readiness
flags. This skill grants no authority over equipment, PLC/CNC or production export and
adds no dependencies.
