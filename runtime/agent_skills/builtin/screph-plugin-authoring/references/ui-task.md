# UI subtask in Screph Code

A UI subtask is part of the result the user asked for. It describes
files and acceptance criteria in the chosen Code workspace. Writing `UI_TASK.md`
does not create a model turn, a child session or a payment.

To start a separate executor, you need a real published Code tool that the current
task and its policy permit. Take its name and arguments from the current catalog.
If there is no such tool, the current executor performs this stage itself and says exactly that.

If the package already has `UI_TASK.md`, keep the objective written there and add the
missing details.

Pass to the executor:

- The path of the external package and the exact CDK artifact and version; the available
  operation IDs, surfaces, services and limitations of the target host.
- The user scenario and states: empty source, readiness, preview,
  Apply, busy, cancellation, stale, error, unavailable owner and terminal result.
- Data and coordinates: full source or ROI, color order, origin and scale,
  project/source identity, revision and observation time where required.
- An isolated write area and the contract between the UI and the domain model.
- Checks of mounting, reopening, retranslation, resize, accessibility,
  preservation of hidden state, a single Apply/Undo and shutdown/drain.

Do not pass immutable project artifacts as working sources. Do not copy
secret settings, credentials, live lease tokens or screenshots without permission.
Working files received from the UI executor go through the same change review and conflict
handling of Code. Do not introduce a separate task queue, polling of model turns or your own
process supervisor for the sake of a UI.

If existing controls need to be hidden, use only the named
surfaces that the current host publishes. On exit the overlay must restore the
hidden, collapsed or open state chosen by the user and the availability set by the owner.
Do not invent surface IDs and do not search for widgets by objectName. Your own UI may create
ordinary QWidget/QAction within the published slots of its host.
