"""The live promotion journey must select the exact trained run in the GUI."""

from types import SimpleNamespace

from PySide6.QtWidgets import QComboBox

from application_test_lab.learning_training_scenario import LearningTrainingEvaluationExecution


def test_promoted_candidate_selection_uses_run_checkpoint_ref_and_digest(qtbot):
    combo = QComboBox()
    qtbot.addWidget(combo)
    candidate = SimpleNamespace(checkpoint_ref="runs/new/checkpoint.pt", checkpoint_digest="sha256:new")
    older = SimpleNamespace(checkpoint_ref="runs/old/checkpoint.pt", checkpoint_digest="sha256:old")
    same_weights_other_run = SimpleNamespace(
        checkpoint_ref="runs/old/checkpoint.pt", checkpoint_digest="sha256:new"
    )
    promoted = SimpleNamespace(checkpoint_ref=candidate.checkpoint_ref,
                               checkpoint_digest=candidate.checkpoint_digest)
    combo.addItem("Older model", older)
    combo.addItem("Same weights from another run", same_weights_other_run)
    combo.setCurrentIndex(0)
    panel = SimpleNamespace(promoted_combo=combo)

    assert LearningTrainingEvaluationExecution._select_promoted_candidate(panel, candidate) is None
    assert combo.currentIndex() == 0

    combo.addItem("New run", promoted)
    assert LearningTrainingEvaluationExecution._select_promoted_candidate(panel, candidate) is promoted
    assert combo.currentIndex() == 2
