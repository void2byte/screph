# Threshold segmentation and AOI geometry

Input: a uint8 BGR or grayscale image, the source geometry of the frame, and the ROI with its parent and source revision. Output: a binary mask, contours, bbox and centroid in a declared coordinate system. If nothing is found, the status is `ok_empty`; invalid parameters give `user_config_error`.

## Recipe

1. Set the ROI in the task card: the preset then adds the `uav_roi_extract` step. The rows in `segments` stay relative to the ROI, although their `space` field says `frame_px`. `map_to_markup` adds the ROI offset to the polygon and centroid of each candidate. Do not add the offset a second time.
2. Estimate the brightness distribution. For stable lighting use `threshold`; for slowly varying lighting use `adaptive_threshold`, a Gaussian threshold with an odd `adaptive_block_size` ≥3. The window must be larger than the needed detail and smaller than the background scale; choose it from the data. Both methods mark pixels brighter than the threshold as foreground. The adaptive threshold is the local mean minus `adaptive_c`, so with the default 2.0 a uniform background also becomes foreground. To extract bright details from an even background, use a negative `adaptive_c`.
3. `segment_regions` calls `findContours(RETR_EXTERNAL, CHAIN_APPROX_SIMPLE)`, sorts the contours by area, drops those below `min_area` and keeps at most `max_regions`. Reaching this limit does not prove that there are no other objects. Holes inside objects are not kept as separate contours, so this recipe cannot measure them.
4. `approx_epsilon_px` is an absolute polygon tolerance in pixels, not a fraction of the perimeter. Simplification can reduce a thin region to two points; `map_to_markup` then fails for the whole action. For thin regions set `approx_epsilon_px` to 0 and keep `min_area` above 0.
5. Record the bbox, centroid, provenance and parameters. A saved UAV run contains the segments but not the mask; if the evaluation needs the mask, save it separately from the step result. The mask also contains the regions dropped by `min_area` and `max_regions`. Contour area and the number of foreground pixels differ: a 40×30 pixel rectangle gives a contour area of 39×29.

A brightness mask does not distinguish material, object and shadow. The `type_id` name does not create a semantic detector.

## Independent evaluation

On an annotated image, measure mask IoU, object recall, false components, bbox error and the transfer from ROI to frame coordinates. Also check missing contrast, uneven lighting, touching regions, holes, clipping at the ROI border and an empty result. If the threshold was chosen on a single annotated image, do not report the result on that image as overall accuracy.

In `tests/test_agent_skill_uav_recipes.py::test_aoi_controlled_patch_on_photographic_background_and_absence` the background is a real `camera` photograph, darkened to a quarter of its brightness; the foreground is an artificially added bright rectangle with a known mask. The test checks the exact mask, bbox, contour area, an empty result without the rectangle and refusal of an even adaptive window. It confirms the geometry of a controlled example, not detection of a natural AOI in aerial photography.

## Contract and sources

Step: `screen_selector/cv/uav/steps/detection_tracking.py::UavSegmentRegionsStep`. Preset: `segment_aoi_in_frame` in `screen_selector/cv/uav/planning/presets.py`. ROI offset: `screen_selector/cv/uav/domain/markup.py`.

Primary sources of OpenCV 4.10.0: [thresh.cpp::adaptiveThreshold](https://github.com/opencv/opencv/blob/4.10.0/modules/imgproc/src/thresh.cpp): gray8, odd window, local mean/Gaussian; [shapedescr.cpp::contourArea](https://github.com/opencv/opencv/blob/4.10.0/modules/imgproc/src/shapedescr.cpp): geometric area of a contour. Read on 2026-10-04; the local checks ran on OpenCV 4.9.0. OpenCV is licensed under Apache 2.0, and some files carry their own notices. This recipe uses the ideas and copies no source code. It installs no new runtime or backend.
