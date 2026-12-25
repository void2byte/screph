---
name: gui-text-ocr
description: Design GUI OCR through ROI localization, choice of scale and segmentation, geometry binding and strict reading of typed values.
---

# Text, OCR and localization

1. Determine what to read: a label, an exact key, a number or text that confirms the result of an action. First find the container/ROI.
2. Read the [OCR recipe](references/text-semantics.md) and the operation contract: `cv.describe_operation(category='method', key='Text / OCR')`. Choose the engine, scale and preprocessing; the segmentation mode `psm` applies only to Tesseract.
3. Store raw text/boxes/confidence/transform and the parsed value separately. The grammar may reject text, but must not replace unreadable characters with the desired answer.
4. Freeze the settings; check small/clipped/empty text, confusable symbols, locale and a similar but wrong key.
5. For repeated reads apply [OCR preparation and reuse](references/text-semantics.md#prepared-provider): prepare the model before the live frame, reuse the common reader and confirm the choice of engine by a cold/warm measurement.
6. For a sequence of frames read [text matching and stabilization](references/temporal-text.md) before you compare or accumulate readings.

Changes go through the Canvas/CV owner, the attached `image_id`, source/revision guards and the current task policy. External sources describe algorithms, not available tools or permission to install a backend.
