# Code: replay check and a separate accuracy evaluation

Execute only the existing owner-published manifest through
`replay_project_cv_sequence`, as described in the [replay contract](replay-contract.md).
Knowledge of MCAP or rosbag does not provide a reader for these formats. Another
sequence requires a new publication. The saved effective order is final: do not sort
or thin it again. Each run starts with a fresh tracker state.

For comparison, keep:

- the original and new run IDs;
- the manifest, source, recipe and compiled-plan hashes;
- the implementation and dependency versions. The receipt does not contain them; read
  `recipe.implementation_provenance` in the manifest;
- the terminal status and all `coverage` counters.

`completed` without the needed observations is not a metric. The run issues record the
reasons separately:

- early end of input: `input_ended_early`;
- a frame that was not processed, for example `decode_failed`;
- a wrong timestamp order: `non_monotonic_timestamp`. A different source frame with the
  same timestamp also gets this code.

Cancellation is recorded as the run status `cancelled`. Do not replace any of these cases
with the previous result or zero speed. Cancellation does not roll back results that are
already written; apply the owner's current publication and Stop rules.

For an external recording, account for different clocks. The [MCAP spec](https://mcap.dev/spec)
distinguishes log time from publish time; acquisition time may be only in the payload.
Check the channel schema, the acquisition clock and the calibration and transform (TF)
snapshots. If something is missing, limit the conclusion to reproduction of pixels and
do not claim a metric trajectory. Do not derive time from the ordinal, file name or
playback speed.

To compare algorithms, use identical frozen pairs or windows and identical computation
limits. Declare the ground truth (GT) and units in advance. Report errors and coverage
separately. A cached result is admissible only when all input, recipe, implementation
and GT identities match. The approach "a result file exists, so take it" from
[EvalPlus main](https://github.com/evalplus/evalplus/blob/master/evalplus/evaluate.py)
is not sufficient for such a contract. The source was read, the framework was not run.

A local replay on synthetic frames checks order, isolation and integrity. Real accuracy
requires a separate annotated recording. Without a verified trajectory, do not report
absolute trajectory error (ATE) or speed in metres. Record delivery, launch, quality and
LLM effect with separate receipts. A successful replay does not give the program access
to hardware or control.
