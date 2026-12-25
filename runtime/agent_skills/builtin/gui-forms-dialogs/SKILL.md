---
name: gui-forms-dialogs
description: Classify visible states of fields and controls by local features and label/value/container relations; define verifiable transitions.
---

# Forms, menus and dialogs

1. Localize the active container of the form/menu/modal before working with its controls; separate label/value/placeholder/helper/error.
2. Read [the local classifiers](references/form-states.md), including label assignment and the independent checked/focus/disabled/loading/occluded axes.
3. Check the operation contracts through `cv.list_available_methods` and `cv.describe_operation`. Prepare a state table: for each control list its states, the features of each state and the conditions for unknown.
4. For Code define an independent precondition and postcondition of each transition. Check the disabled, loading and overlay cases and similar buttons behind the active container.

Changes go through the Canvas/CV owner, the attached `image_id`, source/revision guards and the task's active policy. External sources describe algorithms, not available tools or permission to install a backend.
