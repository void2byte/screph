"""Shared Qt selector for LLM role model bindings."""

from __future__ import annotations

import logging

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QWidget

from llm.core.connections import LLMAvailableModel, LLMConnectionService
from llm.core.profiles import LLMProfileService
from ui_common.combobox import clear_standard_combo_items, set_combo_item_enabled

logger = logging.getLogger(__name__)

_PROFILE_ROLE = Qt.ItemDataRole.UserRole + 1
_SOURCE_ROLE = Qt.ItemDataRole.UserRole + 2
_WARNING_ROLE = Qt.ItemDataRole.UserRole + 3


class RoleLlmModelSelector(QWidget):
    """Combo box that edits the shared LLM selection for one role."""

    selection_changed = Signal(object)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        role: str,
        settings_manager=None,
        empty_label: str = "",
        disable_label: str = "",
        tooltip: str = "",
        include_advanced: bool = False,
        disable_when_empty: bool = False,
        combo: QComboBox | None = None,
    ) -> None:
        super().__init__(parent)
        self._role = str(role or "").strip()
        if not self._role:
            raise ValueError("RoleLlmModelSelector requires role")
        self._settings_manager = settings_manager
        self._include_advanced = bool(include_advanced)
        self._disable_when_empty = bool(disable_when_empty)
        self._empty_label = empty_label
        self._disable_label = disable_label
        self._updating = False
        self._local_selection: tuple[str, str] | None = None
        self._excluded_sources: frozenset[str] = frozenset()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.combo = combo if combo is not None else QComboBox(self)
        self.combo.setObjectName(f"llmRoleModel_{self._role}")
        if combo is None:
            self.combo.setMinimumContentsLength(26)
        self.combo.setToolTip(tooltip)
        layout.addWidget(self.combo, 1)
        # Space beyond the combo's maximum width (the theme caps combos at
        # 300 px) stays after it: alone in the row, the combo was centred in
        # a wide form field instead of starting where the other fields start.
        layout.addStretch(0)
        self.combo.currentIndexChanged.connect(self._on_current_index_changed)
        self.refresh()

    def set_settings_manager(self, settings_manager) -> None:
        self._settings_manager = settings_manager
        self.refresh()

    def set_role(self, role: str) -> None:
        normalized = str(role or "").strip()
        if not normalized:
            raise ValueError("RoleLlmModelSelector requires role")
        if normalized == self._role:
            return
        self._role = normalized
        self.combo.setObjectName(f"llmRoleModel_{self._role}")
        self.refresh()

    def set_local_selection(self, selection: tuple[str, str] | None, *, excluded_sources=()) -> None:
        """Bind a conversation-owned selection, or None to edit the shared role.

        Local changes emit the same signal but do not reconfigure other chats,
        CV or Screph Code. The host owns persistence and pending-task guards.
        """
        self._local_selection = selection
        self._excluded_sources = frozenset(excluded_sources)
        self.refresh()

    def refresh(self) -> None:
        # Standalone previews (for example a panel opened before the host
        # window finishes dependency injection) must remain constructible.  A
        # missing settings manager means that there is no safe persistence
        # target; keep the selector empty and disabled until the host calls
        # ``set_settings_manager`` rather than creating an implicit global
        # settings service.
        if self._settings_manager is None:
            self._updating = True
            self.combo.blockSignals(True)
            clear_standard_combo_items(self.combo)
            self._add_empty_item(self._disable_text())
            self.combo.setEnabled(False)
            self.combo.blockSignals(False)
            self._updating = False
            return
        profile_service = self._profile_service()
        rows = [row for row in self._available_rows(profile_service) if row.source not in self._excluded_sources]
        selected_profile_id, selected_model_id = self._selected_model(profile_service)

        self._updating = True
        self.combo.blockSignals(True)
        clear_standard_combo_items(self.combo)
        self._add_empty_item(self._disable_text())
        if not rows and self._disable_when_empty and not selected_profile_id:
            self.combo.setEnabled(False)
            self.combo.blockSignals(False)
            self._updating = False
            return

        for row in rows:
            self.combo.addItem(row.display_label, row.model_id)
            index = self.combo.count() - 1
            self.combo.setItemData(index, row.profile_id, _PROFILE_ROLE)
            self.combo.setItemData(index, row.source, _SOURCE_ROLE)
            self.combo.setItemData(index, row.warning, _WARNING_ROLE)
            self.combo.setItemData(
                index,
                row.warning or None,
                Qt.ItemDataRole.ToolTipRole,
            )

        selected_index = self._find_selection_index(
            selected_profile_id,
            selected_model_id,
        )
        if selected_index < 0 and selected_profile_id:
            self.combo.addItem(
                self.tr("{model} · {profile} · сохранённый выбор (проверьте доступ)").format(
                    model=selected_model_id or self.tr("Модель профиля не задана"),
                    profile=selected_profile_id,
                ),
                selected_model_id,
            )
            selected_index = self.combo.count() - 1
            self.combo.setItemData(selected_index, selected_profile_id, _PROFILE_ROLE)
            self.combo.setItemData(selected_index, "unavailable_selection", _SOURCE_ROLE)
            set_combo_item_enabled(self.combo, selected_index, False)
        self.combo.setCurrentIndex(max(0, selected_index))
        self.combo.setEnabled(True)
        self.combo.blockSignals(False)
        self._updating = False

    def selected_profile_id(self) -> str:
        index = self.combo.currentIndex()
        return str(self.combo.itemData(index, _PROFILE_ROLE) or "").strip()

    def selected_model_id(self) -> str:
        return str(self.combo.currentData() or "").strip()

    def selected_summary(self) -> str:
        model_id = self.selected_model_id()
        profile_id = self.selected_profile_id()
        if not model_id:
            return self._empty_text()
        return f"{model_id} · {profile_id}" if profile_id else model_id

    def _add_empty_item(self, label: str) -> None:
        self.combo.addItem(label, "")
        self.combo.setItemData(0, "", _PROFILE_ROLE)
        self.combo.setItemData(0, "disabled", _SOURCE_ROLE)

    def _find_selection_index(self, profile_id: str, model_id: str) -> int:
        for index in range(self.combo.count()):
            item_profile_id = str(
                self.combo.itemData(index, _PROFILE_ROLE) or ""
            ).strip()
            item_model_id = str(
                self.combo.itemData(index, Qt.ItemDataRole.UserRole) or ""
            ).strip()
            if item_profile_id == profile_id and item_model_id == model_id:
                return index
        return -1

    def _on_current_index_changed(self, index: int) -> None:
        if self._updating or self._settings_manager is None:
            return
        profile_id = str(self.combo.itemData(index, _PROFILE_ROLE) or "").strip()
        model_id = str(
            self.combo.itemData(index, Qt.ItemDataRole.UserRole) or ""
        ).strip()
        try:
            if profile_id:
                profile_id = self._connection_service(
                    self._profile_service()
                ).ensure_profile_for_id(profile_id).id
            if self._local_selection is None:
                self._profile_service().set_role_selection(self._role, profile_id, model_id)
            else:
                self._local_selection = (profile_id, model_id)
        except Exception:
            logger.exception(
                "llm.role_model_selector.persist_failed role=%s profile_id=%s model_id=%s",
                self._role,
                profile_id,
                model_id,
            )
            self.refresh()
            return
        self.selection_changed.emit(
            {
                "role": self._role,
                "profile_id": profile_id,
                "model_id": model_id,
            }
        )

    def _profile_service(self) -> LLMProfileService:
        return LLMProfileService(settings_manager=self._settings_manager)

    def _connection_service(
        self,
        profile_service: LLMProfileService,
    ) -> LLMConnectionService:
        return LLMConnectionService(profile_service=profile_service)

    def _selected_model(
        self,
        profile_service: LLMProfileService,
    ) -> tuple[str, str]:
        if self._local_selection is not None:
            return self._local_selection
        try:
            selection = profile_service.get_role_selection(self._role)
        except Exception:
            return "", ""
        profile_id = str(selection.profile_id or "").strip()
        model_id = str(selection.model_id or "").strip()
        if profile_id and not model_id:
            try:
                _, model_id = profile_service.resolve_profile_and_model(
                    profile_id=profile_id,
                    feature=self._role,
                )
            except Exception:
                model_id = ""
        return profile_id, model_id

    def _available_rows(
        self,
        profile_service: LLMProfileService,
    ) -> list[LLMAvailableModel]:
        rows: list[LLMAvailableModel] = []
        try:
            rows = list(
                self._connection_service(profile_service).list_available_models(
                    role=self._role,
                    include_advanced=self._include_advanced,
                )
            )
        except Exception:
            logger.exception(
                "llm.role_model_selector.available_models_failed role=%s",
                self._role,
            )

        seen = {(row.profile_id, row.model_id) for row in rows}
        selected_profile_id, selected_model_id = self._selected_model(profile_service)
        try:
            profiles = profile_service.list_profiles()
        except Exception:
            profiles = []
        # Account models come exclusively from the authenticated catalog above.
        # Saved profile rows must not resurrect signed-out or unsupported models.
        profiles = [profile for profile in profiles if profile.kind != "chatgpt" and profile.enabled]
        profiles_by_id = {profile.id: profile for profile in profiles}

        if (
            selected_profile_id
            and selected_model_id
            and (selected_profile_id, selected_model_id) not in seen
        ):
            profile = profiles_by_id.get(selected_profile_id)
            if profile is not None:
                rows.insert(
                    0,
                    LLMAvailableModel(
                        role=self._role,
                        connection_id=f"selected_{self._role}",
                        provider_label=str(profile.label or profile.id),
                        profile_id=profile.id,
                        model_id=selected_model_id,
                        display_label=(
                            f"{selected_model_id} · {profile.label or profile.id}"
                        ),
                        source=f"selected_{self._role}",
                        authenticated=False,
                        configured=True,
                        warning=self.tr("Текущая модель взята из сохранённого профиля."),
                    ),
                )
                seen.add((selected_profile_id, selected_model_id))

        for profile in profiles:
            model_id = str(profile.model or "").strip()
            if not profile.enabled or not model_id:
                continue
            if (profile.id, model_id) in seen:
                continue
            rows.append(
                LLMAvailableModel(
                    role=self._role,
                    connection_id="saved_profile",
                    provider_label=str(profile.label or profile.id),
                    profile_id=profile.id,
                    model_id=model_id,
                    display_label=f"{model_id} · {profile.label or profile.id}",
                    source="saved_profile",
                    authenticated=False,
                    configured=True,
                    warning=self.tr("Доступ к модели ещё не проверен."),
                )
            )
            seen.add((profile.id, model_id))
        return rows

    def _empty_text(self) -> str:
        return self._empty_label or self.tr("Модель не выбрана")

    def _disable_text(self) -> str:
        return self._disable_label or self._empty_text()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.refresh()
        super().changeEvent(event)
