"""Dynamic cloud-model loading helpers for the LLM settings GUI."""

from __future__ import annotations

import hashlib
from typing import Callable

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QComboBox, QLineEdit, QMessageBox

from .catalog import DYNAMIC_MODEL_PROVIDERS, PROVIDER_TITLES, prepare_provider_models_for_ui


_PROVIDER_SECRET_NAMES = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
}


class RefreshOnOpenComboBox(QComboBox):
    """ComboBox that can refresh its data just before the popup opens."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._before_popup_callback = None

    def set_before_popup_callback(self, callback) -> None:
        self._before_popup_callback = callback

    def showPopup(self):
        callback = self._before_popup_callback
        if callback is not None:
            try:
                if callback() is False:
                    return
            except Exception:
                pass
        super().showPopup()


class ProviderModelsFetcher(QThread):
    """Loads the current models list for a cloud provider from its API."""

    loaded = Signal(bool, object, str)

    def __init__(self, provider: str, api_key: str, parent=None):
        super().__init__(parent)
        self.provider = str(provider or "").strip().lower()
        self.api_key = str(api_key or "").strip()

    def run(self):
        try:
            if self.provider == "openai":
                self._load_openai_models()
            elif self.provider == "anthropic":
                self._load_anthropic_models()
            elif self.provider == "gemini":
                self._load_gemini_models()
            else:
                self.loaded.emit(False, [], "Неизвестный провайдер моделей")
        except Exception as e:
            provider_name = self.provider.capitalize() or "Провайдер"
            self.loaded.emit(
                False,
                [],
                f"Не удалось загрузить актуальный список моделей {provider_name}: {e}",
            )

    def _emit_http_error(self, provider_title: str, response) -> None:
        details = ""
        try:
            payload = response.json()
            if isinstance(payload, dict):
                details = (
                    payload.get("error", {}).get("message")
                    or payload.get("message")
                    or ""
                )
        except Exception:
            details = (getattr(response, "text", "") or "").strip()

        message = (
            f"Не удалось загрузить актуальный список моделей {provider_title} "
            f"(HTTP {response.status_code})."
        )
        if details:
            message = f"{message}\n{details[:300]}"
        self.loaded.emit(False, [], message)

    def _load_openai_models(self) -> None:
        import requests

        response = requests.get(
            "https://api.openai.com/v1/models",
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=12.0,
        )
        if response.status_code != 200:
            self._emit_http_error("OpenAI", response)
            return

        payload = response.json()
        data = payload.get("data", []) if isinstance(payload, dict) else []
        self.loaded.emit(True, data, "")

    def _load_anthropic_models(self) -> None:
        import requests

        response = requests.get(
            "https://api.anthropic.com/v1/models",
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
            },
            timeout=12.0,
        )
        if response.status_code != 200:
            self._emit_http_error("Anthropic", response)
            return

        payload = response.json()
        data = payload.get("data", []) if isinstance(payload, dict) else []
        self.loaded.emit(True, data, "")

    def _load_gemini_models(self) -> None:
        import requests

        url = "https://generativelanguage.googleapis.com/v1beta/models"
        collected = []
        page_token = ""

        while True:
            params = {"key": self.api_key, "pageSize": 1000}
            if page_token:
                params["pageToken"] = page_token

            response = requests.get(url, params=params, timeout=12.0)
            if response.status_code != 200:
                self._emit_http_error("Gemini", response)
                return

            payload = response.json()
            models = payload.get("models", []) if isinstance(payload, dict) else []
            if isinstance(models, list):
                collected.extend(models)

            page_token = (
                str(payload.get("nextPageToken") or "").strip()
                if isinstance(payload, dict)
                else ""
            )
            if not page_token:
                break

        self.loaded.emit(True, collected, "")


class ProviderModelsController:
    """Keeps dynamic-provider model lists and dropdown states out of the tab widget."""

    def __init__(
        self,
        *,
        host,
        cv_provider_combo: QComboBox,
        cv_model_combo: QComboBox,
        codegen_provider_combo: QComboBox,
        codegen_model_combo: QComboBox,
        provider_key_edits: dict[str, QLineEdit],
        update_cv_models: Callable[[str], None],
        update_codegen_models: Callable[[str], None],
        secret_reader: Callable[[str, str], object] | None = None,
    ) -> None:
        self._host = host
        self._cv_provider_combo = cv_provider_combo
        self._cv_model_combo = cv_model_combo
        self._codegen_provider_combo = codegen_provider_combo
        self._codegen_model_combo = codegen_model_combo
        self._provider_key_edits = dict(provider_key_edits)
        self._update_cv_models = update_cv_models
        self._update_codegen_models = update_codegen_models
        self._secret_reader = secret_reader

        self.providers = tuple(DYNAMIC_MODEL_PROVIDERS)
        self._threads = {provider: None for provider in self.providers}
        self._live_models = {provider: [] for provider in self.providers}
        self._key_fingerprint = {provider: "" for provider in self.providers}
        self._error_messages = {provider: "" for provider in self.providers}
        self._requested_key_fingerprint = {provider: "" for provider in self.providers}
        self._pending_popup_roles = {provider: set() for provider in self.providers}
        self._skip_popup_refresh_roles = {provider: set() for provider in self.providers}

    def is_dynamic_provider(self, provider: str) -> bool:
        return str(provider or "").strip().lower() in self.providers

    def reset_state(self, provider: str | None = None) -> None:
        providers = (
            [str(provider or "").strip().lower()]
            if provider
            else list(self.providers)
        )
        for provider_name in providers:
            if provider_name not in self.providers:
                continue
            self._live_models[provider_name] = []
            self._key_fingerprint[provider_name] = ""
            self._error_messages[provider_name] = ""
            self._requested_key_fingerprint[provider_name] = ""
            self._pending_popup_roles[provider_name].clear()
            self._skip_popup_refresh_roles[provider_name].clear()

    def populate_combo(
        self, provider: str, combo: QComboBox, saved_model: str = ""
    ) -> None:
        live_models = self._get_live_provider_models(provider)
        if not live_models:
            title = self._dynamic_provider_title(provider)
            if self._error_messages.get(provider):
                combo.addItem(
                    self._tr("⚠️ Не удалось загрузить модели {provider}").format(
                        provider=title
                    ),
                    "",
                )
            else:
                combo.addItem(
                    self._tr(
                        "Откройте список, чтобы загрузить актуальные модели {provider}"
                    ).format(provider=title),
                    "",
                )
            return

        for model_id, model_name in live_models:
            combo.addItem(model_name, model_id)

        if saved_model:
            idx = combo.findData(saved_model)
            if idx >= 0:
                combo.setCurrentIndex(idx)

    def handle_popup(self, role: str) -> bool:
        provider = self._provider_for_role(role)
        if provider not in self.providers:
            return True

        if role in self._skip_popup_refresh_roles[provider]:
            self._skip_popup_refresh_roles[provider].discard(role)
            return True

        api_key = self._current_provider_api_key(provider)
        if not api_key:
            return True

        self.request_refresh(provider, role)
        return False

    def request_refresh(self, provider: str, popup_role: str | None = None) -> None:
        provider = str(provider or "").strip().lower()
        if provider not in self.providers:
            return

        api_key = self._current_provider_api_key(provider)
        if not api_key:
            return

        if popup_role:
            self._pending_popup_roles[provider].add(popup_role)

        self._live_models[provider] = []
        self._error_messages[provider] = ""
        self._key_fingerprint[provider] = ""
        self._requested_key_fingerprint[provider] = self._provider_key_fingerprint(
            api_key
        )
        self._set_provider_combo_loading_state(provider)

        thread = self._threads.get(provider)
        if thread and thread.isRunning():
            return

        thread = ProviderModelsFetcher(provider, api_key, self._host)
        thread.loaded.connect(
            lambda ok, raw_models, message, p=provider: self._on_models_loaded(
                p, ok, raw_models, message
            )
        )
        self._threads[provider] = thread
        thread.start()

    def _tr(self, text: str) -> str:
        tr = getattr(self._host, "tr", None)
        return tr(text) if callable(tr) else text

    def _dynamic_provider_title(self, provider: str) -> str:
        return PROVIDER_TITLES.get(
            str(provider or "").strip().lower(), str(provider or "")
        )

    def _current_provider_api_key(self, provider: str) -> str:
        provider = str(provider or "").strip().lower()
        edit = self._provider_key_edits.get(provider)
        api_key = edit.text().strip() if edit is not None else ""
        if api_key:
            return api_key

        secret_name = _PROVIDER_SECRET_NAMES.get(provider)
        if self._secret_reader and secret_name:
            return str(self._secret_reader(secret_name, "") or "").strip()
        return ""

    def _provider_key_fingerprint(self, api_key: str) -> str:
        text = str(api_key or "").strip()
        if not text:
            return ""
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _get_live_provider_models(self, provider: str) -> list[tuple[str, str]]:
        provider = str(provider or "").strip().lower()
        api_key = self._current_provider_api_key(provider)
        if not api_key:
            return []
        if self._key_fingerprint.get(provider, "") != self._provider_key_fingerprint(
            api_key
        ):
            return []
        return list(self._live_models.get(provider, []))

    def _set_combo_message(
        self, combo: QComboBox, text: str, *, enabled: bool = True
    ) -> None:
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(text, "")
        combo.setEnabled(enabled)
        combo.blockSignals(False)

    def _set_provider_combo_loading_state(self, provider: str) -> None:
        title = self._dynamic_provider_title(provider)
        message = self._tr("⟳ Загружаем актуальные модели {provider}...").format(
            provider=title
        )
        if self._cv_provider_combo.currentData() == provider:
            self._set_combo_message(self._cv_model_combo, message, enabled=True)
        if self._codegen_provider_combo.currentData() == provider:
            self._set_combo_message(self._codegen_model_combo, message, enabled=True)

    def _set_provider_combo_error_state(self, provider: str, message: str) -> None:
        title = self._dynamic_provider_title(provider)
        short_message = self._tr("⚠️ Не удалось загрузить модели {provider}").format(
            provider=title
        )
        self._error_messages[provider] = message
        if self._cv_provider_combo.currentData() == provider:
            self._set_combo_message(self._cv_model_combo, short_message, enabled=True)
        if self._codegen_provider_combo.currentData() == provider:
            self._set_combo_message(
                self._codegen_model_combo, short_message, enabled=True
            )

    def _combo_for_role(self, role: str) -> QComboBox:
        return self._cv_model_combo if role == "cv" else self._codegen_model_combo

    def _provider_for_role(self, role: str) -> str:
        if role == "cv":
            return str(self._cv_provider_combo.currentData() or "")
        return str(self._codegen_provider_combo.currentData() or "")

    def _on_models_loaded(
        self, provider: str, ok: bool, raw_models: object, message: str
    ) -> None:
        provider = str(provider or "").strip().lower()
        requested_fp = self._requested_key_fingerprint.get(provider, "")
        current_fp = self._provider_key_fingerprint(
            self._current_provider_api_key(provider)
        )
        pending_roles = list(self._pending_popup_roles[provider])
        self._pending_popup_roles[provider].clear()
        self._threads[provider] = None

        if requested_fp != current_fp:
            self.reset_state(provider)
            return

        if not ok:
            self._live_models[provider] = []
            self._key_fingerprint[provider] = ""
            self._set_provider_combo_error_state(provider, message)
            QMessageBox.warning(self._host, self._tr("Ошибка"), message)
            return

        live_models = prepare_provider_models_for_ui(provider, raw_models)
        if not live_models:
            error_message = self._tr(
                "{provider} не вернул подходящих моделей для этого списка."
            ).format(provider=self._dynamic_provider_title(provider))
            self._live_models[provider] = []
            self._key_fingerprint[provider] = ""
            self._set_provider_combo_error_state(provider, error_message)
            QMessageBox.warning(self._host, self._tr("Ошибка"), error_message)
            return

        self._live_models[provider] = live_models
        self._key_fingerprint[provider] = current_fp
        self._error_messages[provider] = ""

        if self._cv_provider_combo.currentData() == provider:
            self._update_cv_models(provider)
        if self._codegen_provider_combo.currentData() == provider:
            self._update_codegen_models(provider)

        for role in pending_roles:
            combo = self._combo_for_role(role)
            if not combo.isEnabled():
                continue
            self._skip_popup_refresh_roles[provider].add(role)
            combo.showPopup()
