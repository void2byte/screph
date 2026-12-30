# Bounded state machine and reconciliation

## States and inputs

Observe/ready/dispatched/waiting/confirmed/not_performed/unconfirmed/unknown/
cancelled are program execution states. The application's domain state (dialog_open,
record_selected, etc.) is stored separately. For each transition define the action
identity, exact target, fresh observation, precondition, action, postcondition, deadline
and a way to find out an unknown outcome.

Pseudocode, not API:

```text
while within_task_budget:
    check_cancel_and_target_claim()
    observation = fresh_perception()
    if absent_or_ambiguous_or_error(observation): stop_with_reason
    if not precondition(observation): return not_performed
    result = dispatch_once_then_observe_to_deadline()
    if confirmed(result): advance_domain_state
    elif uncertain(result): reconcile_without_repeating_effect()
    else: terminate_or_take_explicitly_safe_transition
```

## Connecting to the assigned window

When porting a finished program, keep its own transitions. Replace the library calls in
the adapter. Obtain a frame through `runtime.host_execution.window_port`, choose the
action in the program and pass `frame=` in the permitted call. Check `receipt.status` and
`release`: `unknown` in `release` means that a button or key may still be held. On
`completed`, verify the result on a [fresh observation](fresh-observation.md). If the
outcome is unknown, request the same receipt with `window.receipt(command_id)`. This works
only for commands of the current session. After the window is reopened, call
`read_receipt(route, resource, grant=grant, command_id=command_id)` with the `window.grant`
of the earlier session, so save it together with the command ID. Neither a timer nor
successful delivery gives grounds to repeat the action.

The set of area shapes, keys and parameters depends on the port and the resource rights.
The local examples below do not extend these capabilities: `click_area` of the port
accepts only a rectangle in frame pixels, and its only modifier is `CTRL` with a single
left click. If a required function is missing, report the missing operation. Do not use
the host's own device and do not change the permitted area to get around the limitation.

## Local library call

To click or to park the pointer, pass the recognized permitted area to
`automation_runtime.click_in_area` / `move_to_area`; the library chooses a random point
inside it. If you call `GuiActuator.click_area` directly, always pass `button`, `clicks`,
`interval`, `pause_before` and `pause_after`: in record mode they have no defaults.
`GuiActuator.move_to_area` likewise needs `pause_after`. Besides `(x,y,w,h)`,
`dict(shape="circle", center=(x,y), radius=r)` and
`dict(shape="polygon", points=[...], holes=[...])` are supported.
Do not replace a narrow permitted shape with its bounding box. To translate a whole shape
from source pixels, use
`automation_runtime.input_areas.parse_area(area).translated(dx,dy).to_spec()`;
add the origin only once. The clickable inner disc of a button and its outer image may
differ. An empty area is rejected.

When hovering over another control could change the UI, request a detour in the
same move with `actuator.move_to_area(target, pause_after=0.0, avoid=menu)`.
Use one of the shapes above or a sequence in physical desktop pixels. On a
window port, use `window.move_to_area(target, frame=f, avoid=menu)` with both
areas in frame pixels. Click and drag calls do not accept `avoid`. The destination
stays unchanged even if the pointer must cross the area near its edge. Check the
actual UI on a fresh frame before the next action.

A key together with a click is one operation `click_in_area(..., modifiers=('W',))`: the
common owner presses it after the movement and the late check, holds it during the click
and releases it on error as well. `CTRL`, `ALT`, `SHIFT`, `WIN` (in upper case), letters and
digits are supported. A letter denotes the physical key without implicit Shift, regardless
of its case. For an ordinary F1 use `automation_runtime.press_key('F1')` without a click;
do not compose a held-key action out of separate low-level commands.

`run_verified_action(bot, action, postcondition=None, *, timeout=5.0, interval=0.1)`
calls `action` **once**, then `postcondition` until the deadline. Callbacks are code of the
final program. If `action` returns `False`, its precondition was not met; any other result,
including `None`, means that the action was dispatched. During the callbacks, the
module-level input functions use the actuator of this `bot`. `timeout` is finite and
nonnegative, `interval` is positive. Cancellation is checked before and after the callbacks.
The helper does not retry the action.

| ActionStatus | Meaning |
|---|---|
| sent | dispatch without a postcondition |
| confirmed | postcondition observed after the action |
| unconfirmed | deadline without confirmation |
| not_performed | input disabled, precondition false, or nothing recorded in record mode |
| recorded | input recorded without a physical effect; the postcondition is not called |
| cancelled | session cancelled, possibly after the action was dispatched |
| unknown | an exception; the outcome of the effect is undetermined |

