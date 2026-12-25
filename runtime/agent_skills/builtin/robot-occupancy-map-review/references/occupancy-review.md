# Occupancy grid: known, unknown and geometry

## Input

Use a frozen map grid with its metadata: source ID, artifact hash and size, timestamp and clock,
`frame_id`, transform snapshot, width/height, resolution in m/cell, origin x/y/yaw,
encoding and thresholds. Two maps can be compared only in a common frame, at comparable
times and in the same metric units; equal grid size does not prove that they cover the same space.

State the value convention explicitly. This recipe uses the Nav2-style percent
convention: `-1` is unknown, `0..100` is occupancy. `OccupancyGrid.msg` calls the
values application-dependent; the ROS message itself does not guarantee this scale.
A Nav2 costmap uint8 uses a different scale: do not turn its lethal, inflated and
no-information labels into percent by dividing by 255. A map image with YAML needs its own
mode, negate, thresholds and axis mapping; `cv2.imread` and a brightness threshold are not enough.

## Check recipe

1. Check that the number of cells is `width*height`, the resolution is finite and positive,
   and the origin is finite. For a declared percent grid reject float/bool and values outside
   `{-1,0..100}`. Extract the unknown mask before any cast to uint8, because the cast
   destroys `-1`. Count known and unknown cells separately.
2. The row-major index is `k=j*width+i`. The centre of a grid cell is
   `p_grid=[(i+.5)*resolution,(j+.5)*resolution]`, and
   `p_world=R(yaw)*p_grid+[origin_x,origin_y]`, yaw in radians.
   Row 0 has the lowest grid y, and `j` grows along grid +y. This matches the map +y axis
   only when yaw is 0. An image display with a top-left origin may require a flip
   along Y. Store the display transform explicitly; do not change the saved world origin.
3. When resampling, leave the raw grid unchanged and create a separate derivative.
   Nearest neighbour keeps the category of each sampled cell, including unknown,
   but downscaling may skip unknown cells between samples. Linear
   interpolation between unknown and free yields a category that does not exist.
4. For a conservative block review use only complete blocks with integer sides.
   If a block contains unknown, the output is unknown; otherwise it is the maximum occupancy.
   This is the chosen policy of an overview layer. It is neither Bayesian fusion nor planner cost.
   Save the block size, derived resolution and relation to the raw map.
   One occupied cell in a block does not give the occupancy probability of the whole
   coarse cell. Non-square blocks have two resolution components; do not export them
   into a format with a single resolution value.
5. When resolution or dimensions change, keep the physical extent and origin.
   Do not compare maps with incompatible frames or grids by pixel IoU. Compute unknown coverage
   and the occupied fraction of observed cells separately, and state the denominator of each.

[occupancy_math.py.txt](occupancy_math.py.txt) holds our own offline functions for checking
a grid, center-based nearest resize, conservative blocks and world centers.
They have no I/O, registration or side effects. This is example code, not a ready Ground API.

## Export and limits

Before a Nav2 export, `screen_selector/cv/ground_robotics/map_pointcloud_codecs.py` requires
`frame_id`, `resolution`, `origin` and `unknown_policy`. The policy must be
`preserve_unknown` or `unknown_is_unknown`. This guard checks metadata only: it does not
check cell values or that the resolution is finite and positive.

The export writes `map.yaml` and `map_sidecar.json`; it does not create or copy the map image.
The YAML names the image from the `image` field, or `map.pgm` if the field is missing.
Missing or zero `occupied_thresh` and `free_thresh` are written as 0.65 and 0.25.
`unknown_preserved: true` in the sidecar repeats the declared policy; it does not prove that
the image encoding keeps every unknown cell. Check the image, YAML and sidecar together.

The export manifest additionally requires `timestamp_policy` and `transform_ref` for metric
artifacts. If the occupancy artifact lacks them, the Nav2 export substitutes
`source_timestamp` and the transform tree of the run or the path
`calibration/transform_tree.json`. Passing the manifest check therefore does not prove that
the time and transform were recorded; check both in the source occupancy artifact.

Do not draw a metric conclusion or export the map if the source or digest is wrong, the frame
or encoding is unknown, TF is missing or stale, the scale does not match, or unknown is treated as free.
A free observed cell does not prove a safe passage: this check does not cover robot geometry,
localization, vertical geometry, latency or dynamic objects.

Independent oracle: `[[-1,0],[50,100]]` under 2× nearest upscaling must
repeat each category in a 2×2 block; a conservative review of the whole grid as one 2×2 block gives -1.
With resolution .5 m and origin (2,3,pi/2), the centre of cell (0,0) equals (1.75,3.25).
This is a synthetic map, not a recorded occupancy map or a navigation benchmark.

## Verified upstream boundaries

- [OccupancyGrid.msg, common_interfaces 5.3.0](https://github.com/ros2/common_interfaces/blob/5.3.0/nav_msgs/msg/OccupancyGrid.msg)
  sets row-major order, x first, but the values are application-dependent.
  [MapMetaData.msg of the same revision](https://github.com/ros2/common_interfaces/blob/5.3.0/nav_msgs/msg/MapMetaData.msg)
  sets resolution and origin; the origin is the pose of the lower-left corner of cell (0,0).
- [Nav2 1.1.20 map_io.cpp](https://github.com/ros-navigation/navigation2/blob/1.1.20/nav2_map_server/src/map_io.cpp):
  trinary mode uses `occ > occupied_thresh` for occupied and `occ < free_thresh` for free; the rest is
  unknown, including equality with a threshold. With `negate`, `occ` is `shade`, otherwise `1-shade`.
  Image rows are flipped along Y into the grid. Alpha is processed separately. Our example does not
  decode arbitrary map images and does not promise parity with this loader.
- [Nav2 1.1.20 StaticLayer::processMap](https://github.com/ros-navigation/navigation2/blob/1.1.20/nav2_costmap_2d/plugins/static_layer.cpp)
  uses the origin position x/y and resolution and copies values by index;
  it ignores the origin orientation. Our world-center oracle with yaw does not prove that
  this consumer will read a rotated map correctly. Before export either agree on an
  axis-aligned grid with explicit resampling, or refuse such a format.
  `interpretValue` separately applies `track_unknown_space`, `lethal_threshold`
  and the trinary policy, so costmap values are not equal to occupancy values.

The primary source was read, the Nav2 backend was not run. The formulas and NumPy example are
our own; upstream code is not included in the package.
