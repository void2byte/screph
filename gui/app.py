"""Application class for Screph."""

import sys
import os
import time
import logging
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import (
    QLocale,
    QUrl,
    QObject,
    Slot,
    Qt,
    QTimer,
    QThread,
    Signal,
    QtMsgType,
    qInstallMessageHandler,
)
from PySide6.QtGui import QPalette, QColor, QGuiApplication
from PySide6.QtGui import QDesktopServices

try:
    from gui.docs.refresh import (
        refresh_documentation_from_remote,
        should_refresh_documentation,
    )

    _DOCS_REFRESH_AVAILABLE = True
except ImportError:
    refresh_documentation_from_remote = None
    should_refresh_documentation = None
    _DOCS_REFRESH_AVAILABLE = False
from gui.main_window import MainWindow
from gui.theme import (
    configure_platform_darkmode,
    apply_global_theme as theme_apply_global_theme,
    apply_titlebar_scheme_from_settings,
    detect_system_dark as theme_detect_system_dark,
    connect_color_scheme_listener,
    install_titlebar_auto_apply,
)
from screen_selector.tray.app import ScreenSelectorTrayApp
from translation_manager import get_translation_manager, cleanup_translation_manager
from settings_modules.settings_manager import SettingsManager
from optional_features.codegen import (
    list_codegen_instances,
    request_codegen_shutdown,
    terminate_codegen_instances,
)
from utils.crash_reporting import (
    build_diagnostics_bundle_for_report,
    get_latest_saved_crash_report,
    remember_prompted_saved_crash_report,
    report_handled_exception,
    should_offer_saved_crash_report,
)
from utils.update_service import (
    check_for_updates,
    get_startup_update_check_delay_ms,
    mark_startup_update_check_completed,
    remember_prompted_update_version,
    schedule_update_manager_launch,
    should_prompt_for_update,
    should_run_startup_update_check,
)
from utils.diagnostics_upload import upload_diagnostics_bundle
from voice_control.utils.wheel_event_filter import apply_wheel_filter_to_app

logger = logging.getLogger(__name__)
_qt_message_handler_installed = False


def _score_cyrillic_text(text: str) -> int:
    score = 0
    for ch in text:
        if "\u0400" <= ch <= "\u04FF":
            score += 2
        elif ch in "╬╨╤╥╫╪╟╧╬╒╕╔╚╩╦╥╠╡╢°ўєїЃѓ…†‡€‰Љ‹ЊЋЏ":
            score -= 1
    return score


def _normalize_qt_message_text(message: str) -> str:
    text = str(message or "")
    if not text:
        return text

    best_text = text
    best_score = _score_cyrillic_text(text)
    for src_encoding in ("cp866", "cp1251", "cp437", "cp850", "latin1"):
        for dst_encoding in ("cp1251", "cp866", "utf-8"):
            if src_encoding == dst_encoding:
                continue
            try:
                candidate = text.encode(src_encoding).decode(dst_encoding)
            except Exception:
                continue
            candidate_score = _score_cyrillic_text(candidate)
            if candidate_score > best_score:
                best_text = candidate
                best_score = candidate_score
    return best_text


def _qt_message_handler(mode, context, message):
    text = _normalize_qt_message_text(message)
    category = getattr(context, "category", "") or "qt"
    file_name = getattr(context, "file", "") or ""
    line_no = getattr(context, "line", 0) or 0
    if file_name and line_no:
        text = f"{text} [{os.path.basename(file_name)}:{line_no}]"

    qt_logger = logging.getLogger(f"qt.{category}")
    if mode == QtMsgType.QtDebugMsg:
        qt_logger.debug(text)
    elif mode == QtMsgType.QtInfoMsg:
        qt_logger.info(text)
    elif mode == QtMsgType.QtWarningMsg:
        qt_logger.warning(text)
    elif mode == QtMsgType.QtCriticalMsg:
        qt_logger.error(text)
    else:
        qt_logger.critical(text)


def _install_qt_message_handler() -> None:
    global _qt_message_handler_installed
    if _qt_message_handler_installed:
        return
    qInstallMessageHandler(_qt_message_handler)
    _qt_message_handler_installed = True


class StartupUpdateCheckWorker(QThread):
    result_ready = Signal(object)

    def run(self):
        self.result_ready.emit(check_for_updates())


class DocumentationRefreshWorker(QThread):
    result_ready = Signal(object)

    def run(self):
        if refresh_documentation_from_remote is None:
            self.result_ready.emit(None)
            return
        self.result_ready.emit(refresh_documentation_from_remote())


