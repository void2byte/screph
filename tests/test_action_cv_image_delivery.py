from types import SimpleNamespace

import pytest
from PIL import Image

from llm.core.errors import LLMError, LLMNotConfiguredError
from screen_selector.cv.action_consumer.llm.litellm_client import ActionCvLiteLlmClient, build_visual_attachment
from screen_selector.cv.action_consumer.llm.request_builder import ActionLlmImageRef, ActionLlmLabelingRequest
from vision.auto_tune.config import LLMSettings


def request(paths):
    return ActionLlmLabelingRequest("r", "a", "bundle", "test", "test", "system", "user",
        tuple(ActionLlmImageRef("before" if i == 0 else "after", str(i), str(path)) for i, path in enumerate(paths)))


@pytest.mark.parametrize("corrupt", [False, True])
@pytest.mark.parametrize("multiple", [False, True])
def test_missing_or_corrupt_frame_cannot_silently_become_text_or_partial_image_request(tmp_path, corrupt, multiple):
    good, bad = tmp_path / "good.png", tmp_path / "bad.png"
    Image.new("RGB", (20, 20)).save(good)
    if corrupt:
        bad.write_bytes(b"invalid image")
    with pytest.raises(LLMError) as caught:
        build_visual_attachment(request([good, bad] if multiple else [bad]))
    assert caught.value.code == "invalid_image"


def test_invalid_role_is_rejected_before_creating_contact_sheet(tmp_path, monkeypatch):
    client = ActionCvLiteLlmClient(llm_settings=LLMSettings(), profile_service=SimpleNamespace(), runtime=SimpleNamespace())
    def reject_role():
        raise LLMNotConfiguredError("No CV profile")
    monkeypatch.setattr(client, "_cv_role_selection", reject_role)
    monkeypatch.setattr("screen_selector.cv.action_consumer.llm.litellm_client.build_visual_attachment",
                        lambda *args, **kwargs: pytest.fail("Do not create an orphan attachment before profile validation"))
    with pytest.raises(LLMNotConfiguredError):
        client.invoke_action_labeling(request([tmp_path / "missing.png"]))
