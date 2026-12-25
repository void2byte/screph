# Components, touching and the split hypothesis

`connected_components` counts connected regions of the mask. Check the correspondence "one
region is one part" against independent instance labels. Increasing
area_min or closing does not restore lost boundaries between parts.
If the number is unstable under a small change of the threshold, return evidence
of ambiguity and do not assert completeness.

## If watershed is required

Splitting touching parts is a candidate for a separate workflow; this skill does not
provide it. Do not use the existing Screph step `watershed` ("Segmentation (Watershed)")
for counting, although an Industrial plan accepts it. It returns a mask of only the
largest region and no labels of separate parts. Its `markers` metric is the number of
regions grown from automatic seeds, not a verified number of parts.

In [scikit-image v0.25.2, watershed](https://github.com/scikit-image/scikit-image/blob/v0.25.2/skimage/segmentation/_watershed.py)
the mask bounds the region, markers set where the basins start, and the negative
distance to the background makes it possible to propose a split of touching convex shapes.
Markers=None builds them from local minima; this is not a known number of parts.
Connectivity=1/2 in 2D means 4/8 neighbours. Do not directly carry over the numeric
value `connectivity=8` from the current Screph connected-components API.

1. First check the foreground mask: glare, holes, the ROI edge and thin
   bridges. Save it before changing.
2. Compute the distance map in consistent units. Limit the allowed centres
   by part geometry; fix footprint/min spacing on the
   development split. Noise peaks create extra instances; a long part
   may have several peaks. One peak per merged blob undercounts parts.
3. Save seed labels, distance, mask, connectivity and result labels.
   `watershed_line=True` does not guarantee a line between touching seed regions.
4. Compare with independent physical instances, not with the number of created seeds.
   Count merge, split, missed, extra and the error of N separately. A correct N with
   one merge and one split at the same time does not confirm segmentation.
5. If seeds cannot be placed with justification, leave it ambiguous. Do not
   tune parameters on the holdout until N matches the expected value.

The negative test case in the [technical recipe](recipe.md) contains three drawn parts: a
bridge merges two of them, and `connected_components` returns two components. This shows
where component counting stops being applicable.
The scikit-image watershed code was read but was not run, and Screph does not ship it.
Successful separation of synthetic discs in its documentation is not a test on parts.

A new instance segmentation backend first needs its own contract, verified inputs and
outputs, real test cases and dependencies approved by their owners. Until then the Code
agent uses the existing operations and passes on a refusal or an unknown count unchanged.
