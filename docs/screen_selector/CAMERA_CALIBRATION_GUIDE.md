# Camera calibration

Calibration corrects the geometric distortion of a lens and prepares the camera
for computer vision. The same window has separate tasks for measurements on a
plane, a stereo pair, a camera rig, a robot and an IMU.

## Opening

In "Capture → Source", select a camera, stream or file and click
"Camera calibration…". The image inspector has the same button if the image came
from a camera, a stream, a video or a set of shots in Capture. In visual
odometry and in the UAV workspace, click "Configure camera calibration…": the
same window opens for the selected material. The module is available in the modes
"General", "Industrial computer vision" and "Autonomous unmanned vehicles" (UAV).
In "GUI automation" its elements are hidden; the saved project profiles remain in
place.

The hint above the tabs shows the next step. The commands are on five tabs:

- "1. Target and frames": target, shots, computation and model comparison;
- "2. Validation and profile": result, validation, profile and recipe;
- "Library": project profiles, import, export and assignment to a source;
- "Plane and sensors": plane, stereo pair, camera rig, robot and IMU;
- "Assistant": camera data sheets and the chat.

"Detailed controls" shows all parameters and lets you change frame roles. It also
shows "Compare models" and "Parameter stability". The result and the set are
shared by the simple and detailed views. The level of detail and the width of the
frame list are remembered on this computer. When there is little room, for example
next to the open assistant, the list and the view are placed one below the other.

Closing the window keeps the draft until you exit the program. To continue after a
restart, click "Save dataset…": the set is saved as a ZIP. Add profiles to the
project library and then save the project itself.
After a ZIP is opened, live collection is disabled: a saved set does not confirm
that the currently connected camera is the same one. For new live collection,
create a new set. Shots from the same camera can be added from files after
checking the conditions.

## First calibration

1. Name the camera and the lens. Select the standard lens model (Brown) or fisheye.
2. Select a chessboard, ChArUco or a circle grid. For a chessboard you specify
   the inner corners, for ChArUco the squares, for circles the centers.
   To print from SVG or PDF and to set the size in millimeters, turn on
   "Detailed controls" and "Target spacing measured (mm)", then enter the square
   side or the grid spacing.
   "Create target…" saves a PNG/SVG/PDF for printing or a JSON definition.
   "Target definition…" loads a PNG, SVG or JSON saved by this command into an
   empty set. A PDF cannot be loaded back, so save the JSON as well.
   Print at 100%, without fitting; check the ruler and measure the element size.
   If it differs, correct the value before adding shots: the target of a set that
   already has frames cannot be changed.
3. Fix the resolution, focus and zoom. Turn off lens correction in the driver.
   Turn on the confirmation "One camera and lens · no correction · same focus,
   zoom, and resolution": shots cannot be added without it.
4. Add shots from files, or start a camera or stream in Capture and turn on
   "Automatic collection".
   Move the flat target around the frame, change the distance and tilt.
   Hold the target briefly at each view: the sharpest of three fresh stable frames
   is selected. The hint tells you what is missing.
   Automatic stop takes into account variety and stabilization of the estimate.
   After 600 attempts the collection stops with an explanation. A set holds up to
   200 frames. Skipped frames of the set and their reasons remain in the table;
   unsuitable attempts of automatic collection are not added to it.
   "Cancel" stops the work and keeps the accepted frames.
5. Collect at least 8 frames with the "Calibration" role and 3 with the
   "Validation" role. The program assigns the roles and shows them in the table.
   In detailed mode you can change them and include frames skipped as blurry or
   similar.
6. Click "Calculate". Compare the calibration error with the error on the held-out
   frames and read the warnings. A small RMS does not prove the accuracy of
   measuring a part in millimeters.
7. Click "Add to project library", then save the project and the set.
   "Correct photo…" shows the result on a shot; "Save image…" saves it as a PNG.

After changing the camera, lens, focus, zoom, sensor mode or unknown processing,
check again whether the profile is applicable. The image size by itself does not
confirm that the camera matches.

For a ready recording, open the video or the folder of shots in Capture, confirm
the shooting conditions and click "Timeline frames…". Set the first frame, the last
frame and the step; up to 200 frames can be selected. The program fixes the
selected files and times, then finds the target in a separate process. For a
series you have just recorded, first export the Capture frames to a folder and open
it as a file source, then select the range for calibration.

## How to read quality

The result shows the calibration and the held-out validation separately. RMS
describes the root mean square error; p95 helps to see the tail of errors, and the
maximum shows a single problem corner. The coverage map shows where points were
actually observed, and the error map shows how they agree with the model.
Click a frame on the chart: its image opens with error arrows magnified ×20. An
outlier should first be examined, not deleted automatically.

Detailed controls give you the frame table, the conditional uncertainty and
"Parameter stability". The latter repeats the computation without several groups
of frames and shows how the result depends on the data. It does not replace new
shooting. The conditional uncertainty depends on the accuracy of the target and
the noise model; a small number does not guarantee the physical accuracy of the
camera.

After "Correct photo…", the list above the image selects the source shot, the
corrected shot or a comparison: the corrected half is on the left, the source half
on the right. Zoom and pan are shared. "Boundaries" shades the pixels that do not
have complete data in the source shot.

## Library and use

