# Real Sequence for Checking the Built-in Agent

LASIESTA **O_CL_01**, authors C. Cuevas, E. M. Yáñez and N. García,
Grupo de Tratamiento de Imágenes, Universidad Politécnica de Madrid.
The [original source](https://www.gti.ssr.upm.es/data/LASIESTA/) licenses the whole set,
including source frames and annotation, under
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
Checked 30 September 2026. Publication:
[LASIESTA, CVIU 152 (2016), 103–117](https://doi.org/10.1016/j.cviu.2016.08.005).
The authors are not presented as participants or endorsers of Screph.

Only a reproducible link and the notice are in Git. The archive and frames
are downloaded separately with a command from the repository root:

```powershell
.\.venv\Scripts\python.exe scripts/dev/prepare_agent_sequence_fixture.py --download --output .tmp-py/temporal-car-fixture
```

For an already downloaded archive, pass `--archive PATH` instead of `--download`.
The size, SHA-256, archive member names and image dimensions are checked.
The existing Windows `tar` is required; no new packages are installed.

The source frames **150–209** were selected, with no pixel changes or thinning.
The first 20 are intended for tuning the solution by the agent; the next 40 are for
checking after the workflow is fixed. The car first enters the frame partially,
passes behind a pole and then leaves. The agent chooses the initial box and method.

`input/sequence.json` contains only the frames and their identifiers. `evaluator/`
contains reference masks and derived boxes of the visible part of the object; it must not
be imported into Canvas, the timeline, chat attachments or the workspace available to
the agent. Only explicitly attached tuning frames may be passed to the model. After the
workflow is fixed, the checker starts a new causal processing from the beginning and
evaluates indices 20–59. Predictions do not substitute observations. If after the
check the solution is refined based on its errors, this fragment becomes development
material and is no longer an independent check.

Data changes: selection of a continuous fragment; derivation of rectangles from the red
mask of a constant object ID. Boxes have the format `[x, y, width, height]` in
`source_image_px`, with an exclusive right/bottom edge. Gray uncertain
pixels are not included in the box; the hidden part of the car is not invented. Derived
data keep CC BY-SA 4.0. When distributing them, keep the attribution,
the license link and the description of changes; Screph code has a separate license.

This is a check of tracking continuation in one public scene, not proof of
generalization or of the absence of these images in the model's pretraining. Preparing the
fixture also does not mean that the built-in agent was run successfully.
