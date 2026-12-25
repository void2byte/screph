---
name: ros2-codegen
description: Create an external ROS 2 package from a saved Screph CV project or a selected model, connect images and results with ROS topics, check conversions and the transfer of the algorithm. Use when ROS is requested in the application program.
---

# Application program for ROS 2

Screph defines and verifies the visual processing. ROS connects the application program
with the rest of the system. Keep the program in its own ROS package in the permitted Code
workspace: create the package, or extend the one Screph has already generated there.
ROS dependencies belong to the target environment of the program.

1. Find out who receives the result and what they need from the CV processing or model:
   the input topic and message type, the output topic and its meaning, the ROS distribution,
   OS, Python and the launch method. Take this from the task and the workspace;
   ask for essential parameters that are missing. While waiting for the answer you may
   record the known parameters and prepare offline checks, but do not report
   the live connection as ready.
2. Read [delivery of CV and models](references/screph-delivery.md).
   Determine what was actually supplied: a generated ROS package, exact CV source,
   parameters for a new implementation or a model deployment. Each has its own contract.
3. Read [ROS package and verification](references/ros-package.md).
   Build a native ROS 2 node around the supplied processing with explicitly
   configured messages and QoS. Add an inter-process service only when
   the environments have to be separated.
4. For `sensor_msgs/msg/Image` read the
   [data contract](references/image-contract.md). Copy the portable source
   [ros_image.py.txt](assets/ros_image.py.txt) unchanged into the package of the
   application program as `ros_image.py`; a generated package already contains it.
   The source depends only on NumPy; the calling program passes the ROS message class.
   If this skill is open through `screph_skills`, read the text with `command=read`, the
   `skill_ref` of this skill and `relative_path`, then create the file with an ordinary
   Code tool. In an exported workspace the file lies next to this one.
   Reading a skill executes nothing.
5. Run the saved processing directly and through the image conversion on the same inputs
   and compare the results. Separately check the package in the target ROS environment:
   import, `colcon build`, `ros2 run`, QoS, the output message, errors and stopping.
   Report the actual result and the remaining limitations. Saving the project
   or reading this skill does not test ROS.

Choose the result by its meaning: image or mask, text, measurement,
classification or detections. Do not give a contour a class, confidence, 3D pose
or robot-frame coordinates that the verified result does not have.

The skill is available through the existing role and mode rules; the recommended
consumer is Code. It does not enable the deferred Ground Robotics mode, does not add
robot control and does not change the permissions of the current task. Do not import the Screph
GUI into a ROS node and do not rewrite immutable inputs to build the ROS package.
The adapter source is part of Screph and is licensed under AGPL-3.0-only. When you copy it,
keep its header and the [license text](assets/COPYING.txt).
