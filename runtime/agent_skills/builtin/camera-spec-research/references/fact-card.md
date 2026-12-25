# Equipment information card

This is the skill's reasoning and report format, not a registered project schema
and not a calibration profile. `camera.record_fact` has its own fields and refuses
any others: convert the card as described in "Saving to Screph" below.

## Identity and origin

Separate the camera body, sensor, lens, adapter/mount and image mode.
For each statement keep:

| Field | Meaning |
| --- | --- |
| `field`, `value`, `unit` | Name, value and unit; unknown is null, not zero |
| `kind` | `observed`, `user_reported`, `manufacturer_spec`, `factory_calibration`, `derived_estimate`, `measured_calibration` |
| `status` | `confirmed`, `candidate`, `conflicting`, `unknown`; confirmed refers to the stated source, not to metrological accuracy |
| `source` | Document URL or a permitted reference to an attachment; page/table/image region |
| `revision`, `checked_at` | Source edition and date of the actual reading |
| `scope` | Exact model/revision/unit, lens, resolution, mode and conditions |
| `uncertainty` | Ambiguous characters, estimate from a graph, assumptions, conflict; without an invented confidence percentage |

`measured_calibration` is allowed only with a reference to a real result
of a numerical solver and its inputs; this research skill does not create it.
`factory_calibration` requires a manufacturer's document/file, not a
"focal length" table from an advertising page.

Minimum result: identity, known stream geometry, significant
facts, conflicts, unknowns, a conclusion on whether the next step is possible.
Do not require all fields to be filled in before the user can shoot.

## Saving to Screph

The `fact` object of `camera.record_fact` is described in `SKILL.md`. Convert the
card fields as follows:

| Card | `fact` |
| --- | --- |
| `field`, `value`, `unit` | The same fields |
| `kind`: `observed`, `user_reported` | `origin`: `user_observation` |
| `kind`: `manufacturer_spec`, `factory_calibration` | `origin`: `manufacturer_document` if the document was read through `camera.research_read`, otherwise `user_observation` |
| `kind`: `derived_estimate` | `origin`: `estimate` |
| `kind`: `measured_calibration` | Not saved as a fact |
| `status`: `unknown` | `origin`: `unknown` |
| `source` | `url`, `source_sha256`, `locator`, `excerpt` |
| Model, revision and lens from `scope` | `variant` |
| Other `status` values, `revision`, `checked_at`, the rest of `scope`, `uncertainty` | `limitations` |

The matrix K and coefficients D from a factory file are not saved as facts either:
the file is an import candidate.

## What to check in documents

- Sensor size: active width/height in mm or pixel pitch in µm and the number of
  active pixels. An optical format "1/2.3 inch" is not a diagonal in inches.
- Focus: the real f in mm, not the 35 mm equivalent; changing focus may change
  the geometry. A non-interchangeable body does not guarantee a non-interchangeable
  lens.
- FOV: horizontal/vertical/diagonal, mode, distortion and correction. Estimating
  fx = W / (2 tan(HFOV/2)) needs a rectilinear projection and a suitable width W.
  For fisheye this formula is generally not applicable.
- fx ≈ f / pixel_pitch requires one unit of length and a known effective
  pixel pitch of the current image; resize/binning change the ratio.
  This gives an initial approximation with explicit assumptions.
- Photo of a table: check commas/points, signs, µm/mm, column header,
  range and model variant. One confirmation of a doubtful field is more useful
  than a request to retype the whole datasheet.
- Graph: axes, units, legend, resolution/focus/wavelength; do not reconstruct
  exact coefficients from a blurred curve. A tabulated factory value is better
  than digitizing an illustration.
- EXIF: a hint about the model/mode, not proof that the frame is unchanged.
  Rotation, crop, electronic stabilization and correction could have happened later.

## Factory calibration file

Check the formal model type, named coefficients and their order, source image size,
raw/rectified state, coordinate system, length units and clock. For stereo also check
the camera order and the direction of the transform. Do not copy coefficients
between Brown, OpenCV fisheye and unified/omni just because the array lengths match.
Import must not execute code, run an SDK or write to device memory.

## Example decisions

- "4K camera, 120° wide angle": there is not enough data for K/D; collection
  with a target can continue. Clarify the optics/mode only when the
  available solver or the compatibility of a ready-made profile depends on it.
- The nameplate shows the body, the lens has no marking: the body is confirmed,
  the lens is unknown; do not take the f of the standard kit without grounds.
- Two datasheets with different pixel pitch were found: keep both sources and
  check the revision/sensor, do not average the values.
- No web tool: say so once, use the attached document;
  do not present a list of recommended search queries as a completed search.
