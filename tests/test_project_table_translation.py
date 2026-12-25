"""Project labels follow live language changes without resetting entries."""
from pathlib import Path
from PySide6.QtCore import Qt, QTranslator
from PySide6.QtWidgets import QDialog
from screen_selector.selector.project_io.table_model import ProjectTableModel


def test_headers_retranslate_and_notify_views(qapp, qtbot):
    dialog = QDialog()
    qtbot.addWidget(dialog)
    model = ProjectTableModel(dialog)
    notifications = []
    model.headerDataChanged.connect(lambda *args: notifications.append(args))
    dialog.show()
    for locale, expected in [('en_US', ['Project', 'Type', 'Status', 'Tags', 'Modified', 'Path']),
                             ('zh_CN', ['项目', '类型', '状态', '标签', '修改时间', '路径'])]:
        translator = QTranslator()
        assert translator.load(str(Path('i18n') / f'{locale}_auto.qm'))
        qapp.installTranslator(translator)
        try:
            qtbot.waitUntil(lambda: bool(notifications))
            assert [model.headerData(i, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole)
                    for i in range(6)] == expected
            assert model.entries() == ()
        finally:
            qapp.removeTranslator(translator)
            qapp.processEvents()
            notifications.clear()