Select an exact profile version. Fill in a clear camera identifier and the state
of the optics, check the shown source, turn on the confirmation and click
"Assign to source". Changing the version does not switch old recipes
automatically. The library moves with the project. After each new start of the
camera or stream, confirm the assignment again: the program has no reliable
hardware identifier of the camera.

"Import external…" loads OpenCV/ROS/Kalibr/Caliscope/mrcal parameters.
The dialect is selected explicitly; an unsupported model gives an error.
An external profile remains unverified until an independent check.
"Export optics…" writes only the camera parameters: the image size, the matrix and
the distortion. The quality report and the exact profile version are not
transferred. If the format cannot represent the model, export gives an error.
To transfer the whole profile, use "Export profile…".

For a CV workflow, save "Recipe for program…": it is also copied to the
clipboard. Add the "Lens correction" operation and paste the recipe into
"Exact calibration recipe". The recipe fixes the profile and the geometry. If the
profile is assigned to the current source, the recipe also fixes the source.
It works only with the OpenCV version with which it was saved. Correcting already
corrected pixels again is blocked.

For visual odometry or UAV, first open calibration from the selected task. In the
library, assign the profile to this source, then click "To visual odometry" or
"To UAV". For visual odometry, the Canvas must show a source frame of the same
sequence.

## Comparison and revalidation

"Compare models" shows the results of Brown and fisheye on the same set.
Frames that took part in the choice stop being an independent validation.
Select a model and shoot new validation views. Manually locked parameters are
kept; the assistant does not change them. In detailed mode the
list of locks is visible. Select a parameter and click "Unlock" to allow new
suggestions from the assistant. The current value does not change;
the decision to apply the suggested setting remains yours.

The results of comparison and revalidation are shown as plain text with errors in
pixels; switching the level of detail or the language does not delete this report.

To check a finished profile, select it in the library or open a JSON. In the set,
specify the target you are shooting and confirm the conditions,
then add at least three new frames. The profile under validation is saved when
shots are added; its name and exact version are visible in the result section.
Click "Validate with new frames". K and D remain fixed;
the reprojection error of the new observations is computed. Known repeated
observations are not included in the new validation. "Save validation report…"
saves a JSON with an exact reference to the profile and the frame errors.
Physical dimensions are checked separately.

## Plane and spatial tasks

Profiles for the stereo pair, the camera rig and the IMU are selected from the
project library, so add them there first.

- **Plane.** Open a shot and mark the origin and known points on the +X and +Y
  axes, then add correspondences and independent control points. At least four
  reference points and three control points are needed. Coordinates can also be
  entered as a table, in millimeters. Set the name of the coordinate system,
  the permissible height and error. After the computation, check one more known
  dimension. Measurement is available only after the control points pass the
  check; outside the verified area or height it is blocked.
- **Stereo pair.** In "Plane and sensors → Stereo pairs from folders", select the
  profiles of both cameras and two folders with identical names of paired files,
  then click "Match files by name". From 8 to 100 pairs are accepted. Assign at
  least six pairs for calculation and two for independent validation.
  - If the target is stationary, confirm that it and both cameras are motionless
    between the two exposures of each pair, and describe how they are fixed.
  - If the target is moving, select the exposure time mode, match the folders,
    save the CSV template and fill in the times for the shown pair IDs.
    Specify the common clock, units and permissible offset; select the CSV and
    repeat the matching. The computation is unavailable until the times are
    checked.

  After the computation, enter a pair ID and click "Show pair rectification".
  Check the row alignment and the common image area; depth requires a separate
  correspondence search.
- **Camera rig.** Add exact profiles of 2–12 cameras, select the reference camera
  and load a CSV of joint observations. The wizard finds the target in the raw
  images, checks the connections between cameras and the computation/control
  split. A disconnected or degenerate system requires additional joint views.
- **Camera and robot.** Select a camera on the gripper, a camera outside the robot
  or the link between the robot and the world coordinate system. Load two CSV
  files of poses linked by sample_id. Explicitly select the
  directions of the transformations, units and clock. After the computation,
  check independent poses and closure errors. The computation does not move the
  robot.
- **Camera and IMU.** Step by step, load the frame and IMU CSV files, set the
  units, timestamps and noise parameters. Prepare a package, run an already
  configured external Kalibr, import the result and check it on an independent
  dynamic set. The toolchain is installed separately; a static shot is not enough
  for temporal calibration.

"Add geometry to project" saves the current result to the library together with
its validation status. Then save the project.
After opening the project, select the result in "Project spatial results" on the
"Library" tab: the report and measurements are available without the source files;
a new alignment of stereo pair pixels again needs the corresponding set of shots.

## Assistant

On the "Assistant" tab you can describe a camera, find a public data sheet
and read a selected document. To talk, click "Open assistant"
or turn on "Assistant nearby". It is one and the same chat; "Separate window"
moves it out of the side area. Opening it does not send a request to
the model. A photo of the body, a label or a page of parameters is added
explicitly and passed to the selected model under the general rules of consent for
images.

The assistant explains limitations, suggests settings and calls operations of this
window that are also available manually. Only you can start external Kalibr.
The assistant distinguishes manufacturer
information, observations, estimates and measured values. A confirmed link to a
document does not mean that exactly your camera variant or the installed lens has
been found. MTF/FOV parameters do not replace calibration shots. No network or LLM
is required for local computation, automatic selection and manual work.
