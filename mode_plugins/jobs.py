"""Public plugin facade for the application's existing Qt job owner.

No second scheduler or lifecycle is introduced. See the agent plugin SDK.
"""
from runtime.qt_jobs import (
    CancellationToken, JobCancelled, JobDeadlineExceeded, JobError, JobErrorCode,
    JobRequest, JobResource, JobResult, JobStatus, QtJobController,
)

__all__ = [
    "CancellationToken", "JobCancelled", "JobDeadlineExceeded", "JobError",
    "JobErrorCode", "JobRequest", "JobResource", "JobResult", "JobStatus",
    "QtJobController",
]
