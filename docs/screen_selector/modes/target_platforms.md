# From an image to the target environment

Choose a mode and the submode you need. The "Computer vision" panel shows the current
target platform and the "Configure" button. The button opens the "Target platform" window.
There you choose a platform, describe your own one, prepare the result and open it
in Code. You can close the window and open it again without losing the draft; it closes
when you switch the mode or submode. The choice is saved with the project and passed
to Code.

1. Open an image or a frame, select the area you need and set up recognition.
2. Check the found objects, coordinates and units of measurement. A machine tool needs
   a dimensional reference and tool parameters; a robot also needs the camera position,
   the robot model and the work cell model.
3. Choose a platform. A platform from the list is saved as soon as you select it.
   If yours is not listed, choose "Custom platform…", fill in "Name" and "Format, version
   and requirements", then click "Save selection". Until you save it, "Prepare result"
   and "Open in Code" are unavailable.
4. Click "Prepare result". The next step depends on the mode: CNC opens the CNC Runtime
   launch window; welding asks where to create the folder for a new package; the other
   modes save the project together with the files for the chosen platform.
5. Click "Open in Code" to finish the program yourself or give the task to an agent.
   Screph saves the project first; in the welding submode it opens the prepared package.
   Opening alone does not send a model request and does not run the program.

## CNC

The default platform is LinuxCNC. For NcStudio (Weihong), the program writes a different
G-code dialect and checks it separately.

"Prepare result" opens the "CNC Runtime — Run and verify" window. Click "Open target",
then "Run". In CNC Runtime:

1. Click "Settings…". Connect a camera with its calibration profile, load the G-code
   toolpath, set the tool radius and heights, and set up recognition of workpieces
   and fixtures. A photo is only suitable for checking recognition: preparing G-code
   requires a camera or the built-in example.
2. On the "Transfer" tab of the same window, set "Receiver" to "Automatically prepare
   a file in a folder" and choose the folder.
3. Check the layout, select "Clamping and heights checked" and click "Apply".
   The G-code file and its receipt appear in the folder.

The receipt confirms only that the file was prepared. It does not confirm that
the controller loaded the file or that the machine processed the part. A custom platform
needs an adapter: the program does not prepare G-code for it and does not substitute
LinuxCNC. Before you change the platform or click "Open in Code", stop CNC Runtime
and close its launch window.

## Welding robots

Start with a visible straight gap between plates. Click "Capture frame", then "Find gap"
or "Add manually". Check the ends and direction of the line and click "Accept".
"Prepare result" needs at least one accepted line. It creates a new folder with data,
requirements and a README.

- ROS 2: a package that publishes the saved accepted lines in pixels. It lets you
  check the exchange with another node but does not plan robot motion.
- ABB RobotStudio / RAPID and FANUC ROBOGUIDE / WeldPRO: data and a task for
  developing an adapter in the chosen environment. The package has no ready RAPID, TP
  or LS programs.
- Custom platform: the same verified data set with your requirements.

After changing the frame, line or platform, prepare a new package: "Open in Code"
does not open an outdated one. The old export stays in its folder; your edits are not
overwritten. Motion will require calibration, the tool TCP, fixtures, process parameters
and a trajectory check in the chosen environment. The experimental method recognizes
a visible gap, not the quality of a finished weld.

## ROS 2 in other modes

UAV and Industrial without a submode use the ROS 2 export by default. In General, the default
is Screph CV / Python; select ROS 2 in the platform list.

The ROS 2 package is built from a saved executable processing result, so click
"Run and save" in the "Computer vision" panel first. If there are several results, Screph
asks which one to export. Without a saved result, "Prepare result" reports an error, and
"Open in Code" passes a task for developing the node instead of a ready node.
The ROS 2 SDK runs in a separate environment.

The ground robot catalog lists ROS 2 and ROS 2 / Nav2, but the mode itself is postponed
and cannot be selected. Choosing a platform does not create a map, localization
or navigation.
