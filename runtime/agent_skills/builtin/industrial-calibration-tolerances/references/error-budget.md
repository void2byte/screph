# Calibration, coordinate transfer and tolerance decision

## Traceable measurement chain

Keep separately raw raster → distortion correction → ROI/resize → plane transform →
geometric measurement. For each mapping, state the direction, source/target space, units
and revision. Image remap often uses an inverse mapping for sampling, whereas feature
coordinates require the forward one. H does not replace radial distortion.

[Discorpy, methods](https://discorpy.readthedocs.io/en/latest/tutorials/methods.html)
distinguishes forward/backward models and notes the uncertainty of scale after
perspective correction. A rectified grid does not yet define mm. The page explains the
mechanism; it was read on 2026-10-04 in the mutable `latest` version. Discorpy is not
installed in Screph.
In Screph, put an already justified scale or transform into the plan's `SpatialContract`.
The runtime applies it together with the ROI offset; do not apply either of them again.

## Uncertainty and fitness

For L=s·d, first estimate the error of edge localization and of scale. The formula
`u(L)^2 = d^2 u(s)^2 + s^2 u(d)^2` assumes independence; with correlation,
`2*d*s*cov(s,d)` is added. This is only part of the budget. Distortion, a wrong plane,
reference deformation, temperature, blur and mount displacement can give a bias that this
formula does not remove.

[mrcal projection uncertainty](https://mrcal.secretsauce.net/uncertainty.html)
separates sampling error and model error: a forecast of sampling uncertainty does not
cover a wrong model. A small training residual is not enough to verify calibration. Check
independent dimensions over the whole working field, at the required distances and after
a change of optics/focus/resolution; store worst regions and rejections. mrcal is not
installed and its covariance was not computed here.

## Decision on size

`check_tolerance` compares an available measurement with inclusive lower and upper
bounds. It does **not** compute uncertainty and does not implement a guard band.
In the report, separate its `passed` from a qualified domain decision.
If the task requires a guard band, agree in advance on the rule, coverage factor, source
of U and permissible risk; do not present an arbitrary U as a certificate.

Example of a conservative rule for a result interval [x−U,x+U]: entirely inside [lo,hi] →
accept; entirely outside → reject; crossing a bound → indeterminate. With unknown U this
rule is not applicable. This is a proposed contract of a future decider, not a hidden
change of `check_tolerance` and not a universal norm. A decision stores value, units,
bounds, U/unknown, rule_id, calibration revision, source/recipe identity and evidence.

The local check covers the conversion of sizes by the current owner and its asymmetric
tolerances. Physical calibration, guard-band policy and production uncertainty remain
separate tasks; a successful CV run does not confirm them.
