"""Image challenges through real product adapters, never answers in prompts."""

import re
import secrets

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QImage, QPainter

from .llm_services import account_ready, selected, worker


def image_challenge(ex, name):
    answer = str(1000 + secrets.randbelow(9000))
    image = QImage(400, 160, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    painter.setPen(Qt.GlobalColor.black)
    painter.setFont(QFont("Arial", 64))
    painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, answer)
    painter.end()
    path = ex.output / (name + ".png")
    if not image.save(str(path)):
        raise RuntimeError("Could not write the synthetic visual challenge")
    return path, answer


def test_window_image(ex):
    from llm.ui.llm_test_window import run_test_request
    service, profile, model = selected(ex)
    yield from account_ready(ex, service, profile, model, image=True)
    path, expected = image_challenge(ex, "image")
    result = yield from worker(ex, lambda: run_test_request({
        "settings_manager": service.settings_manager, "profile_id": profile.id, "model_id": model,
        "system_prompt": "Read the attached image. Answer briefly.",
        "user_prompt": "Return only the four digits printed in the image.", "image_path": str(path),
    }, cancel_requested=lambda: ex.cancel_requested))
    ex.check("Test-window adapter sent image pixels", True, result["image_sent"], matches=result["image_sent"])
    ex.check("Answer is obtainable only from image pixels", expected, result["text"].strip(),
             matches=result["text"].strip() == expected)
    ex.final_evidence.update(image_path=str(path), provider_request_id=result["request_id"],
                             coverage="production LLM Test window request adapter; random pixel-only challenge")


def action_images(ex):
    from screen_selector.cv.action_consumer.llm.litellm_client import ActionCvLiteLlmClient
    from screen_selector.cv.action_consumer.llm.request_builder import ActionLlmImageRef, ActionLlmLabelingRequest
    service, profile, model = selected(ex, role="cv")
    yield from account_ready(ex, service, profile, model, image=True)
    for key, value in (("profile_id", profile.id), ("model_id", model)):
        ex.preserve_setting(f"llm.roles.cv.{key}", value)
    first, left = image_challenge(ex, "before")
    second, right = image_challenge(ex, "after")
    request = ActionLlmLabelingRequest(
        request_id=ex.output.name, action_id="synthetic", bundle_ref="synthetic", prompt_version="test",
        method_catalog_version="test", system_prompt="Read the provided visual attachment. Answer briefly.",
        user_prompt="Return the four large digits from the before tile and then the four large digits from the after tile, separated by a space. No other text.",
        image_refs=(ActionLlmImageRef("before", "frame-1", str(first)),
                    ActionLlmImageRef("after", "frame-2", str(second), primary=True)),
    )
    client = ActionCvLiteLlmClient(settings_manager=service.settings_manager, layout_root=ex.output)
    progress = []
    result = yield from worker(ex, lambda: client.invoke_action_labeling(
        request, cancel_requested=lambda: ex.cancel_requested, progress_callback=progress.append))
    actual = re.findall(r"\b\d{4}\b", result.text)
    ex.check("Action CV delivers both frames in their original order", [left, right], actual,
             matches=actual == [left, right])
    started = next(row for row in progress if row["event"] == "llm_transport_starting")
    from pathlib import Path
    ex.check("Temporary contact sheet is removed after delivery", False, Path(started["attachment"]).exists(),
             matches=not Path(started["attachment"]).exists())
    ex.final_evidence.update(image_paths=[str(first), str(second)], model=result.model,
                             coverage="production Action CV attachment composition and LLM client; synthetic prepared frames")
