"""Inert authored display companions, separate from the original recording."""
from dataclasses import dataclass

from .contracts import digest_text


@dataclass(frozen=True)
class RecordedReplyDisplay:
    locale: str
    prompt: str
    answer: str
    source_recording_sha256: str
    source_prompt_sha256: str
    source_answer_sha256: str
    companion_sha256: str

    def verify_source(self, reply):
        if (self.source_recording_sha256 != reply.sha256
                or self.source_prompt_sha256 != digest_text(reply.prompt)
                or self.source_answer_sha256 != digest_text(reply.answer)):
            raise ValueError("Translated display does not match the verified recording")

    def evidence(self):
        return dict(mode="authored_translation", locale=self.locale,
                    original_agent_output=False, companion_sha256=self.companion_sha256,
                    source_recording_sha256=self.source_recording_sha256,
                    source_prompt_sha256=self.source_prompt_sha256,
                    source_answer_sha256=self.source_answer_sha256,
                    displayed_prompt_sha256=digest_text(self.prompt),
                    displayed_answer_sha256=digest_text(self.answer))
