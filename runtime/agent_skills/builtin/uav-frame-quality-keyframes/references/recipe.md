# Sharpness, exposure and keyframes

## Input and sequence

Input: a BGR or grayscale uint8 image, a constant frame size and analysis region, the source revision, the ordinal number of the frame and a timestamp with a stated time scale. A threshold chosen before resize or CLAHE is not valid after it: processing changes gradients and the brightness distribution.

1. `quality_check` converts BGR to gray and computes `var(Laplacian(gray, CV_64F))` and the mean brightness. These are simple features, not a probability of quality. The step measures the image it receives, so earlier ROI and normalization steps affect the result.
2. On a separate labelled set of suitable and unsuitable frames, choose a lower sharpness bound (`blur_min`) and an exposure interval (`mean_min`, `mean_max`). Record the false acceptance and false rejection errors. The defaults 10.0, 1.0 and 254.0 are not tuned for your data. The threshold of 20 in the local test applies only to its 256×256 image.
3. `quality_check` adds a row with `frame_id`, `timestamp_ms`, `blur_score`, `mean_luma` and `passed`. `filter_bad_frames` marks each row as `usable` or not and keeps the `reasons` for exclusion. The optional `detect_outlier_frames` step between them has its own thresholds with the same names and defaults: set them to the same values. Do not delete excluded frames from the source Capture and do not renumber the remaining frames.
4. `select_keyframes` with `require_usable=True` (the default) sorts usable rows by `blur_score + exposure_score`, highest first, and returns at most `max_keyframes` rows (1 by default). `exposure_score` is between 0 and 1 and is highest at a mean brightness of 127.5, so this is mainly a ranking by sharpness. The result is not in time order. Show the user the selected `frame_id` values and timestamps.
5. In a UAV plan every action processes one frame and starts without quality rows, so `select_keyframes` inside an action sees only that frame. To rank several frames:
   - run `quality_check` in one action per frame and give every frame a unique `frame_id`;
   - collect the rows from `outputs[action_id]["data"]["uav"]["quality"]` of the run;
   - sort the usable rows by the same formula or, in program code, pass them to `UavSelectKeyframesStep`, as the local test does.
6. For spatial coverage, compare motion and overlap separately. Do not present the top N sharp frames as SLAM keyframes: the step does not check that the frames differ.

## Failures

Noise increases the Laplacian variance; a uniform surface gives a low score even with exact focus. Mean brightness hides saturated highlights and dark zones. Motion blur can be directional. After a change of ROI, camera gain or resolution, evaluate the thresholds again. Do not build reference geometry from black or blurred frames.

The status `ok_empty` means that the frame did not pass `quality_check` or that `select_keyframes` selected nothing. This is a valid outcome of the step, not successful navigation.

## Verification and limits

`tests/test_agent_skill_uav_recipes.py::test_photo_quality_ranking_and_keyframe_reject_degradation` processes the licensed `camera` photograph: the original, a Gaussian blur and a black frame. It requires sharpness to drop more than 10 times after the blur and both degraded frames to be excluded. On 2026-10-04 with OpenCV 4.9.0 the scores were 1296.1920, 1.7203 and 0.0. The test calls `quality_check` and `select_keyframes` directly, without a UAV plan or `filter_bad_frames`.

This is a check on one photograph with controlled distortion. Real flight footage, noise rejection, motion blur and the effect of this skill on LLM answers have not been checked.

## Implementation and sources

Steps: `screen_selector/cv/uav/steps/quality_motion.py`. Ranking formula: `screen_selector/cv/uav/steps/step_helpers.py::keyframe_score`.

Primary source: [OpenCV 4.10.0, deriv.cpp::Laplacian](https://github.com/opencv/opencv/blob/4.10.0/modules/imgproc/src/deriv.cpp), read on 2026-10-04; the local checks ran on OpenCV 4.9.0. The second derivative kernel and the dependence on depth and window were checked. The Laplacian itself does not set a universal blur threshold or a keyframe policy: these decisions belong to this recipe. OpenCV is licensed under Apache 2.0; `deriv.cpp` keeps an Intel/BSD notice. No source code is copied.
