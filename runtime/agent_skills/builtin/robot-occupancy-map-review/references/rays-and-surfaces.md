# From depth to a map: boundaries of evidence

Each ray needs a valid measurement, its origin and end in one metric frame,
a timestamp and a transform revision. Between the origin and a confirmed hit, free
evidence may be accumulated according to the declared sensor model; the endpoint is occupied.
A missing return is not an infinite free ray. A processing range limit
does not create an obstacle at the cut and does not prove free space beyond it.

[OctoMap OccupancyOcTreeBase](https://octomap.github.io/octomap/doc/OccupancyOcTreeBase_8hxx_source.html)
separates free and occupied sets and applies the frame transform to the sensor origin together
with the cloud. This recipe takes only these check rules from OctoMap; the backend is not installed.

When the pose graph is corrected, do not add rays with new poses to a map that was built
with the old poses. Either the map owner rebuilds or reintegrates the map, or the
map revisions are explicitly marked incompatible. An RGB image cannot replace this step.

For a ground-plane review first check metres, gravity frame, coverage and
normals. The largest plane found by RANSAC may be a wall or table. In
[PCL 1.14.1 perpendicular-plane](https://github.com/PointCloudLibrary/pcl/blob/pcl-1.14.1/sample_consensus/include/pcl/sample_consensus/impl/sac_model_perpendicular_plane.hpp)
the angle check is enabled only when `eps_angle>0`. The class name itself does not prove
an active orientation constraint. Save the axis, permitted angle in radians,
distance threshold in metres, support and residual before you label a plane as the floor.

[grid_map 2.2.0 NormalVectorsFilter](https://github.com/ANYbotics/grid_map/blob/2.2.0/grid_map_filters/src/NormalVectorsFilter.cpp)
in the area branch estimates the normal by covariance; when the support is too small or degenerate,
it returns UnitZ. Without a validity flag or support count, such a normal does not prove a
horizontal surface. In a review, reject insufficient support and
show the cell as unknown. The slope of a normal alone does not show that the robot can traverse the surface.

A separate audit of [RTAB-Map OctoMap a4e7f13](https://github.com/introlab/rtabmap/blob/a4e7f13522722878dea3f07e8fd082291e72eb49/corelib/src/global_map/OctoMap.cpp)
showed that it computes the ray origin as translation+viewPoint and the endpoint with the full transform.
The data producer was not checked end to end, so the frame of viewPoint remains an open question;
this is not a proven upstream defect. Do not carry this formula into a Screph recipe.
Apply the same full rigid transform, rotation and translation, to both ends of the ray.