class Application(QObject):
    """Main application class for Screph."""

    def __init__(self, argv):
        super().__init__()
        _install_qt_message_handler()
        try:
            configure_platform_darkmode()
        except Exception as exc:
            logger.exception("Failed to configure platform dark mode")
            report_handled_exception(
                "app.configure_platform_darkmode",
                exc,
            )
        extra = []
        try:
            if os.name == "nt":
                extra = ["-platform", "windows:darkmode=2"]
        except Exception:
            extra = []
        try:
            args = list(argv) + extra
        except Exception:
            args = argv
        self.app = QApplication(args)
        self.app.setStyleSheet(
            "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
            "QComboBox { min-width: 0px; qproperty-sizeAdjustPolicy: AdjustToContents; qproperty-minimumContentsLength: 0; }"
        )
        try:
            apply_wheel_filter_to_app(self.app)
        except Exception as exc:
            logger.exception("Failed to install wheel event filter")
            report_handled_exception("app.apply_wheel_filter", exc)
        self.settings_manager = SettingsManager.instance()
        self._update_shutdown_in_progress = False
        self._startup_update_worker = None
        self._documentation_refresh_worker = None
        self.main_window = None
        self.tray_app = None
        setattr(self.app, "_screph_controller", self)

        # Регистрируем обработчик custom URI scheme (screph)
        QDesktopServices.setUrlHandler("screph", self, "handle_custom_uri")
        try:
            connect_color_scheme_listener(self.app)
        except Exception as exc:
            logger.exception("Failed to connect color scheme listener")
            report_handled_exception("app.connect_color_scheme_listener", exc)
        try:
            install_titlebar_auto_apply(self.app)
        except Exception as exc:
            logger.exception("Failed to install titlebar auto apply")
            report_handled_exception("app.install_titlebar_auto_apply", exc)

    def _record_handled_exception(
        self,
        kind: str,
        exc: BaseException,
        *,
        context: dict | None = None,
    ) -> None:
        report_handled_exception(kind, exc, context=context)

    def _make_guarded_callback(self, label: str, callback):
        def _wrapped():
            try:
                return callback()
            except Exception as exc:
                logger.exception("Startup callback failed: %s", label)
                self._record_handled_exception(
                    f"app.startup_callback.{label}",
                    exc,
                    context={"callback": label},
                )
                return None

        return _wrapped

    def initialize_translations(self):
        """Initialize the translation system."""
        try:
            translation_manager = get_translation_manager(self.settings_manager)
            current_language = translation_manager.default_language
            success = translation_manager.change_language(current_language)
            if success:
                logger.info(
                    f"Translations initialized with language: {current_language}"
                )
            else:
                logger.warning(
                    f"Failed to load language {current_language}, using default"
                )
            return success
        except Exception as e:
            logger.error(f"Error initializing translations: {e}")
            return False

    @Slot(QUrl)
    def handle_custom_uri(self, url: QUrl):
        """Обработка custom URI scheme для OAuth callback"""
        try:
            callback_uri = url.toString()
            logger.info(f"Получен custom URI callback: {callback_uri}")

            # Передаем callback в auth manager главного окна
            if self.main_window and hasattr(self.main_window, "auth_manager"):
                success = self.main_window.auth_manager.handle_secure_oauth_callback(
                    callback_uri
                )
                if success:
                    logger.info("Secure OAuth callback успешно обработан")
                else:
                    logger.error("Ошибка обработки secure OAuth callback")
            else:
                logger.warning(
                    "Главное окно или auth manager недоступны для обработки callback"
                )

        except Exception as e:
            logger.error(f"Ошибка обработки custom URI: {e}")

    def handle_oauth_callback(self, callback_uri: str):
        """Обработка OAuth callback при запуске через командную строку"""
        try:
            logger.info(f"Обработка OAuth callback из командной строки: {callback_uri}")

            # Если главное окно еще не создано, создаем его
            if not self.main_window:
                self.main_window = MainWindow()

            # Передаем callback в auth manager через account_widget
            if hasattr(self.main_window, "account_widget") and hasattr(
                self.main_window.account_widget, "auth_manager"
            ):
                success = self.main_window.account_widget.auth_manager.handle_secure_oauth_callback(
                    callback_uri
                )
                if success:
                    logger.info("OAuth callback успешно обработан из командной строки")
                    # Показываем главное окно после успешной авторизации
                    self.main_window.show()
                    self.main_window.raise_()
                    self.main_window.activateWindow()
                else:
                    logger.error("Ошибка обработки OAuth callback из командной строки")
            else:
                logger.warning("Auth manager недоступен для обработки callback")

        except Exception as e:
            logger.error(f"Ошибка обработки OAuth callback из командной строки: {e}")

    def setup_ui(self):
        """Set up the main UI components."""
        self.app.setApplicationName("Screph")
        self.app.setApplicationVersion("1.0")
        self.app.setOrganizationName("Screph Team")
        self.app.setQuitOnLastWindowClosed(False)
        self._apply_color_scheme()

        self.initialize_translations()

        self.tray_app = ScreenSelectorTrayApp(self.settings_manager)
        self.main_window = MainWindow()

        # Настройка callback для уведомления о неудачном запуске dev сервера
        self._setup_dev_server_notification_callback()

        try:
            apply_titlebar_scheme_from_settings()
        except Exception as exc:
            logger.exception("Failed to apply titlebar scheme during setup_ui")
            self._record_handled_exception(
                "app.setup_ui.apply_titlebar_scheme.initial",
                exc,
            )
        self.tray_app.set_main_window(self.main_window)
        self.main_window.tray_app = self.tray_app
        self.main_window.show()
        if self.settings_manager.get_setting(
            "selection.auto_start_screen_selectors", True, expected_type=bool
        ):
            QTimer.singleShot(
                200,
                self._make_guarded_callback(
                    "auto_start_screen_selectors",
                    self.tray_app.select_elements,
                ),
            )
        self._schedule_startup_documentation_refresh()
        self._schedule_startup_crash_report_prompt()
        self._schedule_startup_update_check()
        try:
            apply_titlebar_scheme_from_settings()
        except Exception as exc:
            logger.exception("Failed to apply titlebar scheme after startup scheduling")
            self._record_handled_exception(
                "app.setup_ui.apply_titlebar_scheme.final",
                exc,
            )

    def _schedule_startup_documentation_refresh(self):
        if not _DOCS_REFRESH_AVAILABLE or should_refresh_documentation is None:
            logger.info("Startup documentation refresh disabled: gui.docs is not available")
            return
        try:
            should_run, reason = should_refresh_documentation()
        except Exception as exc:
            logger.error("Failed to evaluate startup documentation refresh: %s", exc)
            return

        if not should_run:
            logger.info("Startup documentation refresh skipped: %s", reason)
            return

        delay_ms = 1200
        logger.info(
            "Startup documentation refresh scheduled in %s ms: %s",
            delay_ms,
            reason,
        )
        QTimer.singleShot(
            delay_ms,
            self._make_guarded_callback(
                "startup_documentation_refresh",
                self._start_startup_documentation_refresh,
            ),
        )

    def _start_startup_documentation_refresh(self):
        if not _DOCS_REFRESH_AVAILABLE or should_refresh_documentation is None:
            return
        try:
            should_run, reason = should_refresh_documentation()
        except Exception as exc:
            logger.error("Failed before startup documentation refresh: %s", exc)
            return

        if not should_run:
            logger.info("Startup documentation refresh cancelled: %s", reason)
            return

        if (
            self._documentation_refresh_worker
            and self._documentation_refresh_worker.isRunning()
        ):
            logger.info("Startup documentation refresh is already running")
            return

        self._documentation_refresh_worker = DocumentationRefreshWorker(self)
        self._documentation_refresh_worker.result_ready.connect(
            self._on_startup_documentation_refresh_finished
        )
        self._documentation_refresh_worker.finished.connect(
            self._cleanup_startup_documentation_refresh_worker
        )
        self._documentation_refresh_worker.start()

    def _cleanup_startup_documentation_refresh_worker(self):
        worker = self._documentation_refresh_worker
        self._documentation_refresh_worker = None
        if worker is not None:
            worker.deleteLater()

    def _on_startup_documentation_refresh_finished(self, result):
        if result is None:
            logger.warning("Startup documentation refresh finished without result")
            return

        if getattr(result, "skipped", False):
            logger.info("Startup documentation refresh skipped: %s", result.reason)
            return

        if not getattr(result, "updated", False):
            logger.warning(
                "Startup documentation refresh failed: %s",
                getattr(result, "error_message", "") or result.reason,
            )
            return

        logger.info("Startup documentation refresh completed: %s", result.reason)
        try:
            documentation_tab = getattr(self.main_window, "documentation_tab", None)
            if documentation_tab and hasattr(documentation_tab, "reload_content"):
                documentation_tab.reload_content()
        except Exception as exc:
            logger.warning("Failed to reload documentation tab after refresh: %s", exc)

    def _schedule_startup_crash_report_prompt(self):
        report = get_latest_saved_crash_report()
        if not should_offer_saved_crash_report(self.settings_manager, report):
            if report is not None:
                logger.info(
                    "Startup crash-report prompt skipped for session %s",
                    report.session_id,
                )
            return

        delay_ms = 1600
        logger.info(
            "Startup crash-report prompt scheduled in %s ms for session %s",
            delay_ms,
            report.session_id if report is not None else "",
        )
        QTimer.singleShot(
            delay_ms,
            self._make_guarded_callback(
                "startup_crash_report_prompt",
                self._offer_startup_crash_report_prompt,
            ),
        )

    def _offer_startup_crash_report_prompt(self):
        report = get_latest_saved_crash_report()
        if not should_offer_saved_crash_report(self.settings_manager, report):
            return
        if report is None or self.main_window is None:
            return

        remember_prompted_saved_crash_report(self.settings_manager, report)
        answer = QMessageBox.question(
            self.main_window,
            self.tr("Отправка crash-report"),
            self._build_startup_crash_report_prompt_text(report),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            logger.info(
                "User skipped startup crash-report upload for session %s",
                report.session_id,
            )
            return

        self._upload_saved_crash_report(report)

    def _build_startup_crash_report_prompt_text(self, report) -> str:
        lines = [self.tr("Во время предыдущего запуска приложение завершилось аварийно.")]
        if getattr(report, "exception_type", "") and getattr(
            report, "exception_message", ""
        ):
            lines.append(
                self.tr("Ошибка: {}: {}").format(
                    report.exception_type,
                    report.exception_message,
                )
            )
        elif getattr(report, "exception_message", ""):
            lines.append(
                self.tr("Ошибка: {}").format(report.exception_message)
            )
        elif getattr(report, "has_faulthandler_log", False):
            lines.append(self.tr("Предыдущий запуск завершился нативным сбоем."))
        else:
            lines.append(
                self.tr("Предыдущий запуск завершился без clean shutdown.")
            )

        updated_at = str(getattr(report, "updated_at", "") or "").strip()
        if updated_at:
            lines.append(
                self.tr("Время crash-report: {}").format(
                    updated_at.replace("T", " ").replace("Z", " UTC")
                )
            )
        lines.append(self.tr("Найден отчет: {}").format(str(report.report_dir)))
        lines.append("")
        lines.append(
            self.tr("Отправить diagnostics bundle этого сбоя на сервер сейчас?")
        )
        return "\n".join(lines)

    def _focus_main_window_page(self, page_widget):
        if self.main_window is None or page_widget is None:
            return False
        try:
            page_index = self.main_window._page_widgets.index(page_widget)
        except Exception as exc:
            logger.warning("Failed to resolve page index for startup prompt target", exc_info=exc)
            self._record_handled_exception(
                "app.focus_main_window_page.lookup",
                exc,
            )
            return False
        try:
            self.main_window._select_page_index(page_index)
            self.main_window.show()
            self.main_window.raise_()
            self.main_window.activateWindow()
            return True
        except Exception as exc:
            logger.warning("Failed to focus startup prompt target page: %s", exc)
            return False

    def _upload_saved_crash_report(self, report) -> None:
        title = self.tr("Отправка crash-report")
        auth_manager = getattr(self.main_window, "auth_manager", None)
        token = ""
        if auth_manager is not None:
            try:
                token = str(auth_manager.get_access_token() or "").strip()
            except Exception as exc:
                logger.warning(
                    "Failed to read auth token for startup crash-report upload: %s",
                    exc,
                )

        if not token:
            open_account = QMessageBox.question(
                self.main_window,
                title,
                self.tr(
                    "Для отправки crash-report нужно войти в аккаунт.\n\nОткрыть вкладку Аккаунт сейчас?"
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if open_account == QMessageBox.StandardButton.Yes:
                self._focus_main_window_page(
                    getattr(self.main_window, "account_widget", None)
                )
            return

        bundle_path = build_diagnostics_bundle_for_report(report.report_dir)
        if bundle_path is None:
            QMessageBox.warning(
                self.main_window,
                title,
                self.tr("Не удалось подготовить diagnostics bundle для отправки."),
            )
            return

        result = upload_diagnostics_bundle(
            token,
            bundle_path=bundle_path,
            source="desktop_startup_crash_prompt",
            metadata={
                "startup_prompt": True,
                "saved_report_session_id": report.session_id,
            },
        )
        if result.ok:
            if result.report_id is not None:
                message = self.tr("Crash-report отправлен на сервер: #{}, {}").format(
                    result.report_id,
                    result.message,
                )
            else:
                message = self.tr("Crash-report отправлен на сервер: {}").format(
                    result.message
                )
            QMessageBox.information(self.main_window, title, message)
            try:
                logging_tab = getattr(self.main_window, "logging_settings_tab", None)
                if logging_tab is not None and hasattr(
                    logging_tab, "_refresh_crash_status"
                ):
                    logging_tab._refresh_crash_status()
            except Exception as exc:
                logger.warning("Failed to refresh logging tab after crash-report upload", exc_info=exc)
                self._record_handled_exception(
                    "app.upload_saved_crash_report.refresh_logging_tab",
                    exc,
                )
            return

        QMessageBox.warning(
            self.main_window,
            title,
            self.tr("Не удалось отправить crash-report: {}").format(result.message),
        )

    def _schedule_startup_update_check(self):
        try:
            should_run, reason = should_run_startup_update_check(self.settings_manager)
        except Exception as exc:
            logger.error("Ошибка при подготовке автопроверки обновлений: %s", exc)
            return

        if not should_run:
            logger.info("Автопроверка обновлений пропущена: %s", reason)
            return

        delay_ms = get_startup_update_check_delay_ms(self.settings_manager)
        logger.info("Автопроверка обновлений запланирована через %s мс", delay_ms)
        QTimer.singleShot(
            delay_ms,
            self._make_guarded_callback(
                "startup_update_check",
                self._start_startup_update_check,
            ),
        )

    def _start_startup_update_check(self):
        try:
            should_run, reason = should_run_startup_update_check(self.settings_manager)
        except Exception as exc:
            logger.error("Ошибка перед запуском автопроверки обновлений: %s", exc)
            return

        if not should_run:
            logger.info("Автопроверка обновлений отменена: %s", reason)
            return

        if self._startup_update_worker and self._startup_update_worker.isRunning():
            logger.info("Автопроверка обновлений уже выполняется")
            return

        self._startup_update_worker = StartupUpdateCheckWorker(self)
        self._startup_update_worker.result_ready.connect(
            self._on_startup_update_check_finished
        )
        self._startup_update_worker.finished.connect(
            self._cleanup_startup_update_worker
        )
        self._startup_update_worker.start()

    def _cleanup_startup_update_worker(self):
        worker = self._startup_update_worker
        self._startup_update_worker = None
        if worker is not None:
            worker.deleteLater()

    def _on_startup_update_check_finished(self, result):
        mark_startup_update_check_completed(self.settings_manager)

        if result is None:
            logger.warning("Автопроверка обновлений завершилась без результата")
            return

        if not result.checked_successfully:
            logger.warning(
                "Автопроверка обновлений не удалась: %s", result.error_message
            )
            return

        if not result.is_update_available:
            remember_prompted_update_version(self.settings_manager, "")
            logger.info(
                "Обновления не найдены. Текущая версия: %s", result.current_version
            )
            return

        prompt_token = result.prompt_token or result.latest_version
        if not should_prompt_for_update(self.settings_manager, prompt_token):
            logger.info(
                "Обновление %s уже предлагалось пользователю ранее",
                prompt_token,
            )
            return

        remember_prompted_update_version(self.settings_manager, prompt_token)
        self._notify_update_available(result)

    def _notify_update_available(self, result):
        current_version = str(getattr(result, "current_version", "") or "").strip()
        latest_version = str(getattr(result, "latest_version", "") or "").strip()
        package_title = str(getattr(result, "package_title", "") or "").strip()
        available_updates = tuple(getattr(result, "available_updates", ()) or ())

        if len(available_updates) > 1:
            title = "Доступны обновления компонентов"
            tray_message = (
                f"Найдены обновления для {len(available_updates)} компонентов Screph. "
                "Откройте менеджер обновлений, чтобы установить их."
            )
            dialog_text = (
                "Доступны обновления компонентов Screph.\n\n"
                f"Количество компонентов: {len(available_updates)}\n"
                f"Самое новое обновление: {latest_version}\n\n"
                "Открыть менеджер обновлений сейчас?"
            )
        else:
            target_label = package_title or "Screph"
            title = "Доступно обновление"
            tray_message = (
                f"Найдена версия {latest_version} для {target_label}. "
                "Откройте менеджер обновлений, чтобы установить ее."
            )
            dialog_text = (
                "Доступна новая версия Screph.\n\n"
                f"Компонент: {target_label}\n"
                f"Текущая версия: {current_version}\n"
                f"Доступная версия: {latest_version}\n\n"
                "Открыть менеджер обновлений сейчас?"
            )

        if self.tray_app and hasattr(self.tray_app, "show_notification"):
            try:
                self.tray_app.show_notification(title, tray_message, 6000)
            except Exception as exc:
                logger.warning(
                    "Не удалось показать tray-уведомление об обновлении: %s", exc
                )

        if not self.main_window:
            logger.info("Главное окно недоступно для prompt об обновлении")
            return

        answer = QMessageBox.question(
            self.main_window,
            title,
            dialog_text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )

        if answer != QMessageBox.StandardButton.Yes:
            logger.info(
                "Пользователь отложил установку обновления %s", latest_version
            )
            return

        return self.start_update_installation_flow(
            latest_version=latest_version,
            confirm=False,
        )
        if success:
            logger.info(message)
            QMessageBox.information(
                self.main_window,
                "Обновления",
                (
                    "Менеджер обновлений запущен.\n\n"
                    "Перед применением обновления сохраните настройки и завершите активные операции."
                ),
            )
            return

        logger.warning(message)
        QMessageBox.warning(self.main_window, "Обновления", message)

    def _get_update_dialog_parent(self):
        return self.main_window

    def _get_selector_main_window(self):
        try:
            from screen_selector.selector.app import get_main_window_instance

            return get_main_window_instance()
        except Exception as exc:
            logger.debug("Не удалось получить selector main window: %s", exc)
            return None

    def _get_voice_recognition_window(self):
        if not self.tray_app:
            return None
        return getattr(self.tray_app, "voice_recognition_window", None)

    def _list_codegen_instances(self):
        try:
            return list_codegen_instances()
        except Exception as exc:
            logger.warning("Не удалось получить список процессов Codegen: %s", exc)
            return []

    def _wait_for_codegen_shutdown(self, timeout_sec: float) -> bool:
        deadline = time.monotonic() + max(0.1, float(timeout_sec))
        while time.monotonic() < deadline:
            if not self._list_codegen_instances():
                return True
            try:
                self.app.processEvents()
            except Exception as exc:
                logger.warning("Failed to process Qt events while waiting for Codegen shutdown", exc_info=exc)
                self._record_handled_exception(
                    "app.wait_for_codegen_shutdown.process_events",
                    exc,
                )
            time.sleep(0.1)
        return not self._list_codegen_instances()

    def _close_codegen_for_update(self) -> bool:
        codegen_instances = self._list_codegen_instances()
        if not codegen_instances:
            return True

        parent = self._get_update_dialog_parent()

        try:
            request = request_codegen_shutdown(reason="update")
            logger.info(
                "Запрошено завершение Codegen перед обновлением: request_id=%s instances=%s",
                request.request_id,
                len(codegen_instances),
            )
        except Exception as exc:
            logger.error(
                "Не удалось отправить запрос на закрытие Codegen перед обновлением: %s",
                exc,
            )
            QMessageBox.warning(
                parent,
                "Обновление",
                f"Не удалось подготовить закрытие Codegen: {exc}",
            )
            return False

        if self._wait_for_codegen_shutdown(timeout_sec=5.0):
            return True

        remaining_instances = self._list_codegen_instances()
        if not remaining_instances:
            return True

        answer = QMessageBox.question(
            parent,
            "Обновление",
            (
                "Окно Screph Code не закрылось автоматически.\n\n"
                "Принудительно завершить процесс Screph Code? "
                "Несохраненные изменения в нем могут быть потеряны."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            logger.info("Пользователь отменил обновление из-за открытого Codegen")
            return False

        terminated = terminate_codegen_instances(
            [instance.pid for instance in remaining_instances]
        )
        logger.info(
            "Принудительное завершение Codegen перед обновлением: requested=%s terminated=%s",
            len(remaining_instances),
            len(terminated),
        )

        if self._wait_for_codegen_shutdown(timeout_sec=3.0):
            return True

        QMessageBox.warning(
            parent,
            "Обновление",
            (
                "Не удалось завершить окно Screph Code автоматически.\n\n"
                "Закройте Screph Code вручную и повторите обновление."
            ),
        )
        logger.warning("Codegen остался запущенным после принудительного завершения")
        return False

    def _is_selector_recording_active(self, selector_window) -> bool:
        if selector_window is None:
            return False

        capture_widget = getattr(selector_window, "screen_capture_widget", None)
        if capture_widget is None:
            return False

        try:
            is_recording = getattr(capture_widget, "is_recording", None)
            if callable(is_recording) and is_recording():
                return True
        except Exception as exc:
            logger.warning("Failed to query selector recording state", exc_info=exc)
            self._record_handled_exception(
                "app.is_selector_recording_active.is_recording",
                exc,
            )

        try:
            recording_controller = capture_widget.controller.recording_controller
            if bool(getattr(recording_controller, "is_paused", False)):
                return True
        except Exception as exc:
            logger.warning("Failed to inspect selector recording controller state", exc_info=exc)
            self._record_handled_exception(
                "app.is_selector_recording_active.recording_controller",
                exc,
            )

        return False

    def _ensure_selector_project_ready_for_update(self, selector_window) -> bool:
        if selector_window is None or not bool(
            getattr(selector_window, "unsaved_changes", False)
        ):
            return True

        parent = self._get_update_dialog_parent() or selector_window
        reply = QMessageBox.question(
            parent,
            "Обновление",
            (
                "В окне selector есть несохраненные изменения.\n\n"
                "Сохранить проект перед обновлением?"
            ),
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )

        if reply == QMessageBox.StandardButton.Cancel:
            logger.info("Пользователь отменил обновление из-за несохраненного selector проекта")
            return False

        if reply == QMessageBox.StandardButton.Discard:
            logger.info("Обновление продолжено без сохранения selector проекта")
            return True

        try:
            if hasattr(selector_window, "handle_save_project"):
                selector_window.handle_save_project()
            elif hasattr(selector_window, "action_handler") and hasattr(
                selector_window.action_handler, "quick_save"
            ):
                selector_window.action_handler.quick_save()
        except Exception as exc:
            logger.error("Не удалось сохранить selector проект перед обновлением: %s", exc)
            QMessageBox.warning(
                parent,
                "Обновление",
                f"Не удалось сохранить selector проект: {exc}",
            )
            return False

        try:
            self.app.processEvents()
        except Exception as exc:
            logger.warning("Failed to process Qt events after selector save attempt", exc_info=exc)
            self._record_handled_exception(
                "app.ensure_selector_project_ready.process_events",
                exc,
            )

        if bool(getattr(selector_window, "unsaved_changes", False)):
            QMessageBox.warning(
                parent,
                "Обновление",
                (
                    "Selector проект не был сохранен. "
                    "Обновление отменено, чтобы не потерять изменения."
                ),
            )
            logger.warning("Selector проект остался несохраненным после попытки save")
            return False

        return True

    def _stop_selector_recording_for_update(self, selector_window) -> bool:
        if selector_window is None:
            return True

        capture_widget = getattr(selector_window, "screen_capture_widget", None)
        if capture_widget is None or not self._is_selector_recording_active(selector_window):
            return True

        try:
            capture_widget.stop_recording()
            self.app.processEvents()
        except Exception as exc:
            logger.error("Не удалось остановить запись перед обновлением: %s", exc)
            QMessageBox.warning(
                self._get_update_dialog_parent() or selector_window,
                "Обновление",
                f"Не удалось остановить запись перед обновлением: {exc}",
            )
            return False

        if self._is_selector_recording_active(selector_window):
            QMessageBox.warning(
                self._get_update_dialog_parent() or selector_window,
                "Обновление",
                "Запись экрана все еще активна. Сначала остановите ее, затем повторите обновление.",
            )
            logger.warning("Запись экрана осталась активной после stop_recording")
            return False

        return True

    def _save_application_settings_for_update(self) -> bool:
        if self.main_window is not None:
            save_result = self.main_window.save_config()
            if save_result is False:
                QMessageBox.warning(
                    self._get_update_dialog_parent(),
                    "Обновление",
                    "Не удалось сохранить настройки перед обновлением.",
                )
                return False

        try:
            self.settings_manager.flush_pending_save()
        except Exception as exc:
            logger.error("Не удалось завершить pending save перед обновлением: %s", exc)
            QMessageBox.warning(
                self._get_update_dialog_parent(),
                "Обновление",
                f"Не удалось завершить сохранение настроек: {exc}",
            )
            return False

        if self.settings_manager.is_dirty():
            QMessageBox.warning(
                self._get_update_dialog_parent(),
                "Обновление",
                "Настройки остались несохраненными. Обновление отменено.",
            )
            logger.warning("Настройки остались dirty перед запуском обновления")
            return False

        return True

    def _close_windows_for_update(self, selector_window) -> bool:
        voice_window = self._get_voice_recognition_window()
        if voice_window is not None:
            try:
                voice_window.close()
            except Exception as exc:
                logger.debug("Не удалось закрыть voice recognition window: %s", exc)

        if selector_window is None:
            return True

        try:
            selector_window._closing_for_update = True
            if selector_window.isVisible() and not selector_window.close():
                selector_window._closing_for_update = False
                QMessageBox.warning(
                    self._get_update_dialog_parent() or selector_window,
                    "Обновление",
                    "Не удалось закрыть окно selector. Обновление отменено.",
                )
                return False
        except Exception as exc:
            try:
                selector_window._closing_for_update = False
            except Exception:
                pass
            logger.error("Ошибка при закрытии selector окна перед обновлением: %s", exc)
            QMessageBox.warning(
                self._get_update_dialog_parent() or selector_window,
                "Обновление",
                f"Не удалось закрыть окно selector: {exc}",
            )
            return False

        return True

    def _confirm_update_installation(self, latest_version: str = "") -> bool:
        selector_window = self._get_selector_main_window()
        codegen_instances = self._list_codegen_instances()
        summary_lines = [
            "Программа сохранит настройки и завершит работу перед запуском менеджера обновлений.",
        ]

        if latest_version:
            summary_lines.append(f"Доступная версия: {latest_version}.")
        if bool(getattr(selector_window, "unsaved_changes", False)):
            summary_lines.append(
                "У selector есть несохраненные изменения: вы сможете сохранить их перед обновлением."
            )
        if self._is_selector_recording_active(selector_window):
            summary_lines.append("Активная запись экрана будет остановлена.")
        if self._get_voice_recognition_window() is not None:
            summary_lines.append("Окно голосового интерфейса будет закрыто.")

        if codegen_instances:
            summary_lines.append(
                "Открыто окно Screph Code: оно будет закрыто перед обновлением. "
                "Несохраненные изменения в Screph Code могут быть потеряны."
            )

        summary_lines.append("")
        summary_lines.append("Продолжить?")

        answer = QMessageBox.question(
            self._get_update_dialog_parent(),
            "Обновление",
            "\n".join(summary_lines),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        return answer == QMessageBox.StandardButton.Yes

    def start_update_installation_flow(
        self,
        *,
        latest_version: str = "",
        confirm: bool = True,
    ) -> bool:
        if self._update_shutdown_in_progress:
            logger.info("Обновление уже подготавливается к запуску")
            return False

        if confirm and not self._confirm_update_installation(latest_version):
            logger.info("Пользователь отменил controlled shutdown перед обновлением")
            return False

        selector_window = self._get_selector_main_window()
        if not self._ensure_selector_project_ready_for_update(selector_window):
            return False

        if not self._stop_selector_recording_for_update(selector_window):
            return False

        if not self._save_application_settings_for_update():
            return False

        if not self._close_codegen_for_update():
            return False

        if not self._close_windows_for_update(selector_window):
            return False

        success, message = schedule_update_manager_launch(delay_seconds=2)
        if not success:
            logger.warning(message)
            QMessageBox.warning(self._get_update_dialog_parent(), "Обновление", message)
            return False

        logger.info(message)
        self._update_shutdown_in_progress = True

        if self.tray_app and hasattr(self.tray_app, "show_notification"):
            try:
                self.tray_app.show_notification(
                    "Обновление",
                    "Приложение закрывается для запуска менеджера обновлений.",
                    3000,
                )
            except Exception as exc:
                logger.exception("Failed to show update shutdown notification")
                self._record_handled_exception(
                    "app.update_shutdown_notification",
                    exc,
                )

        QTimer.singleShot(
            200,
            self._make_guarded_callback("update_app_quit", self.app.quit),
        )
        return True

    def _setup_dev_server_notification_callback(self):
        """Настраивает callback для уведомлений о запуске dev сервера."""
        from PySide6.QtCore import QMetaObject, Q_ARG

        def server_notification_callback(title: str, message: str):
            """Callback для показа уведомления из другого потока."""
            # Используем invokeMethod для вызова из GUI потока
            if self.tray_app and hasattr(self.tray_app, "show_notification"):
                QMetaObject.invokeMethod(
                    self.tray_app,
                    "show_notification",
                    Qt.ConnectionType.QueuedConnection,
                    Q_ARG(str, title),
                    Q_ARG(str, message),
                    Q_ARG(int, 5000),  # 5 секунд для показа ошибки
                )

        try:
            from main import set_dev_server_result_callback

            set_dev_server_result_callback(server_notification_callback)
        except ImportError:
            logger.warning("Could not import set_dev_server_result_callback from main")

    def run(self):
        """Run the application."""
        try:
            logger.info("Starting Screph main window")
            self.setup_ui()
            result = self.app.exec()
            cleanup_translation_manager()
            logger.info("Screph main window closed")
            return result
        except Exception as e:
            logger.error(f"Error running main GUI: {str(e)}", exc_info=True)
            cleanup_translation_manager()
            return 1

    def _apply_color_scheme(self):
        try:
            theme_apply_global_theme(self.app)
        except Exception as exc:
            logger.exception("Failed to apply application color scheme")
            self._record_handled_exception("app.apply_color_scheme", exc)

    def _apply_dark_palette(self):
        self.app.setStyle("Fusion")
        p = QPalette()
        p.setColor(QPalette.Window, QColor(53, 53, 53))
        p.setColor(QPalette.WindowText, QColor(255, 255, 255))
        p.setColor(QPalette.Base, QColor(35, 35, 35))
        p.setColor(QPalette.AlternateBase, QColor(53, 53, 53))
        p.setColor(QPalette.ToolTipBase, QColor(255, 255, 255))
        p.setColor(QPalette.ToolTipText, QColor(255, 255, 255))
        p.setColor(QPalette.Text, QColor(255, 255, 255))
        p.setColor(QPalette.Button, QColor(53, 53, 53))
        p.setColor(QPalette.ButtonText, QColor(255, 255, 255))
        p.setColor(QPalette.BrightText, QColor(255, 0, 0))
        p.setColor(QPalette.Link, QColor(42, 130, 218))
        p.setColor(QPalette.Highlight, QColor(42, 130, 218))
        p.setColor(QPalette.HighlightedText, QColor(0, 0, 0))
        p.setColor(QPalette.Dark, QColor(35, 35, 35))
        p.setColor(QPalette.Shadow, QColor(20, 20, 20))
        p.setColor(QPalette.Disabled, QPalette.WindowText, QColor(127, 127, 127))
        p.setColor(QPalette.Disabled, QPalette.Text, QColor(127, 127, 127))
        p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(127, 127, 127))
        p.setColor(QPalette.Disabled, QPalette.Highlight, QColor(80, 80, 80))
        p.setColor(QPalette.Disabled, QPalette.HighlightedText, QColor(127, 127, 127))
        self.app.setPalette(p)
        base_rules = (
            "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
            "QComboBox { min-width: 0px; qproperty-sizeAdjustPolicy: AdjustToContents; qproperty-minimumContentsLength: 0; }"
        )
        dark_rules = (
            "QMenuBar { background-color: #353535; color: #ffffff; }\n"
            "QMenuBar::item:selected { background-color: #2a82da; }\n"
            "QMenu { background-color: #353535; color: #ffffff; border: 1px solid #666; }\n"
            "QMenu::item:selected { background-color: #2a82da; }\n"
            "QToolTip { background-color: #2b2b2b; color: #ffffff; border: 1px solid #666666; }\n"
            "QTabWidget::pane { border: 1px solid #666; }\n"
            "QTabBar::tab { background: #3a3a3a; color: #ffffff; border: 1px solid #666; padding: 6px; }\n"
            "QTabBar::tab:selected { background: #2a82da; }\n"
            "QTabBar::tab:hover { background: #4d4d4d; }"
        )
        self.app.setStyleSheet(base_rules + "\n" + dark_rules)

    def _apply_light_palette(self):
        self.app.setStyle("Fusion")
        self.app.setPalette(QPalette())
        base_rules = (
            "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
            "QComboBox { min-width: 0px; qproperty-sizeAdjustPolicy: AdjustToContents; qproperty-minimumContentsLength: 0; }"
        )
        self.app.setStyleSheet(base_rules)

    def _detect_system_dark(self) -> bool:
        try:
            return bool(theme_detect_system_dark())
        except Exception:
            return False

    def _on_color_scheme_changed(self):
        try:
            theme_apply_global_theme(self.app)
        except Exception as exc:
            logger.exception("Failed to update color scheme after system change")
            self._record_handled_exception("app.on_color_scheme_changed", exc)


def apply_global_theme(app: QApplication):
    try:
        theme_apply_global_theme(app)
    except Exception:
        logger.exception("Failed to apply global theme")


def enable_windows_dark_titlebar(widget):
    try:
        import ctypes

        hwnd = int(widget.winId())
        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd,
            DWMWA_USE_IMMERSIVE_DARK_MODE,
            ctypes.byref(value),
            ctypes.sizeof(value),
        )
    except Exception:
        try:
            import ctypes

            hwnd = int(widget.winId())
            DWMWA_USE_IMMERSIVE_DARK_MODE = 19
            value = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd,
                DWMWA_USE_IMMERSIVE_DARK_MODE,
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
        except Exception:
            pass
