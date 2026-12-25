# Suitability of frames for planar markers

For a planar marker, sharpness of the frame is not enough. Also check the marker
itself: full outline, distinguishable corners and ID, size in pixels, saturation
around the corners and blur in the direction of motion. A sharp background does
not confirm the quality of a small target. Keep the source ROI and its mapping to
the full frame; the camera intrinsics must refer to the same pixel grid. Detector
confidence and pose residual are not a probability of success.

When you compare frames over time, keep both admissible planar-pose hypotheses,
the corner order and the scale. Do not smooth out a flip between the hypotheses
without checking the geometry. Choose keyframes also by difference of viewpoints
and by coverage, not only as the top N by Laplacian. `select_keyframes` performs
none of these checks. Describe them as an additional review; do not present them
as an automatic Screph operation.

[AprilTag pose 3.4.5-5](https://sources.debian.org/src/apriltag/3.4.5-5/apriltag_pose.c/)
shows the alternative hypothesis; [OpenCV PnP 4.10](https://docs.opencv.org/4.10.0/d5/d1f/calib3d_solvePnP.html)
defines the object→camera direction and the corner order for IPPE_SQUARE. A local
check of synthetic projections confirms only these conventions, not robustness in
flight.

[Shadow-ArUco v1](https://zenodo.org/records/10791293) covers changes of shadows and
light. Part of its annotation was obtained by ArUco with manual additions, so it
is not an independent reference for a metric trajectory.
[TopoTag](https://herohuyongtao.github.io/research/publications/topo-tag/)
separates jitter from laboratory pose accuracy: low jitter of a stationary camera
does not prove absence of bias. The data were not downloaded and are not included
in the package.
