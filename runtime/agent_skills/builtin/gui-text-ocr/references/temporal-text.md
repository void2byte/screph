# Repeated text reading without merging other records

For each new frame, keep the raw text, bbox, source/view/row identity, the coordinate
mapping of preprocessing and the OCR engine settings. Use a normalized string only to
search for candidates; it does not replace the original text and the exact parse. Do not
remove leading zeros, extension, minus sign or significant spaces from an identifier.

In a sequence, first match geometry/container and the full key, then compare the text.
Levenshtein similarity does not distinguish two neighboring rows with the same name.
Accumulate votes only within the same observed object, after accounting for motion. Reset
the accumulation on a change of viewport/source/ROI, a gap or a disputed identity. Several
frames may repeat the same OCR error, so their consensus is not independent confirmation.

[ocr-stabilizer 510dea8 block_matcher](https://github.com/Abdallah01/ocr-stabilizer/blob/510dea8aecfdcc0a31373cf9922d4ebcf68697f6/lib/src/internal/block_matcher.dart)
separates textual and spatial evidence and contains a drift snapshot. Only this principle
is adopted here, not the thresholds of the Dart code. Its deterministic tie-break gives a
stable order but does not prove which candidate is the right target for an action.

The [Tesseract quality guide](https://tesseract-ocr.github.io/tessdoc/ImproveQuality.html)
explains the effect of border and segmentation mode. For a cell or a single line, choose
the corresponding mode before the check on held-out images; the sparse text mode does not
promise reading order. The `psm` and `language` parameters act only in Tesseract; the
languages of RapidOCR are determined by the selected model.
For repeating numbers, separately check the decimal separator, unit, locale and
clipping. Empty OCR is `unreadable/unknown` until a separate check has established an
empty cell.

Verification matrix: two identical captions in different rows; an exact name next to
`.bak`; a changing counter; a clipped minus; a new row at the previous y.
Metrics: CER/WER, exact-key, cell assignment and wrong selection separately.
This file describes a method: it does not add a tracker or an OCR engine and does not
state the accuracy of any model.

For an identifier, do not turn uncertain OCR into an exact match by substituting the
expected characters. Check `O/0`, `I/1`, leading zeros and separators against a grammar
chosen in advance. A permissible format does not prove that this is the required key. An
empty list from a stopped engine means that the text was not observed; store the
termination reason separately from evidence that the text is present or absent.
Barcode/DataMatrix needs a different decoder: a human-readable caption next to the code
does not prove its payload.
