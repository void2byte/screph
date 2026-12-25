"""Explicit local author launcher profile; portable CV packages contain no host paths."""

from __future__ import annotations

import json

from .settings_schema import RosConfig


def author_launch_profile(config: RosConfig) -> bytes:
    """Serialize only the user-selected command, never project or provider state."""
    payload = (json.dumps({
        "schema": "screph.ros.author-launch.v1",
        "executable": config.screph_executable or "Screph",
        "arguments": list(config.screph_arguments),
    }, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    # The external reader has the same finite bound; JSON escaping can exceed
    # the raw UTF-8 argv budget for otherwise permitted control characters.
    if len(payload) > 65536:
        raise ValueError("Author launch profile exceeds size limit")
    return payload
