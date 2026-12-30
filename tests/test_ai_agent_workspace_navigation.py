from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ai_agent.ui.workspace_page_menu import WorkspacePageMenu, WorkspaceTabs


def test_secondary_pages_open_from_menu_and_preserve_native_tab_navigation(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    tabs = WorkspaceTabs(host)
    for title in ("Chat", "Hints", "Actions", "Context", "Settings"):
        tabs.addTab(QWidget(), title)
    menu = WorkspacePageMenu(tabs, ((tabs.widget(3), "hierarchy"), (tabs.widget(4), "sliders")),
                             (QLabel("conversation-id"),), host)
    layout.addWidget(menu)
    layout.addWidget(tabs)
    host.resize(400, 250)
    host.show()
    assert [tabs.isTabVisible(i) for i in range(5)] == [True, True, True, False, False]
    menu.menu().popup(menu.mapToGlobal(menu.rect().bottomLeft()))
    qtbot.waitUntil(menu.menu().isVisible)
    menu.menu().setActiveAction(menu.menu().actions()[0])
    qtbot.keyClick(menu.menu(), Qt.Key.Key_Return)
    assert tabs.currentIndex() == 3 and tabs.isTabVisible(3)
    assert menu.menu().actions()[0].isChecked()
    tabs.setCurrentWidget(tabs.widget(4))
    assert tabs.currentIndex() == 4 and tabs.isTabVisible(4)
    assert not tabs.isTabVisible(3)
    tabs.setTabText(4, "Настройки")
    menu.retranslate_ui()
    assert menu.menu().actions()[1].text() == "Настройки"
    assert tabs.currentIndex() == 4
    tabs.setCurrentIndex(0)
    assert not tabs.isTabVisible(4)
    assert tabs.tabBar().isVisible()
    # Domain-owned pages (CV/Learning) remain independent of this menu.
    domain_page = QWidget()
    index = tabs.addTab(domain_page, "CV")
    assert tabs.isTabVisible(index)
    tabs.setCurrentWidget(domain_page)
    assert tabs.currentWidget() is domain_page


def test_hidden_settings_do_not_force_chat_to_use_their_minimum_height(qtbot):
    tabs = WorkspaceTabs()
    qtbot.addWidget(tabs)
    chat = QWidget()
    QVBoxLayout(chat).addWidget(QLabel("Chat"))
    settings = QWidget()
    settings.setMinimumSize(600, 720)
    tabs.addTab(chat, "Chat")
    tabs.addTab(settings, "Settings")
    tabs.setTabVisible(1, False)
    chat_size = tabs.minimumSizeHint()
    assert chat_size.height() < settings.minimumHeight()
    tabs.setCurrentWidget(settings)
    assert tabs.minimumSizeHint().height() >= settings.minimumHeight()
    tabs.setCurrentWidget(chat)
    assert tabs.minimumSizeHint() == chat_size


def test_the_journal_opens_as_one_item_and_the_chat_alone_has_no_bar(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    tabs = WorkspaceTabs(host)
    for title in ("Chat", "Actions", "Timeline", "Settings"):
        tabs.addTab(QWidget(), title)
    menu = WorkspacePageMenu(tabs, ((tabs.widget(3), "sliders"),), (), host,
                             journal=(tabs.widget(1), tabs.widget(2)))
    layout.addWidget(menu)
    layout.addWidget(tabs)
    host.show()

    def shown():
        return [tabs.tabText(i) for i in range(tabs.count()) if tabs.isTabVisible(i)]

    assert shown() == ["Chat"] and not tabs.tabBar().isVisible()
    menu.journal_action.trigger()
    assert shown() == ["Chat", "Actions", "Timeline"] and tabs.tabBar().isVisible()
    tabs.setCurrentIndex(2)
    tabs.setCurrentIndex(0)  # its tab leads back to the chat
    assert shown() == ["Chat"] and not tabs.tabBar().isVisible() and not menu.journal_action.isChecked()
    menu.journal_action.trigger()
    assert tabs.currentIndex() == 2  # the page read last
    tabs.setCurrentIndex(3)
    assert shown() == ["Chat", "Settings"]
    tabs.addTab(QWidget(), "CV")
    tabs.setCurrentIndex(0)
    assert shown() == ["Chat", "CV"] and tabs.tabBar().isVisible()
