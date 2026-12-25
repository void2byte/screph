# What exactly is measured and how to verify it

## Choosing the model before tuning parameters

A request for "diameter" is not enough. Find out from the drawing which size is meant:
the circumscribed circle, a circle fitted to the profile, the circle inscribed in a hole
or the distance between edges. `measure_circle` returns the **minimum enclosing** circle.
Do not use it as a least-squares fit, and do not compare it with a reference that uses
another definition of the diameter. Likewise, `measure_rotated_rect` returns the
minimum-area bounding rectangle (`minAreaRect`), not the profile of the part.

1. Save the selected contour, its coverage, clipping, holes and outliers.
   A partial arc and a full profile are different task conditions.
   `find_contours` returns only the outermost contours. To measure a hole, choose an ROI
   whose border lies on the part around the hole and make the hole the foreground of the
   mask (`invert` in `threshold_mask` swaps foreground and background).
2. For mm, transform the points first, then compute the size. When the plan has a
   `world_transform` H, the measuring step does this itself.
   After a general H, an image circle does not have to remain a circle; its radius cannot
   simply be multiplied by one coefficient.
3. Measure the residual relative to the chosen model and, separately, the deviation from
   an independent reference. A zero fit residual of three points does not prove the size.
4. In holdout, vary the position in the frame, viewpoint, lighting and contour coverage.
   Save the signed bias, absolute error and rejection rate, including cases where a
   number was obtained but the geometry is poorly conditioned.

## Short arc and subpixel edge

[NISTIR 5501](https://nvlpubs.nist.gov/nistpubs/Legacy/IR/nistir5501.pdf)
analyzes the sensitivity of a three-point circle to point error and angular coverage.
It is a study of an ideal shape; it does not justify inspecting a real part by three
points only. For a short arc, check the stability of the radius against permissible
perturbations of the edges, not just one residual.

In [EdgesSubPix, master, extractSubPixPoints](https://github.com/songyuncen/EdgesSubPix/blob/master/EdgesSubPix.cpp)
Hessian/facet refinement updates a point only when the displacement along both axes is
permissible; otherwise the integer location remains in a float container. Therefore
`Point2f` by itself does not confirm subpixel refinement or accuracy.
The source was read 2026-10-04, mutable master; the code was not ported or run.
Future integration needs a pinned revision, a mask of accepted refinements and a
comparison with independent coordinates, including blur, glare and a cut-off profile.

## Independent oracle

For the existing bounding geometry, use geometric dimensions set before rasterization and
account for discretization explicitly. For a future L2 fit,
[NIST Algorithm Testing](https://www.nist.gov/pml/sensor-science/dimensional-metrology/algorithm-testing)
provides practice points with reference fits. They verify the corresponding numerical
fit, not the camera and not the whole measurement chain; the data is not included in
Screph. Physical accuracy needs a separately measured artifact and an uncertainty budget,
not a reference computed by the same algorithm under test.

Verified locally: the existing rectangle/circle owner recipes and an original analytical
example of short-arc sensitivity. Neither EdgesSubPix nor the NIST practice dataset is
qualified. This skill adds no new fitting backend.
