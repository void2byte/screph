# Saved Project of the Canvas Demonstration

`project/canvas_tutorial.json` is the description of a real project saved and
reopened by the `demo.canvas-project` demonstration on 26 September 2026,
tour `tour-ff114f49`. All ten Canvas steps passed. Reopening
confirmed restoration of geometry, pixels, CV results and relations without
changing the canonical project. The supplied CV modules were checked against the current
generator. The provenance is in `manifest.json`; the SHA-256 of the Canvas report is
`991e96147836d71977a87adf4b8a3da63314f012718756bd7137a4212e1d9a29`.
All ten passed steps and the report SHA-256 were added to provenance through the
standard `freeze_project`. The original runtime snapshot has manifest SHA-256
`6d7555a7df7eeab1ffa2c732d7baf3ed0ebe30b1328b3a699e4b9d49676184ee`;
The provenance of the original run is kept in the bundled manifest. On 1 October 2026
the timeline state was recreated by the standard writer in format v4 (`kind=media`),
then the index was republished through `freeze_project`. This is a format
update, not a new run of the ten steps; it is noted in `timeline_format_update`.
Later the delivered CV modules and the project documents were rebuilt by the standard
writers from the current method sources, and diagnostic paths of the recording computer
were replaced by a neutral location; this is noted in `cv_export_refresh`.

The annotation, images, masks and CV results of the original run are kept here;
only the neutral paths and the generated files named above differ from it.
Three images were created by the own generator `guided_tour/fixtures.py` and
copied from the inputs of the same run. There is no ready `main.py` program.
Local editor sessions, locks and settings are not included in the copy. A separate
demonstration uses portable `test-images` files and relative links of the canonical
project, without accessing the diagnostic paths.

`demo.program-overview` and `demo.project-code` check the index and create a new
working copy. The overview opens program panels without code generation. Each
subsequent Canvas demonstration publishes its own `saved-project/manifest.json`
and pointer in the lab workspace. Such an index can be chosen in the demonstrations
panel or with the `saved_project_path` parameter.

This example should be updated from successfully completed ten Canvas steps through
`guided_tour.saved_project.freeze_project`, together with its `cv_records`, inputs and
provenance. Do not edit JSON, CV code or masks by hand: checksums are bound to
their exact bytes. `.gitattributes` turns off line ending conversion.
In the build manifest, the Python files are listed separately: they are source data for the
agent and the program, not importable application modules.
