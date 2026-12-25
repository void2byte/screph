---
name: industrial-inspection-program
description: Prepare a Code program from the exact owner-published industrial recipe, preserve parameters and check the result and failures.
---

# Reproducible inspection program

For a program that evaluates inspection quality, read
[fixed threshold and accounting of all cases](references/evaluation.md).
For DataMatrix marking, read
[observation, payload and decision](references/mark-decision.md).

Read the [technical recipe](references/recipe.md), then prepare inputs, parameters, the
expected result and an independent check for the current scenario.
Use the operations registered in Screph. Distinguish four outcomes: nothing found, an
ambiguous result, a contract error and an inspection FAIL.

Fix the source/ROI/recipe revision before the check. Mark a real photo and controlled
changes separately; a synthetic oracle does not confirm industrial accuracy. Save the
metrics, limitations and verified inputs.

The Industrial workflow currently has maturity `foundation` and `workflow_ready=False`.
Candidate decisions and changes to the canonical annotation have their own readiness
flags. This skill grants no authority over equipment, PLC/CNC or production export and
adds no dependencies.
