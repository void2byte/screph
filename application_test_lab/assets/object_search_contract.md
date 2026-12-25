# Test program contract

Read the short task in `AGENT_TASK.md`. Inspect `images/original.png`, the
annotation screenshot `../template.png`, and the saved Screph project. The
selected region is the visual reference for the object. The prompt deliberately
does not describe its appearance or prescribe a detection algorithm.

`search-plan.json` identifies the reference image, the two production-exported
CV modules (object region and search region), and input images. Read the
modules' manifests and public `pipeline.run(image)` contract. Use those
configured methods; do not replace their implementations or parameters.

Both modules accept the full BGR `uint8` source image. Each exports `SOURCE`
with its ROI; `run(image)` returns `source` and `ports`. The mask port is
`ports["result:mask"]`, with the NumPy array in `value` and the source-image
translation in `roi_offset`. Masks are ROI-local. Inspect `pipeline.py` and,
if needed, `output_bundle` in `_runtime.py`; reading all algorithm/helper
implementations is unnecessary for calling this API.

Write a standalone `find_object.py` in this directory. It must:

- Run with the selected Python, NumPy and OpenCV; no Screph imports, network,
  input emulation, package installation or subprocesses are needed.
- Locate the object from visual evidence. Do not return the annotation's
  coordinates as the detection or encode expected positions for individual files.
- With no arguments, process `search-plan.json` inputs. Support `--image PATH`
  to search another image of the same dimensions.
- Write `demo-output/summary.json` with `results` in input order. Each result
  has `case` and `matches`; each match has `bbox: [x, y, width, height]` in full
  image coordinates and `score`. An absent object produces an empty list.
- Save the template CV mask as `demo-output/template-edges.png`, the original
  input's search mask as `demo-output/original-edges.png`, and per-image overlays
  as `demo-output/<case>-found.png`. The host independently checks detection
  correctness and exact equivalence to the CV results applied in Screph.

Finish the code before publishing `agent-submission.json`. Publish the receipt
atomically (write a temporary file, then replace) with:

```json
{
  "format": "screph.test-lab-agent-submission.v1",
  "request_id": "copy request_id from agent-request.json",
  "script": "find_object.py",
  "sha256": "sha256:<SHA-256 of the completed script bytes>"
}
```

The live scenario waits for this receipt, validates its identity and digest,
then opens Automation Runtime and executes this exact script. Leave the runtime
launch to the live scenario. The final report remains unsuccessful until its
independent image checks and the runtime process receipt both pass.