`bool(ActionResult)` is true only for confirmed. The helper calls `postcondition()`
without arguments and does not check the origin of the result. The callback must itself
obtain a new frame and check its identity and time; it must not return cached OCR or a
non-empty object.
The [recipe and executable example](fresh-observation.md) show checks of time,
sufficiency of observations and the semantic result. A stable but wrong screen does not
satisfy the postcondition.

## Periodic observation

Prepare models and static recipes before the working loop. In one pass, obtain one
snapshot and read the related dynamic indicators from it; pass pixels/readings in RAM,
not through temporary files for each field. Keep the original source identity and native
timestamp, including on a cache hit.

Set the monitoring interval explicitly, with a finite minimum and maximum according to
the permissible data age. Take into account the duration of the previous pass, the load
and state changes: a stable background permits less frequent checking, a dangerous
change, an error or an expected postcondition require more frequent checking. Do not
start overlapping full passes and do not accumulate a queue of old frames. Waiting must
be interruptible by Stop/an event; do not delay a ready action with a fixed pause only
because of the background monitoring period. A new action and its postcondition have
their own freshness gates, and an unknown value is not replaced by the last known one
without stating its age.

## Start/stabilization and retry

Assess the start of a change and the stabilization of the required ROI separately. The
stability window is measured by the frame clock with a threshold pixel difference. Bound
the wait with an external deadline even when the frame stream stops; the clocks must be
consistent. The helper does not interrupt a synchronous callback: capture/OCR need their
own bounded timeout/cancellation and a time check after return.
A start timeout does not prove that input was not delivered; a fast effect may have been
missed. A repeat is permissible only after reconciliation and verification of
the specific idempotency. Delete/submit/payment may complete despite a transport
exception: observe an independent effect/key/receipt before a new action. If the outcome
cannot be established, report `unknown` with the evidence and do not retry.

Even a safe repeat requires a fresh target: a neighboring row may occupy the bbox of a
deleted one. A target/source change resets the history. Bound the overall budget,
transitions, observations and backoff. Scroll is confirmed by semantic viewport
progress, not by the scrollbar disappearing. In `finally`, release resources through the
session owner; do not create a second executor and do not reopen the transport.

## Verification

Positive cases: one action call, a delayed postcondition, a False precondition, record mode
without `confirmed`. Negative cases: a stale frame after the action, a partial transport
error, target loss, timeout, stalled frames, cancellation before the event and while
waiting, an invalid interval. Check the actual order of events and the absence of a
duplicate side effect, not the code text. The sources below are algorithmic references,
not a Screph backend; real execution goes through the current owner/controller.

## Sources and difference from ready-made retry loops

Reference: [stb-tester press_and_wait](https://github.com/stb-tester/stb-tester/blob/e0ddb71bab2371e5e64ee9e74e0add2a3e42d9ab/_stbt/transition.py),
[Playwright actionability/retry](https://github.com/microsoft/playwright/blob/f992162f04ae0b0b5a0f4b6114b894215be98995/packages/playwright-core/src/server/dom.ts).
The first source separates START_TIMEOUT/STABLE_TIMEOUT/COMPLETE, but a retry on
START_TIMEOUT must not be carried over to a non-idempotent effect without
reconciliation. The second repeats precondition checks with finite wait intervals;
visibility, enabled/stable and occlusion are separate gates. The intervals
0/20/100/100/500 ms are not universal for CV, and an internal API/DOM is not a new
Screph input backend. Our composition uses the existing run_verified_action and does not
copy external implementations.

## Manual pause in the local library

On temporary user intervention, keep the current session.
`actuator.wait_for_resume()` services the common pause between actions.
For work inside a single window, enable focus loss monitoring through
`actuator.enable_cursor_takeover(pause_on_focus_loss=True)`.

With the default `focus_resume_policy="auto"`, the input owner waits for five seconds
without user input and then runs the window activation that the program registered:

```python
from screph_input.input_devices import desktop
from screph_input.input_devices.emergency import input_safety_coordinator

target = desktop.window_identity(hwnd)  # None if the window no longer exists
if target is None:
    raise RuntimeError("The target window no longer exists")
input_safety_coordinator().pause.set_focus_sequence(activate, target=target)
```

The owner calls `activate(move, click, check)`. Use `move(point, validate)` and at most one
`click(point, validate)`; `validate` must raise an exception if the point no longer belongs
to the expected window. Remove the registration with `set_focus_sequence(None)`.

If another window is active after the quiet period and no activation is registered, the next
input call or `wait_for_resume()` raises `automation_runtime.InputTargetChanged`. Determine
the action again from a fresh frame. Inside `run_verified_action` this exception becomes the
`unknown` status. If the user must return the window manually, set
`focus_resume_policy="manual_return"` in the actuator configuration. After an interrupted
click or drag, first check the actual result. STOP cancels the wait.
