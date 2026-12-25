"""Dialog tools remain available while the agent works in another competence."""
from PySide6.QtWidgets import QMessageBox

from tests.test_agent_application_tools import runtime_for, session_for
from ui_common.agent_dialogs import install_agent_dialogs


def test_canvas_task_receives_common_dialog_tools(qapp, qtbot, tmp_path):
    registry = install_agent_dialogs(qapp)
    box = QMessageBox(QMessageBox.Icon.Warning, "Settings restored", "Missing values restored.")
    box.setStandardButtons(QMessageBox.StandardButton.Close)
    qtbot.addWidget(box)
    box.show()
    session = session_for(runtime_for(tmp_path), "canvas")
    try:
        names = {tool["name"] for tool in session.catalog}
        assert {"dialogs.list", "dialogs.inspect", "dialogs.respond", "dialogs.response_status"} <= names
        result = session.invoke("dialogs.list", {}).payload
        assert result["status"] == "applied"
        assert any(row["title"] == "Settings restored" for row in result["output"]["dialogs"])
        assert registry.compact_snapshot()["count"] >= 1
    finally:
        session.cancel()
        box.close()
