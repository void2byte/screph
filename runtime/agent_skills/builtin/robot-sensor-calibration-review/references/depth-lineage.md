# Depth: units, invalid and reconstructed values

Before backprojection save the encoding, sensor depth scale, raw validity mask,
K/distortion, source/time and the chain of filters. The rule `raw * .001` is correct only
for specifically declared millimetres. Equal size of RGB and depth does not
prove alignment or synchronization; keep both acquisition stamps.

In [ROS image_pipeline 4.0.2 DepthTraits](https://github.com/ros-perception/image_pipeline/blob/4.0.2/depth_image_proc/include/depth_image_proc/depth_traits.hpp)
uint16 uses nonzero/mm, float uses finite/metres. This is not a universal
sensor protocol: float finite includes zero and negative numbers. Our
rectified-depth example additionally requires depth>0 and a declared scale.
Do not replace invalid depth with a point at the origin or the maximum ray range.

[RealSense 2.55.1 post-processing](https://github.com/realsenseai/librealsense/blob/v2.55.1/doc/post-processing-filters.md)
describes decimation with padding and updated intrinsics, spatial
and temporal hole filling. Temporal persistence uses past values.
Therefore store observed, invalid and imputed separately: a hole-filled value is not
a new sensor return. A temporal filter keeps state for each source; reset it explicitly
for a new source, a gap or a rewind. Do not mark map space as free from filled
values without separate qualification.

[DIODE devkit](https://github.com/diode-dataset/diode-devkit/blob/master/README.md)
explicitly provides a depth validity mask. [TransCG](https://graspnet.net/transcg)
distinguishes the original RGB-D and the refined GT depth of transparent objects. Do not
treat completed depth as a sensor measurement. These datasets are not shipped and were
not run; when testing on them, evaluate raw-valid and completed zones separately.

For a world ray transform **both** the start **and** the end with one frame contract:
`o_world=R_world_base@o_base+t_world_base`, likewise for the endpoint. Here `o_base` is the
camera offset in the base frame. Do not add it to the world translation without rotation.
A zero offset hides this error; the test case must contain a non-zero offset and yaw. Static extrinsic and
dynamic pose must refer to the moment of observation.
