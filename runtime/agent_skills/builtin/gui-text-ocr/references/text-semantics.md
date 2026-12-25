# OCR: pixel preparation, geometry and typed parsing

## Contract

Input: the found ROI, language, expected text structure and an available OCR engine.
Output: raw text fragments, boxes, engine confidence, coordinate transform, parsed value,
alternatives/issues. OCR confidence is not a calibrated probability that the answer is
correct.

In Screph, text is read by the `Text / OCR` operation (step type `text_ocr`). Take its
parameters from `cv.describe_operation`:

- `backend` selects Tesseract or a RapidOCR model;
- `scale`, `preprocess` (`none`, `otsu`, `adaptive`), `invert` and `conf_min` apply to
  every engine;
- `psm`, `oem`, `dpi` and `language` apply only to Tesseract. The languages of RapidOCR
  are determined by the selected model.

Fragments with confidence below `conf_min` are discarded: single words for Tesseract,
whole lines for RapidOCR. The joined text may therefore lack a word, and an empty result
does not prove an empty field. `cv.read_run_result` returns the joined text, at most 500
characters, without text boxes. In the application program,
`evaluate_project_cv(...).source_regions` contains lines with their boxes and confidence
(`origin=ocr_line`). A Tesseract line with a discarded word is not published there, so
compare an exact key with `ocr_line`, not with the joined text.

## Preparation and segmentation

Estimate the character height on the source crop. For small text, compare the original
and one upscale chosen in advance; keep the scale. `Text / OCR` rejects a region smaller
than 10×10 px. Gray, contrast normalization and global/adaptive threshold are variants
for comparison, not a mandatory long chain. A threshold can destroy dots and thin strokes;
denoising can merge I/l/1. Deskew requires an estimated angle and an inverse transform.
Leave a small margin around the outermost characters: a tight crop loses text.

If Tesseract is selected, `psm` states an assumption about the layout: 7 is a single line,
8 a word, 6 a block, 11 sparse text. Do not pass it to another engine. A digit whitelist
suits only a number, not a file name; `Text / OCR` has no such parameter, so check the
permitted characters in the parser. A registered operation does not prove that its
engine, language data or model is installed.

## Prepared provider

Load the model before capturing the frame whose freshness matters. The RapidOCR owner
`vision.ocr_neural` keeps one worker process with the loaded model and reuses it while the
configuration is the same. Its `prepare_neural_ocr` function loads the model on a blank
image; without this call, the first recognition loads the model. A change of the OCR
environment, model profile, model files, thread count or device requires new preparation.
Tesseract has no such worker: every read starts a new process.

Do not create your own worker or a file-based PNG/NPY/JSON mailbox for each ROI. The
RapidOCR owner passes uint8 pixels to the worker through a bounded RAM pipe, checks the
request ID and the pixel SHA-256 in the reply and applies a deadline. It handles one
request at a time and rejects a concurrent one. If the user has enabled a recognition
server, the prepared region is sent to that computer over the local network.

Compare speed on the same saved ROIs, separately for cold calls, warm calls and the full
request. A constant background does not guarantee an advantage for Tesseract.
Use the selected engine; do not enable a second OCR for confirmation by default. If the
task explicitly requires two-phase reading, use the common `TwoPhaseOCR` from
`vision.two_phase_ocr`, if the installation provides it. Both readings receive the same
source and ROI. In `speculative` mode the fast reading is available early; withdraw a
conclusion based on it if the final state is `mismatch` or `verification_failed`.
Agreement of the two texts does not prove that they are correct. After a cancellation or
a newer request in the same channel, a late response is not published. A shared reader is
closed by its owner, not by an individual consumer.

## Geometry and semantic matching

After a crop with origin `(ox,oy)` and scaling by `s`, the reverse coordinate conversion is
`p_input=p_work/s+origin`. A warp requires an inverse matrix. `Text / OCR` returns boxes in
the pixels of its input region: `scale` is already removed. `source_regions` also include
the ROI offset, so do not add the origin a second time. A custom `python_code` operation
must return coordinates in the pixel space of its connected input, and its images and masks
must keep the size of that input.

Bind text through the container and role. The word Save alone does not distinguish the
Save button from Save As or Cannot Save. A label may allow NFC/whitespace collapsing
according to a declared policy; a file key keeps case/extension/Unicode. O/0, Latin
C/Cyrillic С are not corrected automatically without a permissible grammar and independent
context.

## Typed parser

Declare locale, sign, decimal/group separators, currency, unit and the full grammar.
1,234 without a locale is ambiguous. The parser must consume the whole string: reading 12
from 12O hides an error. 0, false, empty, null and OCR failure are different things. For a
date, set the order of components and the range; for a percent, scale 0..1 or 0..100.
Store the raw text next to the parsed value. The grammar may reject a candidate, but must
not replace it with the desired value. With unreadable pixels, return alternatives/unknown.

Pseudocode, not API:

```text
roi, inverse_transform = localize_then_prepare(frame, frozen_preprocessing)
raw = chosen_available_ocr(roi, declared_language_and_segmentation)
boxes = map_back(raw.boxes, inverse_transform)
candidates = bind_by_container_and_role(raw, boxes)
value = full_grammar_parse(unique_candidate) or explicit_ambiguity
```

## Parameters and eval

Freeze the ROI margin, scale, threshold window/constant, segmentation mode and grammar
before the check on held-out images. Do not go through variants until the desired string
appears; agreement of two preprocessing branches is not an independent reference.
Positive cases: small text, multiline label, localized number, exact filename, changed
value. Negative cases: empty, clipped, 0/O, 1/l/I, wrong language, similar key, error label
and neighboring column. Count CER/WER separately from exact-key accuracy and typed-value
accuracy; record dangerous substitutions separately.
Reading this recipe does not install language data or models and does not change the user's
OCR settings.

## Primary source and limit of transfer

Reference: [stb-tester OCR implementation](https://github.com/stb-tester/stb-tester/blob/e0ddb71bab2371e5e64ee9e74e0add2a3e42d9ab/_stbt/ocr.py),
[OCR source tests](https://github.com/stb-tester/stb-tester/blob/e0ddb71bab2371e5e64ee9e74e0add2a3e42d9ab/tests/test_ocr.py).
The source passes PSM explicitly and uses a 3× INTER_LINEAR upscale; this is a specific
variant, not a proven optimum for any GUI. Color preprocessing compares an int32 sum of
BGR delta² with a threshold of `3*threshold²`, that is, it limits the RMS distance over the
channels. This is not the same tolerance as the Euclidean threshold² of `find_colors.py`
from another source. Do not carry parameter numbers between these metrics.
The source test shows the sensitivity of thin letters to the color threshold; its text
was read, but the third-party test suite was not run here. Check real readiness and
accuracy in the selected CV environment. The recipe does not recommend the legacy OCR
engine on the basis of a historical comment and does not install Tesseract.
