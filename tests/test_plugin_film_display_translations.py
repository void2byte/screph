"""A film must show the unchanged native dialogue in its own language."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from application_test_lab.plugin_authoring_film.localized_replies import display_reply
from application_test_lab.plugin_authoring_film.artifact_language import require_text_language


@pytest.mark.parametrize("locale,prompt,answer", [
    ("ru-RU", "Создай расширение", "Расширение создано"),
    ("en-US", "Create the extension", "The extension is ready"),
    ("zh-CN", "创建扩展", "扩展已创建"),
])
def test_exact_native_dialogue_is_preserved(locale,prompt,answer):
    ex=SimpleNamespace(parameters={"narration_locale":locale,"agent_recording_sha256":"a"*64})
    record={"authoring_locale":locale,"native_input":{"composer_prompt":prompt},"result":{"text":answer}}
    before=deepcopy(record)
    shown_prompt,shown_answer,receipt=display_reply(ex,record)
    assert (shown_prompt,shown_answer)==(prompt,answer) and record==before
    assert receipt["original_agent_output"] is True and receipt["display_translation"] is False
    assert receipt["native_recording_modified"] is False


@pytest.mark.parametrize("record_locale", [None,"ru-RU","zh-CN"])
def test_missing_or_cross_language_native_recording_is_rejected(record_locale):
    ex=SimpleNamespace(parameters={"narration_locale":"en-US","agent_recording_sha256":"a"*64})
    record={"authoring_locale":record_locale,"native_input":{"composer_prompt":"Create extension"},"result":{"text":"Done"}}
    with pytest.raises(ValueError,match="own language"):
        display_reply(ex,record)


def test_russian_documents_cannot_be_substituted_in_localized_films():
    for locale in ("en-US","zh-CN"):
        with pytest.raises(ValueError,match="Russian text remains"):
            require_text_language("# Report\nПроверено",locale,"AUTHORING_REPORT.md")
    with pytest.raises(ValueError,match="Chinese prose is absent"):
        require_text_language("# English report", "zh-CN", "AUTHORING_REPORT.md")
