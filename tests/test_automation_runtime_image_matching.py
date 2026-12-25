"""Public passive matching contract, independent of capture and input."""
from __future__ import annotations

import numpy as np
import pytest

from automation_runtime import match_template_image


def test_public_match_reports_source_local_rect_and_preserves_ambiguity():
    rng = np.random.default_rng(42)
    template = rng.integers(0, 256, (12, 14, 3), dtype=np.uint8)
    image = np.zeros((70, 90, 3), dtype=np.uint8)
    image[10:22, 15:29] = template
    result = match_template_image(image, template)
    assert result["matches"][0]["rect"] == [15, 10, 14, 12]
    assert result["matches"][0]["score"] >= .99
    assert result["best_score"] >= .99
    image[45:57, 60:74] = template
    duplicate = match_template_image(image, template)
    assert len(duplicate["matches"]) == 2
    assert {tuple(match["rect"]) for match in duplicate["matches"]} == {
        (15, 10, 14, 12), (60, 45, 14, 12)}
    assert match_template_image(np.zeros_like(image), template)["matches"] == []


def test_public_match_supports_gray_and_rejects_invalid_inputs():
    gray = np.random.default_rng(3).integers(0, 256, (30, 40), dtype=np.uint8)
    result = match_template_image(gray, gray[5:17, 8:22])
    assert result["matches"][0]["rect"] == [8, 5, 14, 12]
    for kwargs in ({"threshold": float("nan")}, {"threshold": -1}, {"nms_iou": 1.1},
                   {"top_k": 0}, {"top_k": 501}):
        with pytest.raises(ValueError):
            match_template_image(gray, gray[:10, :10], **kwargs)
    with pytest.raises(TypeError):
        match_template_image(gray.astype(np.float32), gray)
    with pytest.raises(TypeError):
        match_template_image(gray, gray, top_k=True)
    with pytest.raises(ValueError):
        match_template_image(gray[:, :0], gray)
    with pytest.raises(ValueError):
        match_template_image(np.zeros((5, 5, 4), dtype=np.uint8), gray)
