---
name: industrial-dimensional-inspection
description: Measure contours, rotated rectangles and circles with explicit units and an ambiguity check.
---

# Geometric dimensions of parts

For choosing the measured geometry, short arcs and subpixel claims, read
[independent geometric reference](references/geometric-oracle.md).

Read the [technical recipe](references/recipe.md), then prepare inputs, parameters, the
expected result and an independent check for the current scenario.
Use the operations registered in Screph. Distinguish four outcomes: no contour found, an
ambiguous selection, a contract error and a tolerance FAIL.

Fix the source/ROI/recipe revision before the check. Mark a real photo and controlled
changes separately; a synthetic oracle does not confirm industrial accuracy. Save the
metrics, limitations and verified inputs.

The Industrial workflow currently has maturity `foundation` and `workflow_ready=False`.
Candidate decisions and changes to the canonical annotation have their own readiness
flags. This skill grants no authority over equipment, PLC/CNC or production export and
adds no dependencies.
