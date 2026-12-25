"""Modern account widget with OAuth 2.1 and improved UI"""

from ui_common.compact_icons import set_compact_icon


from ui_common import notifications

import logging
from typing import Optional, Dict, Any
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFrame, QMessageBox, QGroupBox, QGridLayout,
    QSizePolicy, QSpacerItem, QApplication,
)
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QFont, QPalette, QIcon, QPixmap, QGuiApplication, QDesktopServices

from auth_core.auth_manager import ModernAuthManager
from auth.chat.styles import (
    COLORS, primary_button_style, danger_button_style,
    group_box_style, account_icon_style, status_indicator_style, status_color,
)
from settings_core.requirements import require_settings_manager

logger = logging.getLogger(__name__)


_SHOW_MINUTES_UI = False


class ModernAccountWidget(QWidget):
    """Modern account widget with OAuth 2.1 and improved UI"""
    
    # Signals
    login_requested = Signal()
    logout_requested = Signal()
    account_changed = Signal(dict)
    
    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        settings_manager=None,
    ):
        super().__init__(parent)
        self.settings_manager = require_settings_manager(
            settings_manager,
            owner="ModernAccountWidget",
        )
        
        # Authentication manager
        self.auth_manager = ModernAuthManager(
            self,
            settings_manager=self.settings_manager,
        )
        self._connect_auth_signals()
        
        # Account data
        self._account_data: Dict[str, Any] = {
            "logged_in": False,
            "username": "",
            "email": "",
            "remaining_minutes": 0,
            "status": "not_logged_in"
        }
        
        # UI elements
        self._init_ui()
        self._apply_optional_sections_visibility()
        self._setup_styles()

        # Initialize account data for dev mode
        self._init_dev_mode_data()

        # Initial update
        QTimer.singleShot(100, self._initial_refresh)
        
        logger.info("Modern account widget initialized")

    def _init_dev_mode_data(self):
        """Initializing account data for development mode"""
        import os
        if os.environ.get('SCREPH_MODE') == 'development':
            # In dev mode do not set data in advance,
            # let refresh_account itself decide whether to use real or test data
            logger.info("Dev mode initialized - will check for real or test token")

    def _connect_auth_signals(self):
        """Connecting the authentication manager signals"""
        self.auth_manager.account_updated.connect(self._on_account_updated)
        self.auth_manager.auth_error.connect(self._on_auth_error)
        self.auth_manager.auth_success.connect(self._on_auth_success)
        # New signal: device flow started
        self.auth_manager.device_flow_started.connect(self._on_device_flow_started)

    def _init_ui(self):
        """Initializing the user interface"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(15)
        
        # Title
        self._create_header(layout)
        
        columns_layout = QHBoxLayout()
        columns_layout.setSpacing(20)
        
        left_col = QVBoxLayout()
        right_col = QVBoxLayout()
        
        # Main account information
        self._create_account_info(left_col)
        # Device code section (hidden by default)
        self._create_device_flow_section(left_col)
        
        # Usage statistics
        self._create_usage_stats(right_col)
        # Connection status
        self._create_status_section(right_col)
        
        left_col.setAlignment(Qt.AlignTop)
        right_col.setAlignment(Qt.AlignTop)
        
        columns_layout.addLayout(left_col, 1)
        columns_layout.addLayout(right_col, 1)
        
        layout.addLayout(columns_layout)
        
        # Control buttons (at the bottom)
        self._create_control_buttons(layout)
        
        # Stretching element
        layout.addItem(QSpacerItem(20, 20, QSizePolicy.Minimum, QSizePolicy.Expanding))

    def _apply_optional_sections_visibility(self):
        """Hides sections that are not needed for the current build."""
        show_minutes_ui = bool(_SHOW_MINUTES_UI)

        if hasattr(self, "usage_group"):
            self.usage_group.setVisible(show_minutes_ui)
        if hasattr(self, "label_status_caption"):
            self.label_status_caption.setVisible(show_minutes_ui)
        if hasattr(self, "subscription_label"):
            self.subscription_label.setVisible(show_minutes_ui)

    def _create_device_flow_section(self, layout: QVBoxLayout):
        """Creates the section with the device code and links"""
        self.device_group = QGroupBox(self.tr("Вход через устройство"))
        v = QVBoxLayout(self.device_group)
        self.device_info_label = QLabel(self.tr("Перейдите по ссылке и введите код"))
        self.device_info_label.setStyleSheet("color: palette(window-text);")
        v.addWidget(self.device_info_label)

        grid = QGridLayout()
        self.label_code_caption = QLabel(self.tr("Код:"))
        grid.addWidget(self.label_code_caption, 0, 0)
        self.user_code_value = QLabel("-")
        self.user_code_value.setStyleSheet("font-weight: bold; font-size: 18px; letter-spacing: 2px;")
        grid.addWidget(self.user_code_value, 0, 1)

        self.copy_code_btn = QPushButton(self.tr("📋 Копировать код"))
        set_compact_icon(self.copy_code_btn, self.tr("Копировать код"), glyph='copy')
        self.copy_code_btn.clicked.connect(self._copy_device_code)
        grid.addWidget(self.copy_code_btn, 0, 2)

        self.label_link_caption = QLabel(self.tr("Ссылка:"))
        grid.addWidget(self.label_link_caption, 1, 0)
        self.verification_link_value = QLabel("-")
        self.verification_link_value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.verification_link_value.setStyleSheet("color: palette(link);")
        grid.addWidget(self.verification_link_value, 1, 1)

        # Open link button
        self.open_link_btn = QPushButton(self.tr("Открыть страницу подтверждения"))
        self.open_link_btn.clicked.connect(self._open_verification_link)
        v.addLayout(grid)
        v.addWidget(self.open_link_btn)

        self.device_group.setVisible(False)
        layout.addWidget(self.device_group)

    def _open_verification_link(self):
        url = getattr(self, "_verification_open_url", "")
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def _copy_device_code(self):
        """Copies the device code to the clipboard."""
        code = self.user_code_value.text().strip()
        if code and code != "-":
            QApplication.clipboard().setText(code)
            set_compact_icon(self.copy_code_btn, self.tr("Код скопирован"), glyph="copy")
            QTimer.singleShot(2000, lambda: set_compact_icon(self.copy_code_btn, self.tr("Копировать код"), glyph="copy"))

    def _on_device_flow_started(self, data: Dict[str, Any]):
        """Show the code and link when Device Flow has started"""
        try:
            user_code = data.get("user_code") or "-"
            verification_uri_complete = data.get("verification_uri_complete")
            verification_uri = data.get("verification_uri")
            open_url = verification_uri_complete or verification_uri or ""

            self.user_code_value.setText(user_code)
            self.verification_link_value.setText(open_url or "-")
            self._verification_open_url = open_url

            self.device_group.setVisible(True)
            # Also restore the sign-in button so that the user can retry if needed
            self._restore_auth_button()
        except Exception as e:
            logger.error(f"Device Flow display error: {e}")
    
    def _create_header(self, layout: QVBoxLayout):
        """Creating the widget header"""
        header_frame = QFrame()
        header_frame.setFrameStyle(QFrame.StyledPanel)
        header_layout = QHBoxLayout(header_frame)
        
        # Account icon
        self.account_icon = QLabel()
        self.account_icon.setFixedSize(32, 32)
        self.account_icon.setAlignment(Qt.AlignCenter)
        self.account_icon.setStyleSheet("""
            QLabel {
                background-color: #4CAF50;
                border-radius: 16px;
                color: white;
                font-weight: bold;
                font-size: 14px;
            }
        """)
        header_layout.addWidget(self.account_icon)
        
        self.title_label = QLabel(self.tr("Аккаунт Screph"))
        title_font = QFont()
        title_font.setPointSize(12)
        title_font.setBold(True)
        self.title_label.setFont(title_font)
        header_layout.addWidget(self.title_label)
        
        header_layout.addStretch()
        
        # Status indicator
        self.status_indicator = QLabel()
        self.status_indicator.setFixedSize(12, 12)
        self.status_indicator.setStyleSheet("""
            QLabel {
                background-color: #f44336;
                border-radius: 6px;
            }
        """)
        header_layout.addWidget(self.status_indicator)
        
        layout.addWidget(header_frame)
    
    def _create_account_info(self, layout: QVBoxLayout):
        """Creating the account information section"""
        self.account_group = QGroupBox(self.tr("Информация об аккаунте"))
        account_layout = QGridLayout(self.account_group)
        
        self.label_user_caption = QLabel(self.tr("Пользователь:"))
        account_layout.addWidget(self.label_user_caption, 0, 0)
        self.username_label = QLabel(self.tr("Не авторизован"))
        self.username_label.setStyleSheet("font-weight: bold;")
        account_layout.addWidget(self.username_label, 0, 1)
        
        # Email
        self.label_email_caption = QLabel(self.tr("Email:"))
        account_layout.addWidget(self.label_email_caption, 1, 0)
        self.email_label = QLabel("-")
        self.email_label.setStyleSheet("color: palette(window-text);")
        account_layout.addWidget(self.email_label, 1, 1)
        
        # Subscription status
        self.label_status_caption = QLabel(self.tr("Статус:"))
        account_layout.addWidget(self.label_status_caption, 2, 0)
        self.subscription_label = QLabel(self.tr("Не активна"))
        self.subscription_label.setStyleSheet("color: #f44336;")
        account_layout.addWidget(self.subscription_label, 2, 1)
        
        layout.addWidget(self.account_group)
    
    def _create_usage_stats(self, layout: QVBoxLayout):
        """Creating the usage statistics section"""
        self.usage_group = QGroupBox(self.tr("Использование сервиса"))
        usage_layout = QVBoxLayout(self.usage_group)
        
        # Remaining time
        time_layout = QHBoxLayout()
        self.label_remaining_time_caption = QLabel(self.tr("Оставшееся время:"))
        time_layout.addWidget(self.label_remaining_time_caption)
        
        self.remaining_time_label = QLabel(self.tr("0 минут"))
        self.remaining_time_label.setStyleSheet("""
            font-weight: bold;
            font-size: 14px;
            color: #f44336;
        """)
        time_layout.addWidget(self.remaining_time_label)
        time_layout.addStretch()
        
        usage_layout.addLayout(time_layout)
        
        # Usage progress bar
        # Progress bar removed to simplify the UI
        
        # Additional information
        self.usage_info_label = QLabel(self.tr("Авторизуйтесь для просмотра статистики"))
        self.usage_info_label.setStyleSheet("font-size: 11px;")
        self.usage_info_label.setAlignment(Qt.AlignCenter)
        usage_layout.addWidget(self.usage_info_label)
        
        layout.addWidget(self.usage_group)
    
    def _create_control_buttons(self, layout: QVBoxLayout):
        """Creating the control buttons"""
        buttons_layout = QHBoxLayout()
        
        # Sign in/out button
        self.auth_button = QPushButton(self.tr("Войти в аккаунт"))
        self.auth_button.setMinimumHeight(35)
        self.auth_button.clicked.connect(self._on_auth_button_clicked)
        buttons_layout.addWidget(self.auth_button)
        
        # Refresh button
        self.refresh_button = QPushButton(self.tr("Обновить данные аккаунта"))
        set_compact_icon(self.refresh_button, self.tr("Обновить данные аккаунта"), glyph='refresh')
        self.refresh_button.setObjectName("accountRefreshProfile")
        self.refresh_button.setMinimumHeight(35)
        self.refresh_button.clicked.connect(self._on_refresh_clicked)
        buttons_layout.addWidget(self.refresh_button)
        buttons_layout.addStretch(1)
        
        layout.addLayout(buttons_layout)
    
    def _create_status_section(self, layout: QVBoxLayout):
        """Creating the connection status section"""
        self.status_group = QGroupBox(self.tr("Статус подключения"))
        status_layout = QVBoxLayout(self.status_group)
        
        # API status
        api_layout = QHBoxLayout()
        self.label_api_caption = QLabel(self.tr("API сервер:"))
        api_layout.addWidget(self.label_api_caption)
        
        self.api_status_label = QLabel(self.tr("Проверка..."))
        self.api_status_label.setStyleSheet("color: #ff9800;")
        api_layout.addWidget(self.api_status_label)
        api_layout.addStretch()
        
        status_layout.addLayout(api_layout)
        
        # Callback server
        callback_layout = QHBoxLayout()
        self.label_callback_caption = QLabel(self.tr("Callback сервер:"))
        callback_layout.addWidget(self.label_callback_caption)
        
        self.callback_status_label = QLabel(self.tr("Запуск..."))
        self.callback_status_label.setStyleSheet("color: #ff9800;")
        callback_layout.addWidget(self.callback_status_label)
        callback_layout.addStretch()
        
        status_layout.addLayout(callback_layout)
        
        # Callback URL
        self.callback_url_label = QLabel("")
        self.callback_url_label.setStyleSheet("font-size: 10px;")
        self.callback_url_label.setWordWrap(True)
        status_layout.addWidget(self.callback_url_label)
        
        layout.addWidget(self.status_group)


    
    def _setup_styles(self):
        self.setStyleSheet(group_box_style() + primary_button_style())
    
    def _initial_refresh(self):
        """Initial data update"""
        try:
            # Update the callback URL
            callback_url = self.auth_manager.get_callback_url()
            self._callback_url = callback_url
            url_label = self.tr("URL:")
            self.callback_url_label.setText(f"{url_label} {callback_url}")
            self.callback_status_label.setText(self.tr("Активен"))
            self.callback_status_label.setStyleSheet("color: #4CAF50;")
            
            # Start the account update
            self.auth_manager.refresh_account()
            
        except Exception as e:
            logger.error(f"Initial update error: {e}")
    
    def _on_account_updated(self, account_data: Dict[str, Any]):
        """Handling an account data update"""
        try:
            self._account_data = account_data
            self._update_ui_from_account_data()
            self.account_changed.emit(account_data)
            
        except Exception as e:
            logger.error(f"Account UI update error: {e}")
    
    def _update_ui_from_account_data(self):
        """Updating the UI based on the account data"""
        logged_in = self._account_data.get("logged_in", False)
        username = self._account_data.get("username", "")
        email = self._account_data.get("email", "")
        remaining_minutes = self._sanitize_minutes(self._account_data.get("remaining_minutes", 0))
        status = self._account_data.get("status", "unknown")
        
        if logged_in and username:
            # Authorized state
            self._update_logged_in_state(username, email, remaining_minutes)
        else:
            # Unauthorized state
            self._update_logged_out_state(status)
        
        # Update the API status
        self._update_api_status(status)

    def _sanitize_minutes(self, value: Any) -> int:
        """Safely converting a minutes value to a non-negative integer."""
        try:
            return max(0, int(value))
        except Exception:
            try:
                return max(0, int(float(value)))
            except Exception:
                return 0
    
    def _update_logged_in_state(self, username: str, email: str, remaining_minutes: int):
        """Updating the UI for the authorized state"""
        # Account icon
        self.account_icon.setText(username[0].upper() if username else "U")
        self.account_icon.setStyleSheet("""
            QLabel {
                background-color: #4CAF50;
                border-radius: 16px;
                color: white;
                font-weight: bold;
                font-size: 14px;
            }
        """)
        
        # Status indicator
        self.status_indicator.setStyleSheet("""
            QLabel {
                background-color: #4CAF50;
                border-radius: 6px;
            }
        """)
        
        # Account information
        self.username_label.setText(username)
        self.username_label.setStyleSheet("font-weight: bold; color: #4CAF50;")
        
        self.email_label.setText(email or self.tr("Не указан"))
        self.email_label.setStyleSheet("color: palette(window-text);")
        
        # Subscription status
        if remaining_minutes > 0:
            self.subscription_label.setText(self.tr("Активна"))
            self.subscription_label.setStyleSheet("color: #4CAF50; font-weight: bold;")
        else:
            self.subscription_label.setText(self.tr("Истекла"))
            self.subscription_label.setStyleSheet("color: #f44336; font-weight: bold;")
        
        # Remaining time
        self._update_remaining_time(remaining_minutes)
        
        # Button
        self.auth_button.setText(self.tr("Выйти из аккаунта"))
        self.auth_button.setStyleSheet("""
            QPushButton {
                background-color: #f44336;
                color: white;
                border: none;
                border-radius: 6px;
                padding: 8px 16px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #d32f2f;
            }
            QPushButton:pressed {
                background-color: #b71c1c;
            }
        """)
        
        # Usage information
        self.usage_info_label.setText(self.tr("Последнее обновление: сейчас"))
    
    def _update_logged_out_state(self, status: str):
        """Updating the UI for the unauthorized state"""
        # Account icon
        self.account_icon.setText("?")
        self.account_icon.setStyleSheet("""
            QLabel {
                background-color: palette(dark);
                border-radius: 16px;
                color: palette(window-text);
                font-weight: bold;
                font-size: 14px;
            }
        """)
        
        # Status indicator
        self.status_indicator.setStyleSheet("""
            QLabel {
                background-color: #f44336;
                border-radius: 6px;
            }
        """)
        
        # Account information
        self.username_label.setText(self.tr("Не авторизован"))
        self.username_label.setStyleSheet("font-weight: bold;")
        
        self.email_label.setText("-")
        self.email_label.setStyleSheet("color: palette(window-text);")
        
        self.subscription_label.setText(self.tr("Не активна"))
        self.subscription_label.setStyleSheet("color: #f44336;")
        
        # Remaining time
        self._update_remaining_time(0)
        
        # Button
        self.auth_button.setText(self.tr("Войти в аккаунт"))
        self.auth_button.setStyleSheet("""
            QPushButton {
                background-color: #2196F3;
                color: white;
                border: none;
                border-radius: 6px;
                padding: 8px 16px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #1976D2;
            }
            QPushButton:pressed {
                background-color: #0D47A1;
            }
        """)
        
        # Usage information
        status_messages = {
            "not_logged_in": self.tr("Авторизуйтесь для просмотра статистики"),
            "token_invalid": self.tr("Токен недействителен, требуется повторная авторизация"),
            "error": self.tr("Ошибка подключения к серверу"),
            "logged_out": self.tr("Вы вышли из аккаунта"),
        }
        self.usage_info_label.setText(status_messages.get(status, self.tr("Неизвестный статус")))
    
    def _update_remaining_time(self, minutes: int):
        """Updating the remaining time display"""
        minutes = self._sanitize_minutes(minutes)
        if minutes > 0:
            hours = minutes // 60
            mins = minutes % 60
            
            if hours > 0:
                time_text = QCoreApplication.translate(
                    "AccountMessages",
                    "{hours} ч {mins} мин",
                ).format(hours=hours, mins=mins)
            else:
                time_text = QCoreApplication.translate(
                    "AccountMessages",
                    "{mins} мин",
                ).format(mins=mins)
            
            self.remaining_time_label.setText(time_text)
            self.remaining_time_label.setStyleSheet("""
                font-weight: bold;
                font-size: 14px;
                color: #4CAF50;
            """)
            
            # Progress bar removed
        
        else:
            self.remaining_time_label.setText(self.tr("0 минут"))
            self.remaining_time_label.setStyleSheet("""
                font-weight: bold;
                font-size: 14px;
                color: #f44336;
            """)
            # Progress bar removed
        
    def _update_api_status(self, status: str):
        """Updating the API status"""
        if status in ["success", "logged_out"]:
            self.api_status_label.setText(self.tr("Подключен"))
            self.api_status_label.setStyleSheet("color: #4CAF50;")
        elif status == "token_invalid":
            self.api_status_label.setText(self.tr("Токен недействителен"))
            self.api_status_label.setStyleSheet("color: #ff9800;")
        elif status == "error":
            self.api_status_label.setText(self.tr("Ошибка подключения"))
            self.api_status_label.setStyleSheet("color: #f44336;")
        else:
            self.api_status_label.setText(self.tr("Проверка..."))
            self.api_status_label.setStyleSheet("color: #ff9800;")
    
    def _on_auth_button_clicked(self):
        """Handling a press of the sign in/out button"""
        try:
            if self._account_data.get("logged_in", False):
                # Sign out of the account
                reply = QMessageBox.question(
                    self,
                    self.tr("Подтверждение выхода"),
                    self.tr("Вы уверены, что хотите выйти из аккаунта?"),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No
                )
                
                if reply == QMessageBox.Yes:
                    self.auth_manager.logout()
                    self.logout_requested.emit()
            else:
                # Sign in to the account
                self.auth_button.setEnabled(False)
                self.auth_button.setText(self.tr("Открытие браузера..."))
                
                try:
                    # Switch to the Device Authorization flow for sign-in
                    self.auth_manager.login_with_device_flow()
                    self.login_requested.emit()
                    
                    # Restore the button after 3 seconds
                    QTimer.singleShot(3000, self._restore_auth_button)
                    
                except Exception as e:
                    logger.error(f"Error opening the authorization page: {e}")
                    self._restore_auth_button()
                    
        except BaseException as e:
            # Catch KeyboardInterrupt and other critical exceptions so as not to crash on exit/stop
            if isinstance(e, KeyboardInterrupt):
                logger.warning("Operation interrupted by the user (KeyboardInterrupt) in the authorization button handler")
            else:
                logger.error(f"Error handling the authorization button: {e}")
            self._restore_auth_button()
    
    def _restore_auth_button(self):
        """Restoring the state of the authorization button"""
        self.auth_button.setEnabled(True)
        if self._account_data.get("logged_in", False):
            self.auth_button.setText(self.tr("Выйти из аккаунта"))
        else:
            self.auth_button.setText(self.tr("Войти в аккаунт"))
    
    def _on_refresh_clicked(self):
        """Handling a press of the refresh button"""
        try:
            self.refresh_button.setEnabled(False)
            set_compact_icon(self.refresh_button, self.tr("Обновление..."), glyph='refresh')
            
            # Start the update
            self.auth_manager.refresh_account()
            
            # Restore the button after 2 seconds
            QTimer.singleShot(2000, self._restore_refresh_button)
            
        except Exception as e:
            logger.error(f"Update error: {e}")
            self._restore_refresh_button()
    
    def _restore_refresh_button(self):
        """Restoring the state of the refresh button"""
        self.refresh_button.setEnabled(True)
        set_compact_icon(self.refresh_button, self.tr("Обновить данные аккаунта"), glyph='refresh')
    
    def _on_auth_error(self, error_message: str):
        """Handling an authentication error"""
        logger.error(f"Authentication error: {error_message}")
        
        notifications.warning(
            self,
            self.tr("Ошибка аутентификации"),
            self.tr("Произошла ошибка при аутентификации:\n{error_message}").format(
                error_message=error_message
            ),
        )
        
        self._restore_auth_button()
    
    def _on_auth_success(self, auth_data: Dict[str, Any]):
        """Handling successful authentication"""
        logger.info("Authentication succeeded")
        
        # Non-modal notification with a "Close" button, closes automatically after 2 seconds
        username = auth_data.get('username') or auth_data.get('user') or QCoreApplication.translate(
            "AccountMessages",
            "Пользователь",
        )
        box = QMessageBox(self)
        box.setWindowTitle(self.tr("Успешная регистрация"))
        box.setText(
            self.tr("Добро пожаловать, {username}!\nВы успешно авторизованы.").format(
                username=username
            )
        )
        box.setIcon(QMessageBox.Information)
        box.setStandardButtons(QMessageBox.Close)
        box.setDefaultButton(QMessageBox.Close)
        box.setWindowModality(Qt.NonModal)
        box.setAttribute(Qt.WA_DeleteOnClose)
        
        # Keep a reference so that the object is not destroyed by GC too early
        self._success_msg_box = box
        box.finished.connect(lambda _: setattr(self, "_success_msg_box", None))
        
        box.show()
        
        # Automatic closing after 2 seconds (and clearing the reference)
        def _auto_close_success():
            msg = getattr(self, "_success_msg_box", None)
            if msg is not None:
                try:
                    msg.close()
                finally:
                    self._success_msg_box = None
        QTimer.singleShot(2000, _auto_close_success)
        
        self._restore_auth_button()
    
    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def cleanup(self):
        """Stops background auth resources before the window closes."""
        try:
            self.auth_manager.stop()
        except Exception as e:
            logger.error(f"Error cleaning up the account widget: {e}")
    
    def retranslate_ui(self):
        """Updating all text elements on a language change."""
        # Group titles
        self.account_group.setTitle(self.tr("Информация об аккаунте"))
        self.usage_group.setTitle(self.tr("Использование сервиса"))
        self.status_group.setTitle(self.tr("Статус подключения"))
        self.device_group.setTitle(self.tr("Вход через устройство"))
        self.title_label.setText(self.tr("Аккаунт Screph"))

        # Field labels (do not overwrite values — _update_ui_from_account_data will update them)
        self.label_user_caption.setText(self.tr("Пользователь:"))
        self.label_email_caption.setText(self.tr("Email:"))
        self.label_status_caption.setText(self.tr("Статус:"))
        self.label_remaining_time_caption.setText(self.tr("Оставшееся время:"))

        # Buttons
        set_compact_icon(self.refresh_button, self.tr("Обновить данные аккаунта") if self.refresh_button.isEnabled()
            else self.tr("Обновление..."), glyph='refresh')
        self.open_link_btn.setText(self.tr("Открыть страницу подтверждения"))
        set_compact_icon(self.copy_code_btn, self.tr("Копировать код"), glyph="copy")

        # Connection status — labels
        self.label_api_caption.setText(self.tr("API сервер:"))
        self.label_callback_caption.setText(self.tr("Callback сервер:"))
        if hasattr(self, "_callback_url"):
            url_label = self.tr("URL:")
            self.callback_url_label.setText(f"{url_label} {self._callback_url}")

        # Device flow section
        self.device_info_label.setText(self.tr("Перейдите по ссылке и введите код"))
        self.label_code_caption.setText(self.tr("Код:"))
        self.label_link_caption.setText(self.tr("Ссылка:"))

        # Update all dynamic values based on the current data
        self._update_ui_from_account_data()


# Alias for backward compatibility
AccountWidget = ModernAccountWidget
