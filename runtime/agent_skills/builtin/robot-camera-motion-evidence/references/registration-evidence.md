# Geometric registration: what a small error means

For any registration, save the transform direction, source and target identities,
units, correspondence threshold, number of source points, accepted correspondences,
ROI coverage and residual. An empty correspondence set is not a perfect match.

[Open3D 0.19 Registration.cpp](https://github.com/isl-org/Open3D/blob/v0.19.0/cpp/open3d/pipelines/registration/Registration.cpp)
returns `fitness=0` and `inlier_rmse=0` for an empty correspondence set, so read the
RMSE only together with the number of correspondences. In this version fitness is
divided by the number of **source** points, although the tutorial text mentions target.
In a report, give the definition used by the code of the installed version.
Do not compare fitness across different voxel size, downsampling or threshold
without stating these conditions. ICP is local and depends on initialization.

On a flat surface, a point-to-plane residual barely constrains motion along that surface.
A large number of correspondences on a single wall does not prove all 6 DoF. Such a
conclusion needs structures with different orientations, separated in space, and an
independent reference pose. These rules help to review evidence from other tools:
Screph has no ICP or SLAM backend.

[ORB-SLAM3 rgbd_tum](https://github.com/UZ-SLAMLab/ORB_SLAM3/blob/master/Examples/RGB-D/rgbd_tum.cc)
reads an association file and feeds RGB-D pairs into a tracker. The example does not
measure physical camera synchronization: whoever prepares the data must check the pairs
and timestamp differences. Its code is not copied into Screph. The result of 2D LK
remains in pixels even when it is compared with a SLAM result.
