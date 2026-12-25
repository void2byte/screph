# Provenance of the GUI1 dev and holdout Fixtures

The geometric layouts were created for this repository by the `generate.py` generator.
They contain no application screenshots, user data, external images,
fonts, icons, models or weights. The existing NumPy/OpenCV stack is used;
no new dependencies or third-party materials were added.
Provenance: original test materials of this Screph task. Their storage and
delivery are covered by the general terms of the repository; there is no separate
third-party license or permission for other people's screenshots here.

The generator draws source and template separately from primitives. The true number of
targets and the boxes are defined by component identity and layout coordinates before the
matcher is called. The second object of a duplicate differs in scale, contrast and a small
detail. No-match contains other and modified components.

36 dev scenes: 12 positive, 12 no-match, 12 duplicate; two families, two themes,
three DPI values. This is a small open set for development, with no claim of
being representative of real applications. The dev manifest keeps the historical
holdout plan as of stage1; the current preparation of the Qt set is described below
and is stored separately, without changing the frozen dev generator/manifest.

Reproduction from the repository root:

```powershell
.\.venv\Scripts\python.exe tests/fixtures/gui_template_target/generate.py --output-dir .tmp-py/gui1-dev/images
```

The output manifest keeps the generator version and hash, seed, library versions,
truth, shape and separate pixel/file hashes. Rasters are placed in a local
artifact directory; the repository only needs the generator and a small manifest.

Comparison on the same inputs and two separate Full HD stress/performance cases:

```powershell
.\.venv\Scripts\python.exe tests/fixtures/gui_template_target/benchmark.py --output-dir .tmp-py/gui1-dev
```

Each case/algorithm pair runs in a fresh process with one OpenCV thread.
`results.json` contains all decisions, truth, parameters, source hashes,
time and peak working set of the process (with the interpreter and input data).
`best_score_baseline` is a heuristic being deliberately tested, "best ≥ T ⇒ unique";
`ordinary_top20` shows a proxy based on the number of results. The ordinary operation does
not promise uniqueness or completeness. Perf/stress cases are not part of the 36 dev
or holdout ones. The runner uses the installed diagnostic `psutil`; adding it to the
product dependencies is not required.

## Independent Qt holdout

`holdout_qt.py` was created independently by an executor with a fresh context, without
access to the matcher, its results or the dev renderer. Only its own vector
QWidget/QPainter primitives; no external fonts, screenshots, icons or models.
Source/template are separate widgets and render calls. Truth is set before
rendering through component identities and placement; the source of labels is not the
matcher.

36 scenes: `ribbon_chip`/`split_badge`, light/dark, 100/150/200% physical scale,
12 positive, 12 no_match, 12 duplicate. No-match contains similar components
with changed distinguishing details; duplicate is two targets, one with changed
contrast. Dev families and geometry are not reused.

```powershell
.\.venv\Scripts\python.exe tests/fixtures/gui_template_target/holdout_qt.py --output-dir .tmp-py/gui1-holdout
```

The Qt/PySide6 renderer is forced offscreen and checks that there are no native
windows. The manifest `holdout_manifest.json` records shape/dtype/BGR, separate
SHA256 of the file and of the contiguous pixel bytes without row padding, seed, renderer
versions, generator/hash, identities and half-open physical bbox. The algorithmic pixel
digest has its own format; the byte hash of a fixture is not passed off as source identity.

`holdout_freeze.json` freezes the implementation/policy before these scenes were created.
Manifest SHA256 accepted for the single open evaluation:
`8ebc7664376e666458ae456d873997ffa0daede682d346cd0bb1f57900692a9d`.
The separate `evaluate_holdout.py` reuses three frozen stage1 paths,
checks all input hashes and forbids a repeated run in the same receipt
directory. Images, parameters and algorithms are not tuned after the outcomes.
The result and limitations are recorded in a separate research report;
preparing and reading PNGs does not by itself mean successful qualification.
