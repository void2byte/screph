# Trajectory evaluation: time, frame and scale

This document supplements the [replay receipt](evaluation-receipt.md) and does not launch
a new backend. Saved replay cannot execute UAV visual odometry (VO): its registry does not
contain this provider. Evaluate the poses saved by the original owner run.

Before computing a metric, keep the frame convention, camera/body extrinsic, translation
units, quaternion order, timestamps and clock, calibration, reset segments and
independent ground truth. Do not compare a camera→origin matrix with a world→IMU one
without an explicit conversion. Screph VO stores the pose as
`current_camera_to_origin_camera`.

## Time association and coverage

Choose the maximum time difference and the source of the offset before evaluation. Keep the
matched indices, their |dt| and the unmatched counts of both sequences. Check
uniqueness: nearest-time matching by itself does not guarantee one-to-one pairs.
[evo 1.30.1 sync.py](https://github.com/MichaelGrupp/evo/blob/1.30.1/evo/core/sync.py)
applies the offset to the second sequence and chooses the nearest index for each
first timestamp, without removing an already chosen one. If the protocol requires
unique pairs, enforce this rule separately and keep the excluded cases.
Even a small `max_diff` does not turn receipt time into acquisition time.

Compute errors only where suitable truth exists, but show coverage over the
whole assigned interval. Do not interpolate truth through an unknown section, and do
not remove lost or reset frames from the common denominator. Evaluate drift after a
gap by separate segments; do not join a new origin to the old one.

## Alignment and metrics

[evo Metrics](https://github.com/MichaelGrupp/evo/wiki/Metrics)
distinguishes SE(3), Sim(3), scale-only and origin alignment. Fix the chosen
method and fitted scale, the set of points for alignment, the relation of the absolute
and relative pose errors (APE/RPE), delta and units, and preprocessing.

Sim(3) can remove a common scale error; its low score does not confirm that the original
result is metric. The current Screph VO accumulates separately normalized unit steps, so
even a common scale fit does not guarantee a physical meaning of the path. The local
quality check of VO measures only the rotation error of valid poses on synthetic data.

## Choosing real truth

[EuRoC](https://projects.asl.ethz.ch/datasets/euroc-mav/) provides stereo, IMU
and various reference systems. The authors note exposure differences and
limitations of truth synchronization and of laser tracking dynamics. Do not declare
every sample absolutely accurate by the name of the dataset.

[TUM VI](https://cvg.cit.tum.de/data/datasets/visual-inertial-dataset)
distinguishes room sequences with full trajectory truth from corridor, outdoors and other
routes with truth only in the initial and final sections. The published ground-truth pose
refers to the IMU frame. This is a candidate independent corpus, not an installed fixture.

Both descriptions were read on 2026-10-04. The specific files, the right to include them,
the sequence quality and their reading by the current replay are not qualified here.

Before adding data, choose the sequence, pin its version and checksums, check the rights
and known issues, and freeze the split and the owner import contract. Do not execute
download scripts from the pages. Local probes on synthetic frames or frames derived from
photographs do not replace this acceptance and give no right to onboard control.
