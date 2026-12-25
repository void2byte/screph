---
name: gui-runtime-state-machine
description: Design bounded GUI state machines with one-shot dispatch, fresh postconditions, cancellation and reconciliation of an unknown outcome.
---

# Reliable transitions and postconditions

1. For a new transition, define the state, the current target, the conditions before the action, the observable result and the waiting period. When porting, keep the program's algorithm.
2. Read [transitions and reconciliation](references/transitions.md). Distinguish the start of a change, the stability of a region and the application result.
3. For frames over time, read [freshness and an example](references/fresh-observation.md). Action selection, repeats, progress and result verification stay in the program.
4. In local code, use `run_verified_action` with the program's functions where needed. With a window port, verify the result on a frame captured after `receipt.boundary_ns`; if the outcome is unknown, request the same receipt by ID. Do not require steps to be registered in Runtime.
5. Test a delayed result, a stop and an unknown outcome. While the outcome is unknown, do not repeat the action.

Use the resources of the current Code scope and the selected owner environment; preparing
code does not grant new permission to launch or to send input. External algorithm sources
do not replace the supplied API contract.

## Long-running scripts and notifications

Keep three limits separate: the deadline of a specific operation, the warning about lack
of progress and an explicitly requested test duration. For a permanent script, do not add
an overall lifetime by default. Do not count a manual pause against the program's active
timers. The `timeout` of `run_verified_action` keeps running during a pause, so after a
pause observe the result again before you treat `unconfirmed` as a failure.

After a recoverable missed observation, show a notification and continue with the next
frame or observation attempt. STOP, a wrong input owner, a broken contract and an unknown
irreversible effect still stop execution; the notification explains the reason.

Combine repeating notifications by a stable key, show a counter and limit the sound
separately. In Qt, call `ui_common.notifications.counted` in the GUI thread. The program
counts the occurrences, passes them as `count` and decides when to pass `sound=True`. The
window does not take focus. If it can cover the automated window, also pass
`input_transparent=True`; otherwise it can intercept clicks.

Keep notification delivery separate from input: a notification failure must not terminate
the process. The program's own logic decides whether to continue; a blanket
`except: continue` does not replace recovery. Check the notifications in a live run of the
program itself.
