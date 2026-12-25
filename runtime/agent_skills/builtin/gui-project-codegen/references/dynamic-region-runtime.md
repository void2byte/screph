# Executing dependent annotation and the geometry cache

This is an instruction for the Code agent. The Canvas agent creates features, areas,
relations and describes dependent edges/indicators; Code implements their computation.
An association or an area membership by itself does not perform a resize.
Do not replace saved relations with a set of fixed coordinates from one frame.

## Turn the model into a computation

Read the exact IDs and roles of features/areas from the current Handoff. For each area,
determine the source of its edges, offsets and units, allowed transforms, repetition
rules and the handling of missing/ambiguous references. If the description does not
define a required dependency, clarify the model through the owner; do not invent project
fields and do not treat an object name as a hidden runtime API.

Use the existing CV bindings and the supplied `PROJECT_CV_RUNTIME.md`. Keep the shared
rules in one module that owns the geometry; readers of tables, scales and fields use its
result. Computation order: current references →
boundaries of dependent areas → current row/cell instances → values and state. Check
positive sizes, visibility and mapping. The boundaries of a full cell are defined by the
field, not by the bbox of the short text that was found.

## When a cache is allowed

Cache only confirmed structure: relative boundaries, relations, control features and the
rule version. Tie it to the source/session, the space geometry and the current revision
of the project/CV. Image size, HWND or window title on their own do not prove that it is
the same source. Without sufficient identity, perform a new detection.

Before use, confirm the current container and the structural references again. A proven
translation allows the previous relative geometry to be applied with a new origin.
Resize, a change of columns, reflow, scale/theme, a vanished reference, a new source or
ambiguity require repeated detection according to the contract. Discard the old geometry
before the repeated detection starts. If the detection fails, do not fall back to the
geometry of the previous frame. Partial
occlusion limits the available area and the permissible measurements; visibility of the
window title does not prove that the body is readable.

The geometry owner may run an optional full check while the program is idle, one check at
a time. The current action uses an immutable geometry snapshot; an update does not change it in the
middle of a read/click. Do not introduce a second background Capture or input loop for
the sake of checking the cache. The cache policy must not require the Canvas agent to do
any programming.

## Content is always a separate observation

Matching geometry does not imply the previous names, IDs, prices, distances, numbers,
fill level, selection or readiness. Read the required values from the current frame,
keeping its identity and status; computed rows are not part of the structure cache.
On scroll/sorting, search for the full key again: a row number is not an object ID.
Unknown, an empty field, a missing record, 0 and false are different things.
Do not correct unknown characters according to an expected name or an old value.

Before a permitted action, check the current target identity and geometry through the
existing check right before dispatch (`before_dispatch` in the local library). Similarity of references does not replace checking the row; new
geometry gives no new rights to input. Table state, field availability and a successful
application result have separate evidence.

## Verifying the implementation

Use a pair of frames with the same structure and different values: the structure may be
reused, the result must change. Check translation, a change of column width/order, long
text, variable-height rows, disappearance of a reference, overlay, source/session and
failure of repeated detection. For a scale, separately check a change of fill with the
same track and a change in the size of the track itself. Synthetic cases check
invariants; original frames check a specific profile. Neither of them by itself proves
that live input works.
