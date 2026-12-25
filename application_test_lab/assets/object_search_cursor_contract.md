## Live image and cursor check

After the three file cases, search one additional image captured from the live
test window. Use the same detector and configured CV modules; do not reuse a
previous detection. The host creates `cursor-plan.json` before execution. It
contains only the window identity and input choice, never the object's location.

The Test Lab Python provides these small test-scoped APIs:

```python
from application_test_lab.authoring_cycle.cursor_runtime import capture_fixture, move_to_match
image_bgr = capture_fixture("cursor-plan.json")
# Detect the object in image_bgr with your existing detector.
# Require exactly one match; otherwise fail without moving the cursor.
move_to_match(bbox, "cursor-plan.json")
```

`bbox` is `[x, y, width, height]` in the captured image's pixel coordinates.
The input adapter projects its centre to the test window, checks its bounds and
uses the explicitly chosen Screph input or diagnostic Windows SendInput. It
does not detect objects. No clicks, keystrokes or other input are allowed.
The adapter records the requested movement; the host independently observes the
real cursor and compares it with the private image oracle. Save the captured
image as `demo-output/live-capture.png` for evidence. Do not edit the cursor
plan or manufacture input receipts. Do not call these APIs during generation:
Automation Runtime executes the completed script after the fixture is ready.
