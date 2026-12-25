"""Recorded source stays exact and counting needs independent geometric evidence."""
from hashlib import sha256
import csv
import json
from types import SimpleNamespace

import cv2
import pytest

from application_test_lab.applied_code_demo.content import SCENES
from application_test_lab.applied_code_demo.evidence import verify_outputs
from application_test_lab.applied_code_demo.source import extract_python, materialize
from tests.demo_photos import load_photo
from application_test_lab.applied_cv_demo.photo_contracts import CONTRACTS
from application_test_lab.applied_code_demo.window_cleanup import OwnedCodeWindowCleanup


def test_editor_cleanup_waits_for_production_async_destruction():
    class Window:
        alive = True
        requests = 0

        def close(self):
            self.requests += 1
            return False

    window = Window()
    cleanup = OwnedCodeWindowCleanup(valid=lambda target: target.alive)
    cleanup.bind(window)
    assert cleanup.poll() is False
    assert cleanup.poll() is False
    assert window.requests == 1
    window.alive = False
    assert cleanup.poll() is True


def test_editor_cleanup_never_accepts_another_workspace_owner():
    cleanup = OwnedCodeWindowCleanup(valid=lambda _: True)
    cleanup.bind(object())
    with pytest.raises(RuntimeError, match="another workspace"):
        cleanup.bind(object())


def test_editor_cleanup_without_an_opened_window_is_complete():
    cleanup = OwnedCodeWindowCleanup(valid=lambda _: True)
    assert cleanup.poll() is True


def test_recorded_python_is_extracted_without_editing_or_execution():
    source = "from pathlib import Path\n\nprint('recorded bytes')\n"
    assert extract_python("Записанный ответ.\n```python\n" + source + "```\n") == source


@pytest.mark.parametrize("answer", [
    "Описание без программы", "```python\nprint(1)\n```\n```python\nprint(2)\n```",
    "```javascript\nconsole.log(1);\n```", "```python\nimport urllib.request\n```",
    "```python\ninput('next')\n```", "```python\ndef broken(\n```",
])
def test_ambiguous_interactive_or_nonlocal_source_is_rejected(answer):
    with pytest.raises((ValueError, SyntaxError)):
        extract_python(answer)


def test_materialized_script_and_photo_preserve_the_recorded_bytes(tmp_path):
    asset = load_photo("coins")
    source = "import json\nprint('saved reply')\n"
    reply = SimpleNamespace(answer="```python\n" + source + "```", sha256="recording:one",
        inputs=({"kind": "image", "file": "applied_cv/coins.png",
                 "sha256": asset.provenance["sha256"], "size_bytes": asset.provenance["size_bytes"]},))
    package = materialize(reply, tmp_path / "workspace")
    assert package["script"].read_bytes() == source.encode("utf-8")
    assert sha256(package["photograph"].read_bytes()).hexdigest() == asset.provenance["sha256"]


@pytest.fixture
def published_photo_results(tmp_path):
    """Hand-marked verifier fixture, never a substitute for a demo execution."""
    asset = load_photo("coins")
    root = tmp_path / "workspace"
    (root / "images").mkdir(parents=True)
    (root / "results").mkdir()
    (root / "images" / "coins.png").write_bytes(asset.path.read_bytes())
    contract = CONTRACTS["coins"]
    row = {"file": "coins.png", "count": 12,
           "circles": [dict(x=x, y=y, r=r) for (x, y), r in zip(contract.centers, contract.radii)]}
    (root / "results" / "summary.json").write_text(json.dumps({"results": [row]}), encoding="utf-8")
    with (root / "results" / "counts.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["file", "count"])
        writer.writeheader()
        writer.writerow({"file": "coins.png", "count": 12})
    annotated = cv2.imread(str(asset.path))
    for circle in row["circles"]:
        cv2.circle(annotated, (circle["x"], circle["y"]), circle["r"], (0, 255, 0), 2)
    cv2.imwrite(str(root / "results" / "annotated-coins.png"), annotated)
    return root, asset.provenance["sha256"], row


def test_independent_verifier_accepts_each_hand_marked_coin(published_photo_results):
    root, digest, _ = published_photo_results
    evidence = verify_outputs(root, photo_sha256=digest)
    assert evidence["count"] == 12
    assert len(evidence["independent_geometry"]) == 12
    assert all(item["center_error_px"] == 0 for item in evidence["independent_geometry"])


def test_count_twelve_cannot_hide_wrong_geometry(published_photo_results):
    root, digest, row = published_photo_results
    row["circles"][0]["x"] += 100
    (root / "results" / "summary.json").write_text(json.dumps({"results": [row]}), encoding="utf-8")
    with pytest.raises(AssertionError, match="independently marked coin"):
        verify_outputs(root, photo_sha256=digest)


def test_json_without_an_annotated_photo_cannot_pass(published_photo_results):
    root, digest, _ = published_photo_results
    (root / "results" / "annotated-coins.png").write_bytes((root / "images" / "coins.png").read_bytes())
    with pytest.raises(AssertionError, match="retain the source photograph"):
        verify_outputs(root, photo_sha256=digest)


def test_csv_must_agree_with_json(published_photo_results):
    root, digest, _ = published_photo_results
    (root / "results" / "counts.csv").write_text("file,count\ncoins.png,11\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="CSV and JSON"):
        verify_outputs(root, photo_sha256=digest)


def test_code_scene_text_distinguishes_recording_and_execution():
    assert len(SCENES) == 6
    assert all(scene.narration and scene.speech_text for scene in SCENES)
    assert "записанный" in SCENES[0].speech_text
    assert "Выполним программу" in SCENES[2].speech_text
