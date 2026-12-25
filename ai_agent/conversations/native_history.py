"""Admission for persisted images replayed by an external agent engine."""

from PySide6.QtCore import QCoreApplication

from ..chat.transient_images import IMAGE_MODES


class NativeHistoryError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def takes_images(settings, backend_id: str) -> bool:
    """Whether the settings let new images go to this engine: one with a history of its own keeps them there."""
    return (settings.allow_images and settings.context_payload_mode in IMAGE_MODES
            and (backend_id not in {"codex", "openhands"}
                 or settings.attachment_retention_mode == "full_project_artifacts"))


def history_needs_consent(row) -> bool:
    """The engine repeats images which no message has brought: the person allows that for every request."""
    return bool(row["backend_id"] in {"codex", "openhands"} and row["native_thread_id"]
                and row["native_has_images"] is True and not row["native_images_sent"])


def require_image_history_access(row, request, policy, *, vision: bool, new_images: bool = False):
    """``new_images``: ``prepare_image_payload`` has taken only those the person allowed."""
    if row["native_thread_id"] and row["native_has_images"] is None:
        raise NativeHistoryError("native_history_policy_unknown")
    if not (row["native_has_images"] or new_images):
        return
    attachment = request.as_dict()["attachment_context"]
    if (not policy.allow_images
            or policy.default_payload_mode not in IMAGE_MODES or attachment.get("mode") not in IMAGE_MODES
            or row["native_has_images"] and not row["native_images_sent"]
            and policy.require_artifact_consent and not policy.artifact_consent_granted):
        raise NativeHistoryError("native_image_consent_required")
    if attachment.get("metadata", {}).get("attachment_retention_mode") != "full_project_artifacts":
        raise NativeHistoryError("native_image_retention_required")
    if not vision:
        raise NativeHistoryError("unsupported_modality")


def history_error_answer(code):
    if code == "native_history_policy_unknown":
        return QCoreApplication.translate("AgentNativeHistory", "Состав старой истории агента не проверен. Создайте новый диалог; журнал Screph сохранён.")
    if code == "native_image_consent_required":
        return QCoreApplication.translate("AgentNativeHistory", "В истории этого диалога есть изображения. Для продолжения разрешите их повторную отправку или создайте новый диалог без изображений.")
    return None


def native_history_consent_notice():
    return QCoreApplication.translate("AgentNativeHistory", "В истории этого диалога сохранены изображения. Разрешить повторно передать их модели в текущем запросе?")
