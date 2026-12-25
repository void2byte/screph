"""Helper and storage data contracts must not require a graphical runtime."""

from pathlib import Path
import subprocess
import sys


def test_feedback_core_imports_without_qt_or_application_owners():
    script = '''
import importlib.abc, sys
class RejectUI(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'PySide6', 'gui', 'auth', 'screen_selector', 'ide_interaction'}:
            raise AssertionError('Unexpected owner import: ' + fullname)
sys.meta_path.insert(0, RejectUI())
from feedback import FeedbackDraft, FeedbackStore
from feedback.agent_message import agent_message
from feedback.submission import Submission
from feedback.delivery_store import DeliveryStore
from feedback.media_submission import MediaSubmission
from feedback.media_store import MediaBlobStore
from ui_common.context_picker.contracts import ContextEnvelope
assert FeedbackDraft().context == ContextEnvelope()
'''
    result = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).parents[1],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
