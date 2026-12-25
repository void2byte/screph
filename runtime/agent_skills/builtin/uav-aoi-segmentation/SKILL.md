---
name: uav-aoi-segmentation
description: Extract areas of interest by threshold segmentation, transfer the mask and contours to frame coordinates and check the geometry without invented semantic classes.
---

# Area of interest segmentation

1. Fix the annotation goal, the source and the ROI; read the [recipe](references/recipe.md).
2. Check the contract of the `segment_aoi_in_frame` preset and its `segment_regions` step. Both methods, `threshold` and `adaptive_threshold`, work on brightness; they do not classify by colour or with a neural network.
3. Evaluate the mask on independent annotation, a frame without the area and a changed exposure. Check the area and the frame coordinates after the ROI offset.
4. Present candidates through the regular UAV review and apply. Every region gets the type `AOI`; a label such as "vegetation" or "water" requires separate confirmation.
