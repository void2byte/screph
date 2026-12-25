from types import SimpleNamespace

from screen_selector.selector.ui.authoring.menu.labels import LabelsMenuActions
from screen_selector.selector.ui.authoring.menu.mutations import MutationsMenuActions
from tests.test_canvas_branch_visibility import _branch


def test_hide_tree_command_hides_owned_features_like_the_eye_icon(qtbot):
    canvas, root, child, feature, hidden_feature, unrelated, history = _branch(qtbot)
    refreshes = []
    context = SimpleNamespace(
        canvas=canvas,
        view=None,
        selection_manager=SimpleNamespace(elements=canvas.elements_cache),
        refresh_element_tree=lambda: refreshes.append(True),
    )
    menu = MutationsMenuActions(context, LabelsMenuActions(context), None, None)

    menu._set_elements_visibility([root.id], False)

    assert canvas.hidden_element_ids == {root.id, child.id}
    assert canvas.hidden_feature_ids == {feature.id, hidden_feature.id}
    assert unrelated.id not in canvas.hidden_feature_ids
    assert history.stack.count() == 1
    assert refreshes

    menu._set_elements_visibility([root.id], True)

    assert not canvas.hidden_element_ids
    assert not canvas.hidden_feature_ids
