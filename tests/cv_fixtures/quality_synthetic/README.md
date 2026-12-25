# Synthetic affine quality corpus

This directory is the checked-in source for the bounded Plan 40B
`dataset.synthetic.affine_sequences.v1` corpus.

- Owner: `owner.screen_selector.cv.quality.synthetic.v1`.
- Source: `source.synthetic.affine_sequences.v1`.
- Generator: `tests.cv_fixtures.affine_sequences.v1`.
- License: generated public test data,
  `license.synthetic.generated.public.v1`.
- Privacy: `public`; no captured media or user/project data is present.
- Annotation review: ground truth is generated from the exact transform
  recipe and recorded as `review.synthetic.affine.generated.v1`.

`manifest.json` is a content-addressed owner/source descriptor containing the
existing `CVQualityCorpusManifest`; `corpus.json` is the exact standalone
manifest consumed through the existing corpus reader seam. Every source and
ground-truth artifact is canonical JSON and is verified by SHA-256 before an
evaluator may run.

Current opt-in consumers live outside this corpus owner: Farneback AEE and UAV
stabilization corner-reprojection evaluators share one strict materialization
adapter and each keeps its own versioned evaluator/spec identity.

The seed set is split into two golden cases, two representative cases and two
holdout cases. Holdout membership is immutable for this dataset revision:
changing a seed, artifact, split, annotation or policy requires a new dataset
revision and new content refs. Holdout artifacts may be used for controlled
qualification only; they must not be used to tune an implementation.

This corpus supplies deterministic recipes and ground truth only. It does not
itself register an evaluator, assign a metric threshold, create a
qualification record, or promote a supported surface. Those remain explicit
Plan 40C–40E owner responsibilities.
