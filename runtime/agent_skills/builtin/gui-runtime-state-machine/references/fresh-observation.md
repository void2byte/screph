# Fresh observations in the program

Use this when the success of an action is determined by frames over time: loading, a row
change, form confirmation, scrolling. `run_verified_action` calls `postcondition()`
without arguments and accepts any truthy result as success. It does not supply a frame
ID, a timestamp, an ROI or OCR: the callback must obtain and check them itself.

## Verifiable example

[observation_gate.py.txt](observation_gate.py.txt) is an original executable offline
example with NumPy, not a built-in API or plugin. It does not capture frames, run OCR or
send input. The final program must not import it from the Screph installation: if needed,
put an adapted and tested copy into the program's sources and delivery.

Create one `ObservationGate` per action and pass each frame to it as an `Observation`.
Set:

- `source_id`, a unique `target_key` and `roi_xywh` in source pixels. `pixels` contains
  only this ROI. A change of source, geometry, recipe or target record requires a new gate;
- `sequence`, `captured_at` and `clock_id` from the capture owner. The callback counter
  and the time the OCR was received do not identify a frame;
- `after` (the moment after dispatch), `deadline`, `max_age` and `max_gap` between frames
  **on one scale and in one unit**. Unix time must not be compared with monotonic without
  an established conversion. A missing time means unknown freshness;
- `semantic_match`: the result of checking the expected state on the same frame and for
  the same `target_key`. `None` means unknown, `False` means a wrong state. Pass exactly
  `True` for success: a bbox, a score or another object is not accepted;
- a positive `hold_seconds`, `min_frames` (at least two), `pixel_threshold` for uint8
  pixels and `max_changed_fraction`, the permissible share of changed pixels. The default
  thresholds require exact equality; for a real image, choose them from labeled data.

The ROI is compared with the fixed first frame of the stability window, so that small
pairwise differences do not hide gradual drift. Stability is reset by a repeated sequence
or time, a frame that is too old or from the future, a different clock, source, key or
ROI, a predicate that is not `True`, or an invalid array. A long gap starts a new window
from the current frame; it does not confirm the elapsed time. The end of the stream adds
no confirmation.

Identical pixels from different genuine captures are permissible: a pixel hash does not
replace frame identity. The example cannot recognize old pixels that arrive with new
metadata, so check separately that the capture source reports genuine data.

## Observation through a window port

If the program works through `runtime.host_execution.window_port`, for `completed` use
`window.capture(after_ns=receipt.boundary_ns)`. Other statuses have no boundary. The port
rejects a frame of another source or session. Compare `frame_id`, `sequence` and
`captured_at_ns` only between frames with the same `reference`. Measure age through
`window.clock_ns()` on the node's clock. The program's local clock is fine for its own
waiting period. Do not mix scales. The program itself decides how many observations it
needs. A late result does not allow the command to be sent again.

## Local example with run_verified_action

In `postcondition()`, obtain **one time-bounded observation** through the selected
Capture/CV owner, check the program's guards and call
`gate.feed(observation, observed_at=now)`. Return `decision.confirmed`; keep the reason
from `decision.status` separately from `ActionResult`. Create the gate once, right after
the dispatch, for example at the end of `action()`, and set `after` to that moment. Do not
create it anew in every callback. This only shows how to combine the parts: the program
supplies its own capture adapter, and the action is still sent once.

The helper's deadline starts after the action and is checked only **between** callbacks.
It does not interrupt a hung synchronous capture, OCR or action. Each such operation
needs its own timeout or cancellation at its owner and a time check after return. If a
callback returns `True` after the deadline, the helper still reports `confirmed`; the
example gate rejects such a late frame. A detached thread or a hidden backend does not
replace a bounded wait.

Record the start of the stable section (`first_capture`), the later decision time
(`decided_at`), the number of observations (`samples`) and the rejection reason. The gate
confirms only the selected visual condition. Check separately that the action caused it
and that the business operation was accepted. The reconciliation rules are in
[transitions and reconciliation](transitions.md).

## Verification and origin

The local synthetic checks of the example include delayed success, wrong scope,
repeated/regressed time, old/future frame, EOF, gap, stable wrong state, drift, pixel
layout and late confirmation. Composition with the real `run_verified_action` is checked
with a callback and without an input device. These checks do not cover a real camera, OS
or model.

Sources of the idea: [stb-tester: start and stability of a transition](https://github.com/stb-tester/stb-tester/blob/e0ddb71bab2371e5e64ee9e74e0add2a3e42d9ab/_stbt/transition.py),
[Playwright: stability and expected image](https://github.com/microsoft/playwright/blob/7ad3fba1aad9471c7e46d67a11b0e710a5d77ea8/packages/playwright-core/src/server/page.ts).
The source code was read; upstream was not executed and its code is not included.
