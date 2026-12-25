# CNC Runtime processing contract

The preferred path is a package of the existing Screph CV compiler with
`manifest.json`. Runtime uses its declared outputs and `pipeline.run(frame)`.
Do not rename outputs and do not rewrite a saved workflow approximately.

The compiler supports basic image adjustments and blur, HSV and adaptive thresholds,
Canny edges, contours and mask operations. For any other operation, including Python
steps, resize, crop and rotation, it returns an error with the reason. Its outputs are
`image`, `mask` and `contours`. Assign roles to masks: contours need `closed: true` in
the binding, and a compiler package does not declare bindings.

## Custom processor

Use a custom processor for a task that requires its own code or other output kinds.
The package folder contains two required files.

`runtime-vision.json` describes the package:

```json
{
  "schema": "cncvision.processor.v1",
  "entrypoint": {"module": "processor", "callable": "process"},
  "input": {"shape": [1080, 1920, 3]},
  "outputs": [{"key": "blanks", "kind": "contours", "coordinate_space": "source_image_px", "units": "px"}],
  "bindings": {"blanks": {"role": "stock", "label": "Blank", "closed": true}},
  "parameters": {},
  "files": [{"path": "processor.py", "size": 1234, "sha256": "<64 hex digits>"}]
}
```

- `files` lists every package file except `runtime-vision.json` itself. Runtime copies
  and runs only the listed files.
- `bindings` is optional. It proposes roles, which the user confirms when connecting
  the package. `closed` and `policy` can be set only here.

`processor.py` defines `process(frame, context) -> dict`:

- `frame` is BGR uint8 H×W×3, read-only, at most 8,000,000 pixels. Its size must match
  `input.shape`.
- `context` is a read-only mapping; read it by key. `context["parameters"]` contains
  the parameters. `context["identity"]` contains `source`, `session`, `sequence`,
  `captured_ns`, `clock_domain`, `shape`, `frame_digest`, `profile_digest`. Runtime
  sets these values; the processor does not invent its own time or frame identity.
- The result contains `schema_version: "1.0.0"`,
  `source: {"shape": [H,W,3], "roi": [x,y,w,h]}`, `ports: {key: port}`.
  A port has `kind`, `state`, `coordinate_space`, `units`, `roi_offset`, `value`.
- Return every output declared in `outputs` and no others. `kind` and
  `coordinate_space` must match the declaration.
- `state` is `present` or `empty`. `empty` means that the area was checked and is
  absent, not that processing failed. An empty mask is still an array of zeros of the
  required size.
- The package folder is not on the Python import path. Keep the code in `processor.py`
  or load other listed files by a path relative to `__file__`.

An exception, a response later than 3 seconds or a map that is not ready stops the
processor until the settings change. A toolpath is transferred only if the frame is no
older than 0.8 seconds, so processing must be noticeably faster than that.

One package may produce several roles in one run. Different packages can be assigned
to the table, workpieces, fasteners and exclusion zones, up to four packages at once.
A package assigned to several roles still runs once per frame.

## Geometry and output assignment

The user confirms the role of each output; Runtime stores it in `bindings[key].role`.
Port names, overlay color and array shape do not define a role. All four roles need an
output.

| kind | Allowed area data |
| --- | --- |
| `mask` | uint8 H×W, strictly 0 or 255 |
| `instance_mask` | uint16/int32 H×W, 0 is background, positive integers are instances |
| `contours` | Closed contours of at least three points; the binding must contain `closed: true` |
| `elements` | Records with `geometry_format` and `data`: `polygon`, `rect_xywh`, `rotated_rect`, `circles`, `ellipses` |
| `detections` | Records with `bbox_format` (`xywh` or `xyxy`) and `bbox`; the binding must contain `policy: "bbox_area"`, because a rectangle is not an exact boundary |

`rotated_rect` and each item of `ellipses` are `[center, size, angle]` with full sizes
and degrees, as in OpenCV. Each row of `circles` is `[x, y, radius]`.

Area coordinates use one of two spaces, with units `px`:

- `source_image_px`: the full frame. H×W is the frame size, `roi_offset` is `[0,0]`.
- `base_roi`: relative to the ROI. H×W is the ROI size, `roi_offset` is `[x,y]` from
  `source.roi`.

After resize, crop or rotation, convert the result back to source frame coordinates.
The scale in millimeters and the transform to the table belong to Runtime calibration;
the processor must not apply the scale again.

`values`, `scalar`, `text` are limited diagnostics. Numeric diagnostic arrays must be
finite and no larger than 1024 values. `image`, `points`, `keypoints` do not define an
area and cannot have a role; they are visible only in the processing view. Do not
interpret a number as a height, or points as a closed mask. Unknown kinds get no
geometric meaning. An error in an output with a role blocks map readiness.

Runtime assembles `cncvision.vision-map.v1`: layers of the four roles in source
pixels, objects with their origin, port statuses and diagnostics. The processor returns
ports; the adapter builds the final map by these rules:

- Several `work_area` outputs are intersected. Outputs of any other role are united.
- Workpieces must not overlap. The same outer area must not be attributed to several
  workpieces.
- Each exclusion zone must lie entirely inside exactly one workpiece.
- Each separate spot of a mask is an object. The full-frame masks of all objects,
  including the table, must fit into 64 MiB: at 1920×1080 this is 32 objects. Remove
  noise before returning a mask.

## Verification and limitations

Runtime checks the size and SHA-256 of every listed file, then executes the package in
a separate process. "Connect…" and "Configure in Screph…" use the Python environment of
CNC Runtime; "Connect image processing…" lets the user select another one. The separate
process is not an OS sandbox. A manifest does not prove that the dependencies are
installed or work.

Before a toolpath is transferred, a current frame, all four roles and correct
coordinates are required. One acceptable mask does not compensate for an error in
another required output.

First check the code on several real frames and an empty scene, then
on a fresh Runtime input. Do not use renderer ground truth as a recognition
result. Photographs and synthetic scenes confirm only the covered
conditions; the required accuracy is set by the user and verified by measurements.

## Viewing during execution

The "Processing…" button of CNC Runtime opens a view of one executed frame. For this
frame `context["inspection"]` is true. Packages of the standard CV exporter declare
`inspection.schema: "cv.processing-trace.v1"` in the manifest and execute
`run(image, trace=True)`. The result then also contains `trace` with `schema`, `steps`
and `warnings`. Each step contains `id`, `method`, `parameters`, `inputs`, `source` and
typed `ports` in the usual result format.

A custom processor may return the same `trace`. Record the steps that were actually
executed and their data; do not substitute an agent's reconstruction for them. Without
`trace`, the view shows only the final outputs and says that no steps were published.
The view does not change roles, machine geometry, toolpaths or operator confirmation.
