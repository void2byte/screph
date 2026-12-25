# Temporal interface observations for the Agent

Apply to loading, disappearance/appearance of an element, scroll and animation.
The result is processing conditions, evidence and a task statement for Code. One
screenshot allows describing a state, but does not prove duration, freshness after
an action or completion of a transition.

## Image processing

1. Single out the ROI of the semantic result and the auxiliary ROIs of
   motion/indicator. Hiding a spinner does not replace the appearance of the correct
   record/value/receipt. A fixed header, scrolling body and overlapping dialog have
   different scopes.
2. Find the container and a unique semantic key anew. If rows are identical,
   clipped or virtualized without a visible key, report
   `identity_unobservable`; coordinates and scrollbar do not restore identity.
3. Separate the start of a change, pixel stability and the truth of the
   postcondition. The final state may be noticed without animation; the absence of
   observed motion does not permit repeating the action.
4. For stability compare the ROI with a fixed window anchor, declaring
   channels/dtype, pixel threshold and the admissible fraction of change. Small
   pairwise differences can hide drift. Do not exclude from the mask the only area
   that proves the result.

## What is required of observations

Each observation records the source/frame identity, capture timestamp and clock
domain, ROI mapping, recipe revision, target key, time bound of the action and
decision time. Cached OCR of the same frame is not a second observation. Neither a changed pixel hash nor
the model's response time proves a new capture. Fresh frames of a still GUI may
have identical pixels. When provenance is absent, note the limitation.

Stability requires several captures over a declared time. State
the maximum inter-frame gap and age. A pause, repeated time, change of scope
or unknown postcondition breaks the window. After a break new observations are
needed; EOF and one last frame do not prove success. Keep the start of the stable
segment and the later decision time.

In the task for Code pass the scope, source clock, the time after which frames count
as following the action, semantic predicate, hold time, frame count, maximum gap and
age, pixel policy, deadline, failures and reconciliation.
These are task data, not new manifest fields, capture tools or rights of another
role.

## Verification

Check these cases: delayed correct state, a stable wrong surface, a disappeared spinner
without a result, repeated capture, slow drift, gap, overlay and rows without
identity. The truth of the transition is independent of the stability detector.
Measure false confirmation, rejection and decision time; synthetic cases do not
replace a real temporal replay with independent action boundaries.

Sources read:
[stb-tester transition](https://github.com/stb-tester/stb-tester/blob/e0ddb71bab2371e5e64ee9e74e0add2a3e42d9ab/_stbt/transition.py),
[its tests](https://github.com/stb-tester/stb-tester/blob/e0ddb71bab2371e5e64ee9e74e0add2a3e42d9ab/tests/test_transition.py),
[Playwright screenshot expectation](https://github.com/microsoft/playwright/blob/7ad3fba1aad9471c7e46d67a11b0e710a5d77ea8/packages/playwright-core/src/server/page.ts).
Their behavior is not a qualification of Screph, the camera or the OS.
