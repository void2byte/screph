"""CV-owned source delivery and differential verification public boundary."""

from .contracts import CVCodeBundle, CVCodeError, CVCodeIssue, CVCodeSubject, CVPortablePlan, capture_subject
from .compiler import compile_subject
from .emitter import generate_bundle
from .project_subjects import capture_project_subjects
from .verification import CVVerificationService, compare_outputs, create_verification
from .materialization import materialize_code_files, materialize_bundle

__all__ = ["CVCodeBundle", "CVCodeError", "CVCodeIssue", "CVCodeSubject", "CVPortablePlan", "capture_subject", "capture_project_subjects", "compile_subject", "generate_bundle", "CVVerificationService", "compare_outputs", "create_verification", "materialize_code_files", "materialize_bundle"]
