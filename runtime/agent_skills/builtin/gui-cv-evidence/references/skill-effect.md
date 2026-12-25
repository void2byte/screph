# How to verify the benefit of an instruction

Before comparing, declare a specific task and the reference answer: box, text,
unique row key, state after an action or correctness of the generated program. Point-in-box,
recognition quality and completion of a user scenario are different metrics.

1. Record dataset/case IDs and bytes, the revision of the ground truth (GT), input
   conditions (only pixels or also the accessibility tree, AX),
   model/provider/version as actually reported, tools, settings/access policy,
   prompt and hashes of the skill resources read.
   If the provider does not disclose a revision, write unknown, do not guess the
   model.
2. Compare identical cases with and without the skill under identical limits of
   time, tokens, retries and identical access to tools. Do not select a new case by
   success. Alternate the order of conditions; each trial starts a fresh
   session/state.
3. Keep all assigned cases, raw outcomes, timeout/cancel/format/runtime errors,
   cases skipped for a predefined reason, coverage and cost. Do not pick the best
   of several answers in one condition only. Record every repetition as a separate
   attempt.
4. First show the paired cases: both succeed, win, regression, both fail;
   separately explain new false accepts. A small sample is exploratory evidence.
   Report an algorithm improvement on one synthetic case separately from the effect
   of the skill on the model.
5. Changing the skill based on these answers makes the set development. A closed
   holdout and a new comparison are needed before claiming an overall improvement.

[ScreenSpot-Pro evaluator dbe0011](https://github.com/likaixin2000/ScreenSpot-Pro-GUI-Grounding/blob/dbe00114bc53a32c61c1a267786da85967710da8/eval_screenspot_pro.py)
measures whether a point falls into a bbox; wrong_format stays in the denominator.
The name action_acc does not make it a test of a real click/postcondition. The
presence of a negative scorer does not prove the presence of negative cases in the
chosen dataset.

[AndroidControl 0159c5e](https://github.com/google-research/google-research/blob/0159c5e09c10917a962059be5493737cfd611d0f/android_control/README.md)
contains screenshots **and** accessibility trees; actions link adjacent
observations. Comparison with and without AX must be a separate condition.
The rights to its archives and images have not been verified; they are not included
in Screph.

[Inspect eval sets](https://inspect.aisi.org.uk/eval-sets.html) has a retry policy;
[EvalPlus evaluate.py](https://github.com/evalplus/evalplus/blob/master/evalplus/evaluate.py)
may read an existing result file before a new execution. For your own evaluation
store config/source/case/skill hashes together and reject a non-matching cache.
These external frameworks are not added and do not prove the effect of our skills.

For controlled augmentations keep the actually applied transforms and
parameters, not only the random seed: this mechanism is shown by
[Albumentations ReplayCompose](https://albumentations.ai/docs/examples/replay/).
Transform the GT geometry with the same mapping. Such derived images do not replace
frames with real lighting and blur. No new dependency is required for this.
