from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QUndoCommand, QUndoStack
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from screen_selector.selector.application.undo.history_adapters import (
    QUndoStackHistoryAdapter,
)
from screen_selector.selector.application.undo.history_contracts import (
    HistoryAdapter,
    HistoryEntryView,
    HistoryKey,
    HistoryMoveResult,
    HistoryScope,
    HistoryText,
)
from screen_selector.selector.application.undo.undo_context_registry import (
    UndoContextRegistry,
)
from screen_selector.selector.application.undo.undo_router import UndoRouter
from screen_selector.selector.ui.history.history_navigator_widget import (
    HistoryNavigatorWidget,
)


_APP = QApplication.instance() or QApplication([])


class _ValueCommand(QUndoCommand):
    def __init__(self, model: dict[str, int], value: int, label: str) -> None:
        super().__init__(label)
        self._model = model
        self._before = model["value"]
        self._after = value

    def redo(self) -> None:
        self._model["value"] = self._after

    def undo(self) -> None:
        self._model["value"] = self._before


class _SemanticHistoryAdapter(HistoryAdapter):
    def __init__(self, entry: HistoryEntryView) -> None:
        super().__init__(
            key=HistoryKey(
                owner_kind="semantic-test",
                owner_instance_id="project",
                project_generation=0,
                scope=HistoryScope.PROJECT,
            ),
            context_label=HistoryText.translated("HistoryContext", "Проект"),
        )
        self._entry = entry

    def can_move_previous(self) -> bool:
        return True

    def can_move_next(self) -> bool:
        return False

    def previous_label(self) -> str:
        return self._entry.label

    def entries(self):
        return (self._entry,)

    def current_entry_id(self) -> str | None:
        return None

    def move_previous(self) -> HistoryMoveResult:
        return HistoryMoveResult.noop(self._entry.entry_id)

    def move_next(self) -> HistoryMoveResult:
        return HistoryMoveResult.noop(self._entry.entry_id)

    def move_to(self, entry_id: str) -> HistoryMoveResult:
        return HistoryMoveResult.noop(entry_id)

    def reset(self, reason: str = "") -> None:
        del reason


def _adapter(stack, owner: str, scope: HistoryScope):
    return QUndoStackHistoryAdapter(
        stack,
        key=HistoryKey(
            owner_kind="test",
            owner_instance_id=owner,
            project_generation=0,
            scope=scope,
        ),
        context_label=HistoryText.translated("HistoryContext", owner),
    )


def test_history_navigator_shows_active_context_and_jump_menu() -> None:
    window = QWidget()
    layout = QVBoxLayout(window)
    panel = QWidget(window)
    panel.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    layout.addWidget(panel)
    model = {"value": 0}
    stack = QUndoStack()
    stack.push(_ValueCommand(model, 1, "Локальная операция"))
    registry = UndoContextRegistry(project_generation=0)
    project = _adapter(QUndoStack(), "Проект", HistoryScope.PROJECT)
    local = _adapter(stack, "Панель A", HistoryScope.LOCAL)
    registry.register(project, root_widget=window)
    registry.register(local, root_widget=panel)
    router = UndoRouter(registry, action_parent=window)
    navigator = HistoryNavigatorWidget(registry, router, parent=window)
    layout.addWidget(navigator)
    window.show()
    panel.setFocus()
    _APP.processEvents()

    assert navigator.context_label.text() == "Панель A"
    assert navigator.model.context_label == "Панель A"
    assert navigator.model.rowCount() == 2
    assert navigator.model.current_entry_id == local.current_entry_id()

    navigator._rebuild_menu()
    menu_actions = navigator.history_menu.actions()
    target = next(
        action for action in menu_actions if "Начальное состояние" in action.text()
    )
    assert target.isEnabled()
    target.trigger()
    _APP.processEvents()

    assert model["value"] == 0
    assert registry.active_adapter is local
    window.close()


def test_history_navigator_retranslate_uses_stable_context(monkeypatch) -> None:
    language = {"prefix": "first"}

    def translate(context: str, source: str, *_args) -> str:
        return f"{language['prefix']}:{context}:{source}"

    monkeypatch.setattr(
        "screen_selector.selector.ui.history.history_navigator_widget."
        "QCoreApplication.translate",
        translate,
    )
    window = QWidget()
    registry = UndoContextRegistry(project_generation=0)
    router = UndoRouter(registry, action_parent=window)
    navigator = HistoryNavigatorWidget(registry, router, parent=window)
    navigator._rebuild_menu()

    assert navigator.context_label.text() == (
        "first:HistoryNavigatorWidget:Нет истории"
    )
    assert navigator.context_label.toolTip() == (
        "first:HistoryNavigatorWidget:Активная история: "
        "first:HistoryNavigatorWidget:Нет истории"
    )
    assert navigator.history_menu.actions()[0].text() == (
        "first:HistoryNavigatorWidget:Нет активной истории"
    )

    language["prefix"] = "second"
    navigator.retranslate_ui()

    assert navigator.context_label.text() == (
        "second:HistoryNavigatorWidget:Нет истории"
    )
    assert navigator.context_label.toolTip() == (
        "second:HistoryNavigatorWidget:Активная история: "
        "second:HistoryNavigatorWidget:Нет истории"
    )
    assert navigator.history_menu.actions()[0].text() == (
        "second:HistoryNavigatorWidget:Нет активной истории"
    )
    router.dispose()
    window.close()


