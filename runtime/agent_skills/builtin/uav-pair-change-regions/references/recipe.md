# Source-bound comparison of a pair

Input: the references of the reference and current frames, their size, their `timestamp_ms` values and the ROI. Both frames come from one source or are linked by a declared transform. The current frame must be later than the reference frame on the same time scale. Do not use a frame number instead of time.

## Algorithm

1. Decide whether the frames can be compared. For a moving camera, first find a stable source→target transform and a valid overlap mask. Parallax, shadows, different exposures and rolling shutter can make a single global matrix wrong.
2. If you prepare an aligned pair, load it as new frames with their own references. Record the original frames and the transform. Do not store changed pixels under the previous source hash, and keep the link between the ROI and its parent frame.
3. Check the loaded frames:
   - Both must have the same size. A different size is not refused: the current frame is resized to the reference frame, and the bbox no longer matches the current frame.
   - Both must have timestamps. Video import calculates them from the frame number and frame rate. Folder import in the UAV workspace does not set them, so such a pair is blocked. The function `import_uav_source` in `screen_selector/cv/uav/sources/importer.py` accepts them for `frame_sequence` in `timestamps_ms`.
   - When all loaded frames are ordered by time, the reference frame must come directly before the current one. Otherwise the run stops with `frame_sequence_identity_mismatch`.
4. In the task card, set `target_type` to `CHANGE_REGION` and `source_ref` to the current frame. Fill in `temporal_frame_pair` and list both frames in `source_bundle.media_refs`. Pass the card to `cv.uav.create_preset_plan_draft` with the preset `detect_change_region_pair`. It builds the plan and does a dry run, which checks the frame references and timestamps. No step registers the frames.
5. `detect_changes` compares grayscale brightness inside the ROI, or over the whole frame if there is no ROI. It reports a change only when all four conditions hold:
   - the mean absolute difference is at least `mean_absdiff_min` (1.0 in the preset);
   - the maximum absolute difference is at least `max_absdiff_min` (20.0);
   - the histogram correlation is at most `histogram_correlation_max` (0.99);
   - at least one pixel differs by `pixel_absdiff_min` or more (20; allowed values are 1, 5, 10, 20, 40, 80 and 160).
6. Choose the thresholds on pairs with and without a change and pass them in `preset_options.params.detect_changes`. Do not transfer them to another exposure without a check. A small change in a large ROI may fail the mean or histogram condition. A histogram does not localize a change and may miss a rearrangement of identical areas; the value 1.0 turns this condition off.
7. The result is one bbox around all pixels that reach `pixel_absdiff_min`. Several separate changes merge into one bbox, and a single noisy pixel can enlarge it. It is not a segmentation of each object. The step stores the bbox relative to the ROI as `x,y,width,height`. `map_to_markup` adds the ROI offset and writes the final bbox in frame pixels as `x,y,w,h`. Do not add the offset a second time.
8. Save an empty result as "no change detected at these thresholds". In the dry run it has the state `ready`, zero candidates and `temporal_preview.state` equal to `no_change_detected`. The state `blocked` means that there is no valid comparison result.

## Failures and verification

An identical pair must give an empty result. If the timestamps or frame references do not match the task card, the run is blocked; do not reuse the last successful result. Also check camera motion without a scene change, a change only outside the ROI, loss of overlap and an exposure jump. If reliable registration is impossible, postpone the comparison. Do not interpret the border of a warped image as a new object.

`tests/test_agent_skill_uav_recipes.py::test_photo_pair_change_localizes_patch_and_rejects_wrong_clock` uses a real photograph with a known change: a rectangle of 40×30 pixels. It checks the bbox in the source frame with a non-zero ROI offset, an unchanged pair and a wrong timestamp. The test sets `mean_absdiff_min` to 0 and `histogram_correlation_max` to 1.0. This is a controlled pair, not real UAV video, and it does not prove robustness to parallax.

## Owners and primary sources

The code is in `screen_selector/cv/uav/`: the preset in `planning/presets.py`, the pair metrics and bbox in `execution/runner.py`, the step in `steps/quality_motion.py`, the ROI offset in `domain/markup.py` and the dry run in `dry_run.py`. Save and apply the result through the regular UAV tools.

Primary source: [OpenCV 4.10.0, ecc.cpp::findTransformECC](https://github.com/opencv/opencv/blob/4.10.0/modules/video/src/ecc.cpp), read on 2026-10-04. It warps the image with the inverse map and raises an error on NaN or when the iterations do not converge. Use it to prepare a pair only after checking its preconditions and the matrix direction; the preset does not call it. OpenCV is licensed under Apache 2.0, and this file keeps an Intel/BSD notice. No external code was copied. The local checks ran on OpenCV 4.9.0 and compared pixels that were already aligned.
