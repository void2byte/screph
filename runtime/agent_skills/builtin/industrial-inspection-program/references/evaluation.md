# Code: fixed threshold and the full denominator

After receiving the recipe of the saved run, freeze its hash together with the manifest
of inputs, ground truth (GT) revision, preprocessing, reference and threshold. Split by physical parts (for
transfer between batches, by batches), not by frames. One object in all crops, viewpoints
and resolutions belongs to one split. A missing group id means the manifest is unfit for
a claim of an independent holdout.

First save the outcome of every assigned case, then aggregate. A failed run, NaN, timeout
and incomplete GT must remain in the report. In a binary defect-positive decision, do not
count unknown as "good". Show coverage and FP/FN counts together with the rates; a metric
without a denominator is null. AP, the detector's confidence cutoff and IoU matching are
different parameters.

[evaluation.py.txt](evaluation.py.txt) is an original executable offline example of
accounting for image/part-level decisions, not a new Screph API and not a scorer for
boxes/masks. `fixed_threshold_report` takes one row `(case_id, truth_defective, score)`
per decision unit after the declared aggregation:

- A higher score must mean higher confidence in a defect. `score >= threshold` counts as
  a defect; the threshold is set before the call.
- `score=None` means not observed and is counted in `unobserved`. Pass `None` for a failed
  run, a timeout or a NaN score and save the reason separately: the function rejects a
  non-finite score with `ValueError`.
- `truth_defective=None` means GT without a label. The case is counted in `unknown_truth`
  even if it has a score.
- `false_accept` is FN/(TP+FN), the share of defective units accepted as good.
  `false_reject` is FP/(TN+FP). `coverage` is the share of assigned cases that have both
  a label and a score.

`assert_disjoint` checks explicit group IDs and content hashes, but does not guess
unknown links between two different photographs of one part.

Sources of the mechanism: [LoHi-Weld eval.py](https://github.com/SylvioBlock/LoHi-Weld/blob/main/eval.py)
(main read 2026-10-04: empty cases bypass part of the confusion update) and
[Anomalib 2.0 metrics](https://anomalib.readthedocs.io/en/v2.0.0/markdown/guides/reference/metrics/index.html)
(maximum F1 and fixed threshold differ). No third-party code or weights are included.

The local boundary cases check only this example. They do not confirm dataset accuracy,
operation on a real line or Code Handoff. The evaluation result does not change
`industrial_workflow_status()` or equipment readiness.
