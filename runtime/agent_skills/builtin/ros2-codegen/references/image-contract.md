# Images and results

## Portable adapter

Copy `assets/ros_image.py.txt` as `ros_image.py` next to the ROS node code.
Importing it does not require `rclpy`, `sensor_msgs`, OpenCV or Screph. The calling program
passes the real message class. The external environment must contain NumPy.
`assets/COPYING.txt` applies to this original Screph source.

```python
from sensor_msgs.msg import Image
from .ros_image import decode_image, encode_image, place_mask_in_source

# For a saved BGR input; a GRAY input requires output_encoding="mono8".
pixels = decode_image(message, output_encoding="bgr8")
bundle = run(pixels)  # The supplied pipeline takes the full frame and applies the ROI itself.
port = bundle["ports"][output_key]  # A port of kind "mask" with state other than "absent".
height, width = bundle["source"]["shape"][:2]
full_mask = place_mask_in_source(port["value"], source_size=(width, height),
                                 roi_xywh=bundle["source"]["roi"])
output = encode_image(full_mask, encoding="mono8", header=message.header,
                      image_type=Image)
```

This is a fragment for the portable CV source export, not a complete node. The program
provides `message`, `run` and `output_key`, and checks the port before using its value.
For another kind of delivery take the mask, the ROI and the source size from its own contract.
Do not take the first mask port you find, and do not publish `None` as an empty mask.

| Function | Contract |
| --- | --- |
| `decode_image(message, output_encoding="bgr8", max_bytes=…)` | Accepts `bgr8`, `rgb8`, `mono8`; validates dimensions, `step`, exact buffer size and header; removes row padding; returns its own C-contiguous uint8 ndarray |
| `encode_image(pixels, encoding=…, header=…, image_type=…, max_bytes=…)` | Accepts only uint8 whose shape matches `encoding`; writes dense rows, a new copy of the header and its own bytes; does not change channel order |
| `place_mask_in_source(mask, source_size=(w,h), roi_xywh=(x,y,w,h), max_bytes=…)` | Accepts only uint8 H×W and an integer ROI inside the source with exactly the size of the mask; places the mask without resize; writes zeros outside the ROI |

All arguments after the first are keyword-only. Invalid data raises `ValueError`.

The default `max_bytes` is 64 MiB. It limits each input or output image separately, not the
total memory of the process. RGB↔BGR swaps channels; mono→color repeats the channel.
Color→mono is rejected: the selected project must define this operation explicitly.
This adapter does not support depth (`16UC1`, `32FC1`), Bayer, YUV, RGBA, generic `8UC*`
or compressed images. Do not guess the encoding from the number of channels.
For such a task choose a suitable external decoder or `cv_bridge` and
check encoding and units; do not cast depth to uint8.

The input buffer is bytes, bytearray or another contiguous single-byte buffer, such as
`array('B')` of a real ROS Image. Lists from JSON are not decoded.
`is_bigendian` must be 0 or 1; for the supported eight-bit channels byte
order does not change the values. The result is a copy, so it stays valid
when the input buffer is reused after the callback.

The header keeps `stamp.sec` and `stamp.nanosec` as integers and `frame_id` without substitution.
A zero stamp or an empty `frame_id` is not corrected; the node decides whether
its consumer accepts them. The header holds the acquisition time of the source
frame, not the time when CV finished. Measure latency with a monotonic clock:
ROS time may stop or jump backwards.

## Geometry and meaning of the result

Apply `place_mask_in_source` only to a mask that is known to have the size of the ROI
and was not resized or warped. Zeros outside the ROI mean that nothing was selected there;
that area was not processed. The consumer must know the ROI if it
needs to distinguish "not examined" from "no objects". Do not extend a quality
assessment of the mask to the whole frame. Labels, probabilities and depth are separate types;
the function does not threshold or scale values.

A mask of the full source size may keep the optical frame and stamp of the input image.
Do not publish a crop with the CameraInfo of the full source image. For
geometrically altered images update K, P, R, D, binning, ROI and
extrinsics together; copying the header does not make them consistent.

Contours in pixels are not a `vision_msgs/Detection2DArray`. Publish this
type only when a model or a given rule defines the bounding box, class and score.
Document whether box limits are inclusive and how xywh or xyxy becomes center and size. Apply
the ROI offset exactly once. Do not derive metres, depth, tf or pose from 2D coordinates.
For OCR, classification or measurements choose the consumer contract separately.

## Verification

Check a 2×2 color sample with different R, G and B values, rows with and without padding, mono,
changing the source buffer after decode, a negative stride on encode,
a wrong length, step, type or encoding, exceeding the limit, an ROI at the border and outside
the frame. In the target ROS environment also pass a real Image through serialization
and deserialization; a Python object with similar fields does not confirm ROS typesupport.

Contract sources:
[Image](https://docs.ros.org/en/jazzy/p/sensor_msgs/msg/Image.html),
[CameraInfo](https://docs.ros.org/en/jazzy/p/sensor_msgs/msg/CameraInfo.html),
[ROS time](https://design.ros2.org/articles/clock_and_time.html).
For another distribution check against the message types installed with it.
