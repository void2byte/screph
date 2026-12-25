"""Fallback implementations for optional Screph features."""

from __future__ import annotations

from ui_common import notifications

import logging
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QGroupBox,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QVBoxLayout,
    QWidget,
)


logger = logging.getLogger(__name__)


ACCOUNT_FEATURE_UNAVAILABLE_MESSAGE = (
    "Account features are not available in this build."
)


class StubAuthManager(QObject):
    """Safe auth manager fallback for community builds."""

    account_updated = Signal(dict)
    auth_error = Signal(str)
    auth_success = Signal(dict)
    device_flow_started = Signal(dict)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._account_data = {
            "logged_in": False,
            "username": "",
            "email": "",
            "remaining_minutes": 0,
            "status": "feature_unavailable",
        }

    def get_access_token(self) -> str:
        return ""

    def handle_secure_oauth_callback(self, callback_uri: str) -> bool:
        _ = callback_uri
        self.auth_error.emit(ACCOUNT_FEATURE_UNAVAILABLE_MESSAGE)
        return False

    def get_callback_url(self) -> str:
        return ""

    def refresh_account(self) -> dict[str, Any]:
        payload = dict(self._account_data)
        self.account_updated.emit(payload)
        return payload

    def login_with_device_flow(self, scope: str = "") -> None:
        _ = scope
        self.auth_error.emit(ACCOUNT_FEATURE_UNAVAILABLE_MESSAGE)

    def logout(self) -> None:
        payload = dict(self._account_data)
        payload["status"] = "logged_out"
        self.account_updated.emit(payload)

    def stop(self) -> None:
        return

    def is_logged_in(self) -> bool:
        return False

    def get_user_info(self) -> dict[str, Any]:
        return {}


class AccountWidgetStub(QWidget):
    """Minimal account page used when account packages are unavailable."""

    login_requested = Signal()
    logout_requested = Signal()
    account_changed = Signal(dict)

    def __init__(self, parent: QWidget | None = None, *, settings_manager=None):
        _ = settings_manager
        super().__init__(parent)
        self.auth_manager = StubAuthManager(self)
        self._setup_ui()
        self.auth_manager.account_updated.connect(self.account_changed.emit)
        self.auth_manager.auth_error.connect(self._show_auth_unavailable_message)
        self.auth_manager.refresh_account()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(15)

        header_frame = QFrame(self)
        header_layout = QVBoxLayout(header_frame)
        header_layout.setContentsMargins(0, 0, 0, 0)
        self.title_label = QLabel(self.tr("Screph account"))
        self.title_label.setStyleSheet("font-size: 16px; font-weight: bold;")
        self.message_label = QLabel(
            self.tr(
                "Account and premium desktop integrations are not available in this build."
            )
        )
        self.message_label.setWordWrap(True)
        self.message_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        header_layout.addWidget(self.title_label)
        header_layout.addWidget(self.message_label)
        layout.addWidget(header_frame)

        self.account_group = QGroupBox(self.tr("Account information"))
        account_layout = QGridLayout(self.account_group)
        self.label_user_caption = QLabel(self.tr("User:"))
        self.username_label = QLabel(self.tr("Community build"))
        self.label_email_caption = QLabel(self.tr("Email:"))
        self.email_label = QLabel("-")
        self.label_status_caption = QLabel(self.tr("Status:"))
        self.subscription_label = QLabel(self.tr("Unavailable"))
        account_layout.addWidget(self.label_user_caption, 0, 0)
        account_layout.addWidget(self.username_label, 0, 1)
        account_layout.addWidget(self.label_email_caption, 1, 0)
        account_layout.addWidget(self.email_label, 1, 1)
        account_layout.addWidget(self.label_status_caption, 2, 0)
        account_layout.addWidget(self.subscription_label, 2, 1)
        layout.addWidget(self.account_group)

        self.usage_group = QGroupBox(self.tr("Service usage"))
        usage_layout = QVBoxLayout(self.usage_group)
        self.usage_info_label = QLabel(
            self.tr("Premium account metrics are not available in the community build.")
        )
        self.usage_info_label.setWordWrap(True)
        usage_layout.addWidget(self.usage_info_label)
        layout.addWidget(self.usage_group)

        button_row = QVBoxLayout()
        self.auth_button = QPushButton(self.tr("Open account docs"))
        self.auth_button.clicked.connect(self._handle_auth_button_clicked)
        button_row.addWidget(self.auth_button)
        layout.addLayout(button_row)
        layout.addItem(
            QSpacerItem(
                20,
                40,
                QSizePolicy.Policy.Minimum,
                QSizePolicy.Policy.Expanding,
            )
        )

        # Keep parity with the real widget: premium/minutes sections stay hidden.
        self.usage_group.hide()
        self.label_status_caption.hide()
        self.subscription_label.hide()

    def _handle_auth_button_clicked(self) -> None:
        self.login_requested.emit()
        self.auth_manager.login_with_device_flow(scope="profile")

    def _show_auth_unavailable_message(self, message: str) -> None:
        if not self.isVisible():
            logger.info("Account feature unavailable: %s", message)
            return
        notifications.information(
            self,
            self.tr("Account unavailable"),
            message,
        )

    def cleanup(self) -> None:
        self.auth_manager.stop()

    def retranslate_ui(self) -> None:
        self.title_label.setText(self.tr("Screph account"))
        self.message_label.setText(
            self.tr(
                "Account and premium desktop integrations are not available in this build."
            )
        )
        self.account_group.setTitle(self.tr("Account information"))
        self.label_user_caption.setText(self.tr("User:"))
        self.username_label.setText(self.tr("Community build"))
        self.label_email_caption.setText(self.tr("Email:"))
        self.label_status_caption.setText(self.tr("Status:"))
        self.subscription_label.setText(self.tr("Unavailable"))
        self.usage_group.setTitle(self.tr("Service usage"))
        self.usage_info_label.setText(
            self.tr("Premium account metrics are not available in the community build.")
        )
        self.auth_button.setText(self.tr("Open account docs"))
