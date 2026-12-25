# Choosing a scenario and verifying the result

The **Plane and sensors** tab of the **Camera calibration** window has separate pages
for each spatial task. **Camera system**, **Robot and camera** and **Camera and IMU**
import CSV files, save CSV templates and ask for units and, where needed, transform
directions. In an ordinary user scenario prefer these pages to writing JSON by hand;
**Detailed JSON controls** remains for full control.

A camera system links exact versions of the optics. Robot and camera poses are matched
by `sample_id`. The IMU page keeps the clocks, the units and the external origin of the
Kalibr result. The agent tools do not choose an external executable and do not install
a solver.

## Task families

| Task | Required data and essential check |
| --- | --- |
| Mono intrinsics | Unchanged optics/geometry, known target shape, varied positions, edges/tilts; K/D and image size |
| Fisheye | A separate supported model and radial coverage; Brown coefficients are not interchangeable with fisheye |
| Planar measurements | Known real dimensions and working plane, distortion correction; verify with an independent dimensional reference in the working area |
| Target pose | Known K/D and target geometry; axis system, direction of the transform, possible ambiguity of planar PnP |
| Stereo | Correspondences of one target in two cameras, intrinsics of each, synchronization/static scene, camera order; epipolar errors and independent depth |
| Several cameras | A connected graph of joint observations and a single reference frame; check weak links and loop consistency |
| Hand-eye | Unambiguous eye-in-hand/eye-to-hand, robot poses and time correspondence to frames, varied rotations; check of independent poses and transform direction |
| Camera–IMU | IMU timestamps/clock/units, excitation and intrinsics, the convention for time offset and transform; separate backend qualification |
| Rolling shutter | Readout time/direction, motion and a supported model; an ordinary global-shutter solve does not correct these effects |
| Telecentric optics | Check the model/limitations; a fixed planar scale may be useful, but does not prove a full pinhole calibration |

The square size sets the scale of translations/baseline/metric results.
In a standard mono pinhole calibration an unknown common scale unit
of the target does not prevent obtaining intrinsics in pixels: an explicitly
dimensionless draft is allowed if the backend supports it, with a ban on claiming
physical distances. This avoids blocking image correction with a question about
millimeters. A wrong ratio of side lengths or a non-flat target already distorts
the geometry.

Robot motion, changing a device, installing a backend and writing to its
memory do not follow from a request to explain calibration. Use the actual
application contract and the active rights when such actions are part of the task.

## Evidence

Record the source images/frame links and their correction state, the
configuration of the physical target, the detector parameters and version, the
correspondences, the set of exclusions, the model/flags, the backend version, the
result and the reasons for failure. A preliminary solve during shooting does not
replace the final frozen run.

Check:

- whether there are enough independent positions for the estimated parameters;
- coverage of the working area, especially edges, tilts and scales;
- finiteness/reasonableness of parameters and projection, valid domain;
- aggregate/per-view/per-region residuals with the metric defined;
- independent frames with frozen intrinsics; the pose of a new target may be
  estimated anew, while preserving the meaning of this check;
- for mm/depth/robot tasks, an independent physical reference/pose and the tolerance
  of the specific task, not only the reprojection error;
- exact correspondence to the current camera, lens and image geometry.

Adjacent frames of one still pose are not independent trials.
A new model/exclusion after viewing the holdout makes these frames development
data. Set aside a new check set, and keep the old one with an honest status.

## Diagnostics from observations

| Observation | What to check next; this is a hypothesis, not a diagnosis from text |
| --- | --- |
| Error concentrates at the edge | Edge coverage, detection accuracy, lens type/model and invertibility region |
| fx/fy change strongly when one frame is removed | Pose diversity, parameter correlation, wrong correspondences, excess degrees of freedom |
| Good RMS, bad mm | Target scale/flatness, measured height above the plane, independent standard, source drift |
| Error after a resolution change | Sensor mode/crop/binning/ISP, exact coordinate transformation; do not scale K blindly |
| Stereo works up close, poorly at a distance | Time synchronization, baseline/camera order, distance coverage, depth uncertainty model |
| Hand-eye is unstable | Axis systems/units/directions, rotation diversity, robot poses and synchronization |

## Application

Store an immutable version of the profile with model_id and named coefficients.
A derived K for crop/resize is allowed only with a known transformation,
a consistent system of pixel centers and no unsupported sensor changes.
For rotation/mirroring use an explicit owner contract, not a universal
multiplication of K by an arbitrary matrix.

Raw, undistorted and rectified are different spaces. A lens remap is nonlinear;
do not pass it off as a homography ROI. Do not apply D again to an already corrected
frame. An unknown correction stays unknown until checked.
The profile, the exported file and the assignment to the active source are confirmed
by separate receipts. A "latest version" link does not reproduce an old run.
