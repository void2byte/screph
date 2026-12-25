# Training Series "Pier — Night — Mountains"

Three original schematic illustrations were created by Screph code specifically for
this lesson. No photographs, third-party images, font files, models or
synthesized speech are used. The rasters are supplied under the repository terms.
The captions are drawn with the built-in Hershey primitives of the already used OpenCV.

Source: `application_test_lab.sequence_scene_demo.fixture.frame_pixels`.
Reproduction: `.venv/Scripts/python.exe -m application_test_lab.sequence_scene_demo.fixture --write`.
The generation command is intended only for the source checkout. All 13 PNGs,
the manifest, annotation and this notice are stored in Git and supplied through the
optional component `com.screph.boteye.demonstrations`. When the lesson starts,
the ready resources are read via `utils.app_paths.get_resource_root()`, checked
and copied into the demonstration's own working folder; the installation directory is not
changed. `manifest.json` fixes the order, sizes, SHA-256 of files and RGB pixels.
`ground_truth.json` sets the montage before computation: frames 0–3, 4–8 and 9–12.
Transitions are the first frame of a new scene: indices 4 and 9, numbers 5 and 10 in
Capture.

These are input images and independent annotation. There are no CV outputs, ready
observations, runs, experiments or quality metrics here. The lesson demonstrates
the effect of the interval between found boundaries on this series and does not measure
detector quality on natural video.
