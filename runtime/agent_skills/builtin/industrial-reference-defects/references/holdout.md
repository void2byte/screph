# Evaluating inspection on independent parts

To choose a threshold, first define the decision unit: a part, a weld section
or a frame. Frames of one part and neighbouring crops are not independent parts.
Save `part_id`, `lot_id`, camera/session, source hash and the split before tuning.
If the task is transfer to a new batch, hold whole batches out of tuning;
if only new parts of the same batch, explicitly narrow the conclusion. Do not replace an unknown
part/lot with the image name. Keep duplicates and related low/high-resolution frames
together. The holdout must not be used to choose the best threshold.

1. On the development set, choose preprocessing, ROI, reference, pixel threshold, minimum
   area and the rule for combining frames into a part decision. Freeze this recipe and its
   hash: hash the steps, parameters, ROI and golden content hash. The `recipe_hash` of a
   Screph run also covers `run_id` and the source reference, so it can differ between cases
   with one recipe. A run with only `reference_diff` has no `recipe_hash`.
2. On the holdout, execute exactly this recipe. Account for all assigned cases,
   including timeouts, invalid inputs and `unobservable`. Show coverage separately.
3. For a "reject/accept" decision, a defect is the positive class: TP — detected defect,
   FN — missed defect, FP — rejected good part, TN — accepted good part. False accept=FN/(TP+FN),
   false reject=FP/(TN+FP), when the denominator is non-zero. Unknown is not a TN.
4. For localization, additionally evaluate masks/boxes with independent ground truth (GT)
   and a one-to-one matching rule set in advance. An image-level TP does not confirm mask accuracy.
   Empty GT + detections → FP; GT + empty detections → FN; both empty can be a TN
   only with a valid observation and an explicitly annotated negative case.
5. AP/AUROC and the maximum F1 over all thresholds are characteristics of ranking/fitting.
   Accepting a fixed operating threshold requires a separate confusion matrix.
   A zero denominator means "undefined", not 100% or proven safety.

Real independent batches are not shipped here. The local synthetic cases
check only the bookkeeping of results; the accuracy of the inspection remains unknown.

## What was taken from primary sources

[LoHi-Weld eval.py](https://github.com/SylvioBlock/LoHi-Weld/blob/main/eval.py)
was read on 2026-10-04 from the mutable `main` branch. With empty predictions it exits
before the confusion matrix is updated; the update is also called only when labels are
present. So a good-looking plot is not enough to check negative cases.
The code was not executed and is not carried over; the current external version is not pinned.

[Anomalib 2.0 metrics](https://anomalib.readthedocs.io/en/v2.0.0/markdown/guides/reference/metrics/index.html)
distinguishes F1Max, adaptive and manual thresholds. The holdout rule above is the Screph
evaluation contract, not a statement about the behaviour of a particular Anomalib model.

[SYNOSIS metadata](https://fordatis.fraunhofer.de/handle/fordatis/420?locale=en&mode=full)
separates real and synthetic data. The presence of a real photo does not prove
independence of the split. MVTec AD and KolektorSDD2 are left as research
candidates; their data is not included in the product.
