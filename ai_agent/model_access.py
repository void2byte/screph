"""Can an executor of the Screph agent answer now, and in what words to say why not."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from llm.core.access import direct_profile_requires_key
from llm.core.errors import LLMNotConfiguredError
from llm.core.profiles import LLMProfileService
from runtime.agent_hosts.codex.errors import CodexError
from runtime.agent_hosts.codex.settings import selected_source

from .backends.contracts import CODEX, OPENHANDS, BackendDescriptor

READY, UNCHECKED, REFUSED = "ready", "unchecked", "refused"
translate = QCoreApplication.translate


@dataclass(frozen=True)
class ModelAccess:
    """``UNCHECKED``: only ``ChatGPTAccountService.refresh`` can tell. ``account``: the models are of ChatGPT."""

    state: str
    text: str
    account: bool = False
    failed: bool = False  # the check itself did not succeed: another one may

    @property
    def issue(self) -> str:
        """Only show a problem outside the dialogue, never a successful sign-in's email."""
        return "" if self.state == READY else self.text


def model_access(settings, backend: BackendDescriptor, *, source: str = "", profile_id: str = "",
                 role: str = "agent") -> ModelAccess:
    """Reads only what is known already. ``source`` and ``profile_id``: those of a dialogue, else the chosen ones."""
    try:
        return _read(settings, backend, source, profile_id, role)
    except Exception:
        logging.getLogger(__name__).exception("Could not check the model connection for %s", backend.id)
        return ModelAccess(UNCHECKED, translate("ScrephAgentGroup", "Не удалось проверить подключение к модели."))


def _read(settings, backend: BackendDescriptor, source: str, profile_id: str, role: str) -> ModelAccess:
    if backend is CODEX:
        if (source or selected_source(settings)) != "chatgpt":
            return ModelAccess(READY, translate("ScrephAgentGroup", "Модели Codex берутся из OpenCodex."))
        return _account_access(settings)
    profiles = LLMProfileService(settings)
    try:
        profile, model_id = profiles.resolve_profile_and_model(profile_id=profile_id, feature=role)
    except LLMNotConfiguredError:
        if profile_id or profiles.get_role_profile_id(role):
            text = translate("ScrephAgentGroup",
                             "Подключение к модели, выбранное для агента, отключено, удалено или повреждено.")
        else:
            text = translate("ScrephAgentGroup", "Подключение к модели для агента не выбрано.")
        return ModelAccess(REFUSED, text)
    if profile.kind == "chatgpt":
        if backend is OPENHANDS:
            return ModelAccess(REFUSED, translate(
                "ScrephAgentGroup",
                "Для агента выбрано подключение ChatGPT, а OpenHands работает только с ключом API."))
        return _account_access(settings)
    state = REFUSED
    if profile.kind == "direct" and not direct_profile_requires_key(profile, model_id):
        state, text = READY, translate("ScrephAgentGroup", "Подключение «{name}»: ключ не нужен.")
    elif profile.kind == "proxy" and not profile.api_base:
        text = translate("ScrephAgentGroup", "Подключение «{name}»: адрес сервера не задан.")
    elif not profiles.profile_has_api_key(profile.id):
        text = translate("ScrephAgentGroup", "Подключение «{name}»: ключ API не задан.")
    else:
        state, text = READY, translate("ScrephAgentGroup", "Подключение «{name}»: ключ API сохранён.")
    return ModelAccess(state, text.format(name=profile.label or profile.id))


def _account_access(settings) -> ModelAccess:
    from llm.core.chatgpt import get_chatgpt_service

    unknown = translate("ScrephAgentGroup", "Не удалось проверить вход в ChatGPT ({code}).")
    try:
        service = get_chatgpt_service(settings)
    except CodexError as exc:
        return ModelAccess(REFUSED, unknown.format(code=exc.code), account=True)
    state = service.snapshot
    if service.runtime_error == "runtime_disabled":
        text = translate("ScrephAgentGroup",
                         "Компонент Codex для аккаунта ChatGPT отключён в разделе «Компоненты и среды».")
    elif service.runtime_error in {"runtime_incompatible", "unsupported_platform"}:
        text = translate("ScrephAgentGroup",
                         "Компонент Codex для аккаунта ChatGPT не подходит для этого компьютера.")
    elif service.runtime_error or not state.authenticated and not Path(service.executable).is_file():
        # The application Codex of the person is another copy: the agents of Screph do not run in it.
        text = translate("ScrephAgentGroup", "Компонент Codex для аккаунта ChatGPT не установлен.")
    elif state.authenticated:
        text = translate("ScrephAgentGroup", "Вход в ChatGPT выполнен: {email}.").format(email=state.email)
        return ModelAccess(READY, text, account=True)
    elif state.status == "unchecked":
        return ModelAccess(UNCHECKED, translate(
            "ScrephAgentGroup",
            "Вход в ChatGPT ещё не проверялся с запуска Screph. Проверить его можно в разделе "
            "«Подключения к моделям»."), account=True)
    elif state.status == "error":
        return ModelAccess(REFUSED, unknown.format(code=state.error_code), account=True, failed=True)
    else:
        text = translate("ScrephAgentGroup", "Вход в ChatGPT не выполнен.")
    return ModelAccess(REFUSED, text, account=True)