def test_live_history_retranslates_semantic_text_ru_en_zh(monkeypatch) -> None:
    language = {"code": "ru"}
    translations = {
        "en": {
            ("HistoryContext", "Проект"): "Project",
            ("HistoryEntry", "Изменить элемент"): "Edit element",
            ("HistoryEntry", "Изменяет геометрию"): "Changes geometry",
            ("HistoryStaleReason", "Контекст истории изменён"): (
                "History context changed"
            ),
            ("UndoRouter", "Отменить: {operation}"): "Undo: {operation}",
            ("UndoRouter", "Отменить «{operation}» · {context}"): (
                "Undo “{operation}” · {context}"
            ),
            ("UndoRouter", "Повторить"): "Redo",
            ("UndoRouter", "Повторить · {context}"): "Redo · {context}",
            ("HistoryNavigatorWidget", "Активная история: {label}"): (
                "Active history: {label}"
            ),
            ("HistoryNavigatorWidget", "Перейти к состоянию · {label}"): (
                "Go to state · {label}"
            ),
        },
        "zh": {
            ("HistoryContext", "Проект"): "项目",
            ("HistoryEntry", "Изменить элемент"): "编辑元素",
            ("HistoryEntry", "Изменяет геометрию"): "更改几何形状",
            ("HistoryStaleReason", "Контекст истории изменён"): "历史上下文已更改",
            ("UndoRouter", "Отменить: {operation}"): "撤销：{operation}",
            ("UndoRouter", "Отменить «{operation}» · {context}"): (
                "撤销“{operation}” · {context}"
            ),
            ("UndoRouter", "Повторить"): "重做",
            ("UndoRouter", "Повторить · {context}"): "重做 · {context}",
            ("HistoryNavigatorWidget", "Активная история: {label}"): (
                "活动历史：{label}"
            ),
            ("HistoryNavigatorWidget", "Перейти к состоянию · {label}"): (
                "转到状态 · {label}"
            ),
        },
    }

    def translate(context: str, source: str, *_args) -> str:
        if language["code"] == "ru":
            return source
        return translations[language["code"]].get((context, source), source)

    monkeypatch.setattr(
        "screen_selector.selector.application.undo.history_contracts."
        "QCoreApplication.translate",
        translate,
    )
    entry = HistoryEntryView(
        entry_id="edit-element",
        label_text=HistoryText.translated("HistoryEntry", "Изменить элемент"),
        index=1,
        impact_summary_text=HistoryText.translated(
            "HistoryEntry",
            "Изменяет геометрию",
        ),
        stale_reason_code="context_changed",
    )
    adapter = _SemanticHistoryAdapter(entry)
    window = QWidget()
    registry = UndoContextRegistry(project_generation=0)
    registry.register(adapter, root_widget=window)
    router = UndoRouter(registry, action_parent=window)
    navigator = HistoryNavigatorWidget(registry, router, parent=window)

    def visible_history_texts() -> tuple[str, ...]:
        navigator._rebuild_menu()
        return (
            navigator.context_label.text(),
            navigator.context_label.toolTip(),
            router.undo_action.text(),
            router.undo_action.toolTip(),
            navigator.model.data(
                navigator.model.index(0, 0),
                Qt.ItemDataRole.ToolTipRole,
            ),
            *(action.text() for action in navigator.history_menu.actions()),
            *(action.toolTip() for action in navigator.history_menu.actions()),
        )

    ru_text = "\n".join(visible_history_texts())
    assert "Проект" in ru_text
    assert "Изменить элемент" in ru_text
    assert "Контекст истории изменён" in ru_text

    language["code"] = "en"
    router.retranslate_ui()
    navigator.retranslate_ui()
    en_text = "\n".join(visible_history_texts())
    assert "Project" in en_text
    assert "Edit element" in en_text
    assert "Changes geometry" in en_text
    assert "History context changed" in en_text
    assert "Проект" not in en_text
    assert "Изменить элемент" not in en_text

    language["code"] = "zh"
    router.retranslate_ui()
    navigator.retranslate_ui()
    zh_text = "\n".join(visible_history_texts())
    assert "项目" in zh_text
    assert "编辑元素" in zh_text
    assert "更改几何形状" in zh_text
    assert "历史上下文已更改" in zh_text
    assert "Проект" not in zh_text
    assert "Изменить элемент" not in zh_text
    router.dispose()
    window.close()
