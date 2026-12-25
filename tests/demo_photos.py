"""Photographs of the applied demonstrations for tests; a copy without them skips the test."""
from pathlib import Path

import pytest

from application_test_lab.applied_cv_demo import assets

PHOTOS = Path(__file__).resolve().parents[1] / "application_test_lab/fixtures/applied_cv"


def load_photo(key, *, root=None):
    if root is None and not any(PHOTOS.glob("*.png")):
        pytest.skip("the demonstration photographs are not part of this copy")
    return assets.load_photo(key, root=root)
