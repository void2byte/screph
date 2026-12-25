from types import SimpleNamespace as NS

import pytest

from application_test_lab.canvas.cv_dirty_scope import CVParameterDirtyScope
from application_test_lab.journeys.base import PrerequisiteUnavailable


def test_foreign_dirty_roi_blocks_without_mutating_its_state():
    roi = object()
    panel = NS(_params_dirty=True, last_roi=roi)
    with pytest.raises(PrerequisiteUnavailable):
        CVParameterDirtyScope(panel)
    assert panel._params_dirty and panel.last_roi is roi


@pytest.mark.parametrize("original", [False, True])
def test_owned_changes_and_restoration_callbacks_restore_original_edit_state(original):
    panel = NS(_params_dirty=original, last_roi=None,
               context_ports=NS(jobs=NS(is_running=False)))
    scope = CVParameterDirtyScope(panel)
    panel._params_dirty = not original
    scope.restore()
    assert panel._params_dirty is original


def test_running_worker_prevents_restoring_over_its_edit_state():
    panel = NS(_params_dirty=False, last_roi=None,
               context_ports=NS(jobs=NS(is_running=False)))
    scope = CVParameterDirtyScope(panel)
    panel._params_dirty = True
    panel.context_ports.jobs.is_running = True
    with pytest.raises(RuntimeError, match="работает обработка"):
        scope.restore()
    assert panel._params_dirty is True
