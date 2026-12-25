# Heuristics and manual control

These are rules of choice when the corresponding tools are present. They do not
state that all the listed functions are already implemented in the application.
Numerical thresholds are defined by the verified backend/task profile; do not invent
universal thresholds for sharpness, RMS, number of frames or confidence percentages.

In the current Screph, auto-collection waits for three distinct frames of a stable
pose, takes the sharpest one and pauses for a second. Preliminary calculations use
only training frames. Collection stops by itself when there are enough varied frames
and the preliminary parameters no longer change; it also stops after 600 attempts or
200 frames in the set. None of these stops confirms quality.

The report contains RMS/median/p95/max, the observed residual vectors and separate
maps of error and coverage. **Detailed controls** adds the table of frames, two more
maps and the **Parameter stability** button. Only the operator can start this
calculation. It runs up to six recalculations, each without a part of the training
frames. This shows sensitivity to the given set, not repeatability of a new physical
session. The conditional error map accounts for random corner noise and fitted poses
under fixed model assumptions. It does not include systematic errors and does not
confirm quality outside the observed region.

## General principle

The quick and the detailed path use one session, data and quality criteria.
Switching the view preserves the work. For an automatic field show the value and its
basis; the operator can change, lock and release it. In Screph the lens model, target,
camera name and sharpness threshold are locked as soon as the operator edits them.
**Unlock** removes only the selected lock and keeps the current value.
Do not require confirmation of every safe recommendation. Ask for a necessary
clarification at the first action that depends on it, in one block.

| Decision | Reasonable automatic behavior | Control and limit |
| --- | --- | --- |
| Task | Suggest the task of the calling consumer | Show the goal; ask if "calibration" may mean mm, intrinsics or pose |
| Ready-made profile | Find an exact match of optics and geometry | Show the candidate and the reasons for compatibility; assignment per the owner's policy |
| Target configuration | Read own manifest/codes; recognize supported patterns | The number of squares differs from the number of inner corners; do not keep silent about ambiguity |
| Target size | Take a previously verified size for the same physical target | For metric results a new printout requires measurement; for mono intrinsics a conditional scale is allowed |
| Model | Start with a simple supported model, suggest fisheye for the corresponding optics | Do not choose between Brown/fisheye by the name "wide" alone; independent check and manual lock |
| Frame | Auto-capture the best sharp frame after a short stable pose | Manual capture and pause are available; a manual frame does not bypass correctness requirements |
| Duplicates | Skip nearly the same pose/scale/position | Count of skips and the reason; do not delete accepted originals |
| Next pose | Close an observable gap: edge, tilt, scale | One achievable hint and overlay; hold it until the state changes significantly |
| Outliers | Suggest a reversible exclusion with a new revision of the recipe | Check for loss of coverage/solvability; list of exclusions, restore and comparison |
| Sufficiency | Allow a trial solve based on solvability and diversity | Saturation of the metric suggests verification or diagnostics; it does not prove correctness |
| Completion | After successful criteria suggest moving on to independent verification | Do not announce "accuracy reached" based on the number of frames; keep manual collection |
| Rerun | Reuse matching detections and the unchanged dataset | The cache is tied to exact inputs/versions; changing a parameter invalidates what depends on it |

## Frequency and cost of hints

Auto-capture after a still pose applies to static observations of a
target. For camera–IMU select informative dynamic segments with correct
timestamps/units/excitation. Do not discard necessary motion with a
static filter and do not treat a pause as a quality criterion of the whole recording.

Coverage, sharpness, detection and novelty are computed locally. The LLM is called
for explanation/ambiguity/plan and at the user's request, not for every
frame. The hint changes when the state changes significantly; do not voice
five defects at once. Priority: make the observation valid → add the
missing geometry → verify on independent data.

A given task of reducing actions allows automatic selection and
limited repeated calculations when this is permitted by the tool and the request.
Before starting, state the time/attempt limit; Stop is available. If there is no
improvement, explain a possible cause instead of endless trial and error.

## Model and selection

A lower training RMS does not justify additional degrees of freedom.
Compare parameter stability, coverage, projection behavior in the region in
use and independent validation. Check for non-injective/non-monotonic
distortion; meaningless geometry does not pass on a single average number.
If rational/thin-prism/telecentric/rolling-shutter/omni models are needed,
check that the solver, format and consumer support them before suggesting.

Bootstrap/recalculation on subsets shows robustness to sampling, but does not
remove the systematic error of a bad target or a wrong model.
Automatic model search uses development data. The final check is held
out; one must not select the model on it and claim independence at the same time.

## Expert path

Make it possible to choose the model and the fixed parameters, detector
settings, selection thresholds, included frames, coverage map, per-frame residuals,
spatial residual vectors, derived profiles, raw/rectified preview
and the region of admissible use. A comparison of two recipes fixes one
source dataset and shows the differences in included observations/parameters.
The independent check is the same for the comparison; using it for the choice
turns it into development data and requires a new final check.

A manual override of a parameter stays visible. If it makes the problem
unsolvable, explain the reason, do not replace the value automatically.
The error summary, the residual vectors and the error and coverage maps are visible on
the simple path too; the chat is not the only way to find the reasons for a decision.
