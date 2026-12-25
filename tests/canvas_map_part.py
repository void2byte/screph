"""The part of the project map around the open frame, for the tests that are about it.

The program shows the whole map until the user chooses otherwise. Import ``part_of_map`` into a
test module: every map opened there starts with the other choice of the gear.
"""

import pytest

from screen_selector.selector.ui.canvas.project_map.appearance import MapAppearance


@pytest.fixture(scope="module", autouse=True)
def part_of_map():
    stored = MapAppearance.from_payload
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(MapAppearance, "from_payload", lambda payload: stored({"extent": "part", **(payload or {})}))
        yield
