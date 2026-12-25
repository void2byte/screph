"""Interruption outcomes shared by Qt jobs and headless execution; no Qt import."""

from __future__ import annotations


class JobCancelled(RuntimeError):
    pass


class JobDeadlineExceeded(RuntimeError):
    pass
