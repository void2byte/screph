# Planar marker: pose and ambiguity

Apply this recipe to a recorded frame with known intrinsics/distortion, physical
size of the marker and correspondences of its corners. It supports evidence analysis and
does not register a PnP backend. Check the available owner/runtime before proposing a run.

1. Record the detector family/dictionary/ID, corner order, frame digest,
   K/distortion revision, the real side length and unit. Do not sort corners
   by the current screen x/y: this destroys the correspondence when the marker is rotated.
2. For IPPE_SQUARE the object points are: (-L/2,+L/2,0), (+L/2,+L/2,0),
   (+L/2,-L/2,0), (-L/2,-L/2,0). The image points go in the same order.
   Do not apply the square solver to an arbitrary quadrilateral in 3D.
3. `solvePnPGeneric(..., flags=SOLVEPNP_IPPE_SQUARE)` preserves several solutions.
   For each, save R, t and error; check finite values, a proper rotation and
   positive depth of all corners. The formula `p_camera=R*p_marker+t` defines
   the direction; the camera origin in the marker frame equals `-R.T@t`.
4. A small projection error does not remove a competing hypothesis. Do not choose
   a pose merely because it is first. If the errors are comparable relative to the
   corner noise, report the pose as ambiguous; this differs from a missing detector result.
   Tune the numeric separation threshold on independent poses, do not invent a
   universal ratio. An external temporal/inertial check must have
   its own clocks, extrinsics and uncertainty; a previous erroneous pose is not an oracle.
5. Check crop/resize K, distortion and units separately. Metre object points
   give t in metres; multiplying L by 1000 multiplies t by 1000 and leaves the image
   residual unchanged. If L is not confirmed, do not claim metric scale for the pose.

Primary sources: [OpenCV 4.10 PnP](https://docs.opencv.org/4.10.0/d5/d1f/calib3d_solvePnP.html)
and [AprilTag 3.4.5-5 pose](https://sources.debian.org/src/apriltag/3.4.5-5/apriltag_pose.c/).
AprilTag orthogonal iteration returns two hypotheses, the second may be absent;
the convenience wrapper chooses the smaller error. This is not an automatic ambiguity gate.
The AprilTag object-space error and the OpenCV pixel error cannot be compared numerically.

Executed locally with OpenCV 4.9: analytic projections of a square L=.2 m,
K=(fx=fy=800,cx=320,cy=240), Rx(.3), t=(.05,-.03,2). Two hypotheses were obtained,
RMS about 2e-14 and .798 px, t error <1e-12 m; the scale ×1000 was checked.
This is a check of solver conventions on synthetic input, not a real pose benchmark.
