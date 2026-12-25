"""Display the exact native dialogue in the film's original authoring language."""
from hashlib import sha256


def display_reply(ex, recording):
    locale = ex.parameters.get("narration_locale", "ru-RU")
    if locale not in {"ru-RU", "en-US", "zh-CN"} or recording.get("authoring_locale") != locale:
        raise ValueError("The film requires a native Agent recording in its own language")
    prompt = recording["native_input"]["composer_prompt"]
    answer = recording["result"]["text"]
    from .artifact_language import require_text_language
    require_text_language(prompt, locale, "native composer")
    require_text_language(answer, locale, "native response")
    digest = lambda text: sha256(text.encode("utf-8")).hexdigest()
    receipt = {"locale": locale, "original_agent_output": True, "display_translation": False,
               "source_recording_sha256": ex.parameters["agent_recording_sha256"],
               "source_prompt_sha256": digest(prompt), "source_response_sha256": digest(answer),
               "native_recording_modified": False}
    return prompt, answer, receipt
