# Registration must not hide a change

First choose the areas used for alignment: static background or control points
inside the valid overlap. Exclude clouds, glare, foreground and nodata.
Where possible, do not rely only on the zone being checked for changes: a
flexible warp can absorb a real defect or motion.

1. For an orthophoto, check the CRS, pixel size, grid origin and the meaning of
   the bands. A pixel homography estimated for video does not replace a geo
   transform, and a file name does not confirm the CRS.
2. Estimate the transform from valid correspondences and check it on points that
   were not used for the estimate. Record the points used, the inliers, their
   coverage of the frame, the residual and the source→target direction.
3. Warp the valid mask with the same transform. Exclude interpolation edges,
   padding and unknown pixels from the comparison. Average the difference over
   the valid pixels only; do not fill unknown pixels with zeros to improve the
   score.
4. `detect_changes` does not register the frames and has no parameter for a mask
   of bad pixels. If the two frames share a rectangle without bad pixels, set it
   as the ROI or load the pair cropped to it as new frames, and record their
   origin. Otherwise the comparison is unavailable; do not invent a parameter.
5. Measure two things separately: the alignment error on the unchanged areas and
   the accuracy of the change bbox against independent annotation. Higher
   similarity after a warp does not prove that changes are detected correctly.

[AROSICS 1.13.2 CoReg_local](https://danschef.git-pages.gfz-potsdam.de/arosics/doc/_modules/arosics/CoReg_local.html)
separates nodata and bad-data masks, geographic extent and projection, and tie
points. In its bad-data mask, **True means a bad** pixel; do not confuse it with
valid=True in another API. This skill adopts only the principle: state explicitly
which pixels are used and how the mask is encoded. AROSICS is not installed; its
quality and registration on real terrain have not been checked.

Cases that must be checked: camera shift without a change; a change only outside
the ROI; shadow; zero overlap; cloud or nodata; a small real change against a
large warp. "Unchanged", "unknown" and "failure" are different outcomes. The local
check with a 40×30 patch on a photograph confirms only the pair and ROI recipe,
not these field cases.
