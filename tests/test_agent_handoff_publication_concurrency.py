from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from ide_interaction.agent_handoff_v2.snapshot import publish_generation, validate_published_generation
from tests.test_agent_handoff_v2 import _write_project


def test_concurrent_publishers_cannot_replace_each_others_pointer(tmp_path):
    project = _write_project(tmp_path)
    pointer_written, release_first, second_started, second_wrote = (Event() for _ in range(4))

    def hold_pointer(stage):
        if stage == "after_pointer_replace":
            pointer_written.set()
            assert release_first.wait(5)

    def second():
        second_started.set()
        return publish_generation(project, failure_injector=lambda stage:
                                  second_wrote.set() if stage == "after_pointer_replace" else None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(publish_generation, project, failure_injector=hold_pointer)
        try:
            assert pointer_written.wait(5)
            other = pool.submit(second)
            assert second_started.wait(5)
            assert not second_wrote.wait(0.3)
        finally:
            release_first.set()
        generations = (first.result(timeout=5), other.result(timeout=5))
    assert generations[0].manifest.generation_id != generations[1].manifest.generation_id
    for generation in generations:
        assert validate_published_generation(generation) == generation


def test_failed_publisher_releases_os_authority(tmp_path):
    project = _write_project(tmp_path)
    def fail(stage):
        if stage == "before_pointer_replace":
            raise RuntimeError("publication interrupted")
    with pytest.raises(RuntimeError, match="publication interrupted"):
        publish_generation(project, failure_injector=fail)
    assert validate_published_generation(publish_generation(project))
