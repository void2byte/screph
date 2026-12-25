"""One panel projection of ROI-owned jobs; selection never transfers authority."""
from PySide6.QtCore import QObject, Slot
from weakref import ref, WeakSet


class CVQuickStatus(QObject):
    def __init__(self, panel, parent):
        super().__init__(panel if isinstance(panel, QObject) else parent)
        self.panel = panel
        self.host = parent
        self.latest = None
        self.observed = WeakSet()
        canvas = getattr(panel.mw, "canvas_controller", None)
        signal = getattr(canvas, "selection_subject_changed", None)
        if signal is not None:
            signal.connect(self.refresh)

    def update(self, window):
        if getattr(window, "_quick_turn", False) and not getattr(window, "_roi_closed", False):
            self.latest = ref(window)
        self.refresh()

    def observe(self, window):
        if window in self.observed:
            return
        self.observed.add(window)
        waiter = window._delegated_execution.waiter
        waiter.started.connect(self.refresh)
        waiter.settled.connect(self.refresh)
        waiter.completed.connect(self.refresh)

    @Slot()
    @Slot(object)
    def refresh(self, _subject=None):
        controls = getattr(self.panel, "processing_agent_controls", None)
        if controls is None:
            return
        canvas = getattr(self.panel.mw, "canvas_controller", None)
        subject = getattr(canvas, "selection_subject", None)
        kind = getattr(subject, "kind", None)
        element_id = getattr(subject, "id", "") if getattr(kind, "value", kind) == "element" else ""
        elements = getattr(canvas, "elements_map", {})
        element = elements.get(element_id)
        candidates = [w for w in getattr(self.host, "ai_agent_roi_workspaces", {}).values()
                      if not getattr(w, "_roi_closed", False)]
        selected = next((w for w in candidates if element is not None
            and w.context.metadata.get("roi_target", {}).get("element_id") == element_id
            and w.context.metadata.get("roi_target", {}).get("element_uuid") == str(element.uuid_val)), None)
        latest = self.latest() if self.latest else None
        window = selected or (latest if latest in candidates else None)
        if window is None:
            controls.set_quick_status("", busy=False)
            return
        busy = window.is_chat_busy() or window._delegated_execution.waiter.active
        if not getattr(window, "_quick_turn", False) and not busy:
            controls.set_quick_status("", busy=False)
            return
        identity = window.context.metadata.get("roi_target", {})
        source = elements.get(identity.get("element_id"))
        name = str(getattr(source, "name", "") or identity.get("element_id", ""))
        accepted = False
        adapter = window.runtime.roi_adapter
        if adapter.request_id:
            try:
                status = adapter.target.status(adapter.request_id)
                accepted = status.get("state") == "completed" and status.get("receipt", {}).get("accepted") is True
            except (ValueError, RuntimeError, KeyError):
                pass
        if accepted:
            text = self.tr("Обработка готова. Результат доступен в панели компьютерного зрения исходной рамки.")
        elif busy:
            text = self.tr("Подбираем обработку. Откройте чат агента для остановки.")
        elif window._task_state.phase == "completed":
            text = self.tr("Ответ агента доступен в чате. Новый результат обработки не применён.")
        else:
            text = window.views.status_label.text()
        controls.set_quick_status(self.tr("Рамка «{name}»: {status}").format(name=name, status=text),
                                  busy=bool(selected is window and busy))


def project_quick_status(window):
    panel = getattr(window, "_roi_panel", None)
    if panel is None:
        return
    owner = getattr(panel, "_cv_quick_status", None)
    if owner is None:
        owner = CVQuickStatus(panel, window.parentWidget())
        panel._cv_quick_status = owner
    owner.observe(window)
    owner.update(window)
