---
name: robot-occupancy-map-review
description: "Analyse a recorded occupancy grid: unknown values, resolution and origin, row-major coordinates, categories under resampling and the limits of conclusions about the map."
---

# Occupancy map check

Read the [map recipe](references/occupancy-review.md) first. The exact mathematics is in the
[offline example](references/occupancy_math.py.txt). The example is source text;
reading it does not start a plugin, map update or navigation.

If the map is built from depth or a point cloud, also read
[rays, surfaces and map revisions](references/rays-and-surfaces.md).

Before comparing maps, record the map and source digests, frame, timestamp with its clock,
transform, resolution, origin with yaw, and encoding. Do not turn unknown into free space.
Occupancy percent, a costmap byte and a grayscale map image are different encodings;
interpret each by its own rules.

Ground Robotics remains `deferred`, `selectable=false`, `workflow_ready=false`;
`GroundRoboticsExecutionBackend` is only a Protocol. Use this skill as knowledge for
offline analysis in General; it does not open the Ground Robotics mode. It does not
establish traversability or footprint clearance, plan a route or issue robot commands.
