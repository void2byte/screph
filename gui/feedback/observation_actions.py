"""Explicit card commands, with a draft compare-and-replace boundary."""

from PySide6.QtCore import QObject

from .user_images import OWNER as USER_IMAGE_OWNER


class FeedbackObservationActions(QObject):
    def __init__(self, workspace):
        super().__init__(workspace)
        self.workspace = workspace
        self._busy = False

    def _current(self, observation_id):
        workspace = self.workspace
        if workspace._closed or workspace.media_capture.busy or self._busy:
            raise ValueError("Feedback is busy or closed")
        observation = next((item for item in workspace.draft.observations if item.id == observation_id), None)
        if observation is None:
            raise ValueError("The observation was removed")
        return observation

    def hint(self, observation):
        if observation.level == "visual":
            if observation.surface_id == USER_IMAGE_OWNER:
                return self.tr("Это изображение добавили вы. Чтобы заменить его, удалите его и добавьте другое.")
            return self.tr("Для нового изображения выберите область заново и подтвердите очищенный preview.")
        if observation.level == "code":
            return self.tr("Для обновления кода снова явно приложите выделение в Screph Code.")
        reveal, refresh = self.workspace.picker.actions.capabilities(observation)
        if not reveal and not refresh:
            return self.tr("Исходный объект недоступен в этой сессии. Выберите его заново; сохранённый снимок не изменён.")
        return self.tr("Показать открывает исходный объект. Обновить заменяет снимок и отменяет одобрение связанных изображений.")

    def execute(self, observation_id, action):
        workspace = self.workspace
        if self._busy:
            return False
        try:
            original = self._current(observation_id)
            draft = workspace.draft
            identity, revision = draft.draft_id, draft.revision
            workspace.picker.check_observation_action(original)
            if draft.draft_id != identity or draft.revision != revision:
                raise ValueError("The draft changed before the owner action")
            self._busy = True
            if action == "refresh":
                updated = workspace.picker.actions.refresh(original)
                workspace.picker.check_observation_action(original)
                workspace.picker.accept_refresh(original, updated)
                draft.replace_observation(original, updated, expected_draft_id=identity,
                                          expected_revision=revision)
                workspace.status_changed.emit(self.tr("Снимок обновлён. Проверьте новые точные данные перед отправкой."))
            elif action == "reveal":
                _, _, route = workspace.picker.actions.get(original)
                if route.reveal is None:
                    raise ValueError("The owner cannot reveal this observation")
                route.reveal()
                if draft.draft_id != identity or draft.revision != revision:
                    raise ValueError("The draft changed while revealing the source")
            else:
                raise ValueError("Unknown feedback action")
            return True
        except (ValueError, RuntimeError, TypeError, KeyError, AttributeError):
            workspace.status_changed.emit(self.tr("Не удалось выполнить действие: исходный объект или черновик изменился. Выберите объект заново."))
            return False
        finally:
            self._busy = False
            workspace.picker.actions.retain(workspace.draft.observations)
