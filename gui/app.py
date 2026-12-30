"""Application class for Screph."""

from ui_common import notifications

import sys
import os
import time
import logging
from PySide6.QtWidgets import QApplication, QCheckBox, QMessageBox, QProgressDialog, QWidget
from ui_common.qt_application import create_application
from PySide6.QtCore import (
    QCoreApplication,
    QLocale,
    QUrl,
    QObject,
    Slot,
    Qt,
    QTimer,
    Signal,
    QtMsgType,
    qInstallMessageHandler,
)
from PySide6.QtGui import QGuiApplication
from PySide6.QtGui import QDesktopServices

try:
    from gui.docs.refresh import (
        should_refresh_documentation,
    )

    from gui.docs.service import get_documentation_service

    _DOCS_REFRESH_AVAILABLE = True
except ImportError:
    get_documentation_service = None
    should_refresh_documentation = None
    _DOCS_REFRESH_AVAILABLE = False
from gui.main_window import MainWindow
from gui.main_window_view_model import MainWindowSettingsViewModel
from gui.oauth_callback import (
    OAuthCallbackCoordinator,
    OAuthCallbackResult,
    OAuthCallbackStatus,
)
from gui.update_flow import (
    UpdateDiscoveryError,
    UpdateFlowResult,
    UpdateFlowStatus,
)
from gui.theme import (
    GLOBAL_THEME_RULES,
    attach_theme_settings_manager,
    configure_platform_darkmode,
    apply_global_theme as theme_apply_global_theme,
    apply_titlebar_scheme_from_settings,
    connect_color_scheme_listener,
    install_titlebar_auto_apply,
)
from screen_selector.tray.app import ScreenSelectorTrayApp
from i18n.translation_manager import get_translation_manager, cleanup_translation_manager
from settings_modules.settings_manager import SettingsManager
from settings_modules.settings_fallback_notifier import (
    flush_pending_settings_fallback_notices,
)
from optional_features.codegen import (
    list_codegen_instances,
    request_codegen_shutdown,
    terminate_codegen_instances,
)
from utils.crash_reporting import (
    DETAILED_CHOICE_ASK,
    DETAILED_CHOICE_AUTO_SEND,
    DETAILED_CHOICE_DECLINE,
    STARTUP_CRASH_AUTO_SEND,
    STARTUP_CRASH_NONE,
    STARTUP_CRASH_OFFER_DETAILED,
    build_diagnostics_bundle_for_report,
    get_crash_report_manager,
    get_latest_saved_crash_report,
    remember_detailed_diagnostics_choice,
    remember_prompted_saved_crash_report,
    report_handled_exception,
    startup_crash_report_action,
)
from gui.crash_diagnostics import install_gui_crash_diagnostics, sync_gui_crash_diagnostics
from settings_modules.history_ui_actions import user_settings_action
from utils.update_service import (
    get_startup_update_check_delay_ms,
    mark_startup_update_check_completed,
    remember_prompted_update_version,
    launch_update_manager,
    should_prompt_for_update,
    should_run_startup_update_check,
)
from utils.diagnostics_upload import DiagnosticsUploadResult, known_upload_result, upload_diagnostics_bundle
from utils.installation_telemetry import (
    HEARTBEAT_INTERVAL_MS, client_telemetry_enabled, report_client_event,
)
from runtime.qt_jobs import JobResult, JobStatus, QtJobController
from voice_control.utils.wheel_event_filter import apply_wheel_filter_to_app
from screen_selector.shared.widgets import install_global_spinbox_scrubbing
from voice_control.settings_access import set_voice_settings_backend
from voice_control.screph_integration.session_runtime import (
    ScrephVoiceSessionRuntime,
)
from gui.agent_composition import configure_builtin_agent_ui
from gui.support_request import announce_uploaded_report, install_error_window_actions
from ui_common.literal_text import literal_text
from ui_common.non_blocking_dialogs import (
    show_non_blocking_dialog,
    show_non_blocking_message_box,
)

logger = logging.getLogger(__name__)
_qt_message_handler_installed = False


def _preload_codegen_monaco_qtwebengine() -> None:
    try:
        from ide_interaction.codegen.editor_host.startup import (
            preload_monaco_qtwebengine_if_requested,
        )

        preload_monaco_qtwebengine_if_requested(logger=logger)
    except Exception:
        logger.exception("Failed to preload QtWebEngine for Screph Code Monaco editor")


def _score_cyrillic_text(text: str) -> int:
    score = 0
    for ch in text:
        if "\u0400" <= ch <= "\u04ff":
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


class Application(QObject):
    """Main application class for Screph."""

    # _finalize_shutdown closes the external MCP broker as its last step.
    finalizes_agent_control = True

    dev_server_notice_received = Signal(str, str)

    def __init__(
        self,
        argv,
        *,
        dev_server_supervisor=None,
        selector_learning_workspace_root=None,
        startup_background_services_enabled: bool = True,
        test_dialog_guard_root=None,
        agent_control_dir=None,
    ):
        super().__init__()
        configure_builtin_agent_ui()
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
            # The dark-mode argument names the platform and would override a
            # requested one: test runs ask for offscreen through QT_QPA_PLATFORM.
            requested = os.environ.get("QT_QPA_PLATFORM", "").split(":", 1)[0].strip()
            if os.name == "nt" and requested in {"", "windows"}:
                extra = ["-platform", "windows:darkmode=2"]
        except Exception:
            extra = []
        try:
            args = list(argv) + extra
        except Exception:
            args = argv
        from gui.docs.web_startup import preload_documentation_webengine

        self.documentation_webengine_available = preload_documentation_webengine(logger=logger)
        from voice_control.screph_integration.chatgpt_voice import preload_chatgpt_voice_transport

        if not preload_chatgpt_voice_transport():
            logger.warning("ChatGPT voice is unavailable: QtWebEngine could not be loaded")
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
        self.app = create_application(args)
        self.main_window = None
        self.tray_app = None
        self._agent_control_dir = agent_control_dir
        self.agent_control = None
        from ui_common.agent_dialogs import install_agent_dialogs
        install_agent_dialogs(self.app)
        from ai_agent.external.bootstrap import ApplicationControl
        from ai_agent.external.discovery import create_application_directory
        # The local application endpoint exists before startup dialogs. Tasks
        # still require their own owner admission; no old task lease is reused.
        if agent_control_dir is None:
            from utils.app_paths import get_runtime_file
            agent_control_dir = create_application_directory(get_runtime_file())
        self._agent_control_dir = agent_control_dir
        self.agent_control = ApplicationControl(self, agent_control_dir)
        from runtime.agent_hosts.general_stop import general_stop
        from screph_input.input_devices.emergency import input_safety_coordinator
        input_safety_coordinator().subscribe_stop_keys(lambda _reason: general_stop().stop())
        self.test_dialog_guard = None
        if test_dialog_guard_root is not None:
            from application_test_lab.dialog_guard import LiveDialogGuard
            from pathlib import Path
            self.test_dialog_guard = LiveDialogGuard(Path(test_dialog_guard_root) / "test-dialogs", parent=self)
            self.test_dialog_guard.start()
            self.app.aboutToQuit.connect(self.test_dialog_guard.close)
        self._crash_diagnostics = install_gui_crash_diagnostics(
            self.app, get_crash_report_manager(),
        )
        self.app.setStyleSheet(GLOBAL_THEME_RULES)
        # The shared dispatcher runs newer observers first. Let later widget
        # observers see a press before scrubbing can consume it.
        try:
            self._spinbox_scrub_filter = install_global_spinbox_scrubbing(
                self.app
            )
        except Exception as exc:
            logger.exception("Failed to install spinbox scrub event filter")
            report_handled_exception("app.install_spinbox_scrubbing", exc)
        try:
            self._wheel_filter = apply_wheel_filter_to_app(self.app)
        except Exception as exc:
            logger.exception("Failed to install wheel event filter")
            report_handled_exception("app.apply_wheel_filter", exc)
        self.settings_manager = SettingsManager.instance()
        self.voice_session_runtime = None
        attach_theme_settings_manager(self.app, self.settings_manager)
        self._update_shutdown_in_progress = False
        self._exit_requested = False
        self._shutdown_started = False
        self._installation_telemetry_jobs = QtJobController(self)
        self._installation_telemetry_timer = QTimer(self)
        self._installation_telemetry_timer.setInterval(HEARTBEAT_INTERVAL_MS)
        self._installation_telemetry_timer.timeout.connect(self._send_installation_heartbeat)
        self._update_launch_jobs = QtJobController(self)
        self._update_launch_jobs.finished.connect(self._on_update_manager_launch_finished)
        self._update_launch_selector = None
        self._update_launch_progress = None
        self._documentation_refresh_service = None
        self._diagnostics_context_revision = ""
        self._diagnostics_upload_jobs = QtJobController(
            self,
            current_context_revision=lambda: self._diagnostics_context_revision,
        )
        self._diagnostics_upload_jobs.finished.connect(
            self._on_diagnostics_upload_finished
        )
        self._diagnostics_upload_progress = None
        self._diagnostics_upload_automatic = False
        self.main_window = None
        self.tray_app = None
        self._pending_dev_server_notices: list[tuple[str, str]] = []
        self.dev_server_notice_received.connect(self._show_dev_server_notice)
        self._dev_server_supervisor = dev_server_supervisor
        self._selector_learning_workspace_root = selector_learning_workspace_root
        self._startup_background_services_enabled = bool(
            startup_background_services_enabled
        )
        if dev_server_supervisor is not None:
            subscribe = getattr(dev_server_supervisor, "subscribe", None)
            if not callable(subscribe):
                raise TypeError(
                    "Application dev_server_supervisor must provide subscribe()."
                )
            subscribe(self.dev_server_notice_received.emit)
        setattr(self.app, "_screph_controller", self)

        # Register the custom URI scheme handler (screph)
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

        # Publish voice composition only after every fallible application
        # owner above has completed. Embedded voice UI and selector widgets
        # still receive the backend before setup_ui() can construct them.
        voice_session_runtime = ScrephVoiceSessionRuntime(self.settings_manager)
        try:
            set_voice_settings_backend(
                voice_session_runtime.settings_adapter
            )
            logger.info(
                "Voice settings backend attached through the Screph "
                "transaction adapter"
            )
            self.voice_session_runtime = voice_session_runtime
            self.app.aboutToQuit.connect(
                self._finalize_shutdown
            )
        except Exception:
            self.voice_session_runtime = None
            try:
                voice_session_runtime.close()
            except Exception:
                logger.exception(
                    "Failed to close partially initialized Screph voice runtime"
                )
            raise
        try:
            flush_pending_settings_fallback_notices()
        except Exception as exc:
            logger.exception("Failed to flush settings fallback notices")
            report_handled_exception("app.settings_fallback_notices", exc)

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
        """Handling the custom URI scheme for the OAuth callback"""
        try:
            callback_uri = url.toString()
            logger.info("Custom URI callback received")

            # Pass the callback to the auth manager of the main window
            if self.main_window and hasattr(self.main_window, "auth_manager"):
                success = (
                    self.main_window.auth_manager.handle_secure_oauth_callback_async(
                        callback_uri
                    )
                )
                if success:
                    logger.info("Secure OAuth callback queued for background processing")
                else:
                    logger.error("Error handling the secure OAuth callback")
            else:
                logger.warning(
                    "The main window or auth manager is unavailable to handle the callback"
                )

        except Exception:
            logger.error("Error handling the custom URI callback")

    def handle_oauth_callback(self, callback_uri: str) -> OAuthCallbackResult:
        """Handling an OAuth callback at launch from the command line"""
        try:
            logger.info("Handling an OAuth callback from the command line")

            # If the main window is not created yet, create it
            if not self.main_window:
                self.main_window = MainWindow(
                    active_element_selector_provider=self._get_selector_main_window
                )

            # Pass the callback to the auth manager through account_widget
            if hasattr(self.main_window, "account_widget") and hasattr(
                self.main_window.account_widget, "auth_manager"
            ):
                auth_manager = self.main_window.account_widget.auth_manager
                result = OAuthCallbackCoordinator().run(
                    auth_manager,
                    callback_uri,
                )
                if result.succeeded:
                    logger.info("OAuth callback token exchange completed")
                else:
                    logger.error(
                        "OAuth callback failed: status=%s",
                        result.status.value,
                    )
                stop = getattr(auth_manager, "stop", None)
                if callable(stop):
                    stop()
                return result
            else:
                message = QCoreApplication.translate(
                    "ApplicationMessages",
                    "Auth manager недоступен для обработки callback",
                )
                logger.warning("The authentication manager is unavailable to handle the OAuth callback")
                return OAuthCallbackResult(
                    OAuthCallbackStatus.UNAVAILABLE,
                    message,
                )

        except Exception:
            message = QCoreApplication.translate(
                "ApplicationMessages",
                "Ошибка обработки OAuth callback из командной строки",
            )
            logger.error("Could not process the OAuth callback from the command line")
            return OAuthCallbackResult(OAuthCallbackStatus.FAILED, message)

    def setup_ui(self):
        """Set up the main UI components."""
        self.app.setApplicationName("Screph")
        self.app.setApplicationVersion("1.0")
        self.app.setOrganizationName("Screph Team")
        self.app.setQuitOnLastWindowClosed(False)
        self._apply_color_scheme()

        self.initialize_translations()

        self.tray_app = ScreenSelectorTrayApp(
            self.settings_manager,
            voice_session_runtime=self.voice_session_runtime,
        )
        self.main_window = MainWindow(
            active_element_selector_provider=self._get_selector_main_window,
            voice_session_runtime=self.voice_session_runtime,
        )
        self.external_agent_connection = None
        self._external_agent_connection_dialog = None
        self.main_window.external_agent_connection_requested.connect(self._show_external_agent_connection)
        self.tray_app.exit_requested.connect(self.request_exit)
        self._flush_pending_dev_server_notices()

        trace_startup = not self._startup_background_services_enabled
        if trace_startup:
            logger.info("Controlled startup native phase: initial_titlebar_enter")
        try:
            apply_titlebar_scheme_from_settings()
        except Exception as exc:
            logger.exception("Failed to apply titlebar scheme during setup_ui")
            self._record_handled_exception(
                "app.setup_ui.apply_titlebar_scheme.initial",
                exc,
            )
        if trace_startup:
            logger.info("Controlled startup native phase: initial_titlebar_exit")
            logger.info("Controlled startup native phase: management_window_enter")
        self.tray_app.set_management_window(self.main_window)
        if trace_startup:
            logger.info("Controlled startup native phase: management_window_exit")
        self.main_window.attach_tray_runtime(self.tray_app)
        if trace_startup:
            logger.info("Controlled startup native phase: startup_surface_enter")
        startup_settings = MainWindowSettingsViewModel.load(self.settings_manager)
        self.tray_app.configure_startup(
            startup_settings.startup_surface,
            learning_workspace_root=self._selector_learning_workspace_root,
        )
        if trace_startup:
            logger.info("Controlled startup native phase: startup_surface_exit")
        install_error_window_actions(self.main_window)
        if self._startup_background_services_enabled:
            self._start_installation_telemetry()
            self._schedule_startup_documentation_refresh()
            self._schedule_startup_crash_report_prompt()
            self._schedule_startup_update_check()
            from auth.chat.reply_watch import schedule_reply_check
            schedule_reply_check(self.main_window, self.settings_manager)
            self._schedule_recognition_server_autostart()
            self._refresh_codex_workspace()
            self._schedule_agent_records()
        else:
            logger.info(
                "Startup background services disabled for the controlled "
                "application session"
            )
        if trace_startup:
            logger.info("Controlled startup native phase: final_titlebar_enter")
        try:
            apply_titlebar_scheme_from_settings()
        except Exception as exc:
            logger.exception("Failed to apply titlebar scheme after startup scheduling")
            self._record_handled_exception(
                "app.setup_ui.apply_titlebar_scheme.final",
                exc,
            )
        if trace_startup:
            logger.info("Controlled startup native phase: final_titlebar_exit")

    def _schedule_startup_documentation_refresh(self):
        if not _DOCS_REFRESH_AVAILABLE or should_refresh_documentation is None:
            logger.info(
                "Startup documentation refresh disabled: gui.docs is not available"
            )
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

    def _refresh_codex_workspace(self):
        """The folder which Codex was once connected with follows an update of the program."""
        from ai_agent.external.agent_command import refresh_codex_workspace

        self._codex_workspace_jobs = QtJobController(self)
        self._codex_workspace_jobs.start(
            "refresh_codex_workspace", lambda *_: refresh_codex_workspace(self.settings_manager))

    def _schedule_agent_records(self):
        """Agents of this computer learn where Screph is, when the person agrees."""
        from ai_agent.external.agent_records_dialog import AgentRecordsStartup

        self._agent_records = AgentRecordsStartup(self.main_window, self.settings_manager)
        QTimer.singleShot(2500, self._make_guarded_callback("agent_records", self._agent_records.start))

    def _schedule_recognition_server_autostart(self):
        """The user's recognition server starts with the program (ADR-044)."""
        from screen_selector.cv.methods.text_ocr.settings_access import ocr_server_settings

        if not ocr_server_settings(self.settings_manager).autostart:
            return
        QTimer.singleShot(
            2000,
            self._make_guarded_callback(
                "recognition_server_autostart",
                self._start_recognition_server,
            ),
        )

    def _start_recognition_server(self):
        from gui.recognition_server_process import autostart_recognition_server

        if autostart_recognition_server(self.settings_manager):
            logger.info("Recognition server started by the autostart setting")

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
            self._documentation_refresh_service
            and self._documentation_refresh_service.running
        ):
            logger.info("Startup documentation refresh is already running")
            return

        self._documentation_refresh_service = get_documentation_service()
        self._documentation_refresh_service.start()

    def _schedule_startup_crash_report_prompt(self):
        report = get_latest_saved_crash_report()
        if startup_crash_report_action(self.settings_manager, report) == STARTUP_CRASH_NONE:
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
        action = startup_crash_report_action(self.settings_manager, report)
        if action == STARTUP_CRASH_NONE:
            return
        if report is None or self.main_window is None:
            return

        remember_prompted_saved_crash_report(self.settings_manager, report)
        if action == STARTUP_CRASH_AUTO_SEND:
            logger.info("Sending saved crash report %s automatically", report.session_id)
            self._upload_saved_crash_report(report, automatic=True)
            return None
        if action == STARTUP_CRASH_OFFER_DETAILED:
            return self._offer_detailed_crash_diagnostics(report)

        def handle_button(button: QMessageBox.StandardButton) -> None:
            if button == QMessageBox.StandardButton.Yes:
                self._upload_saved_crash_report(report)
                return
            logger.info(
                "User skipped startup crash-report upload for session %s",
                report.session_id,
            )

        return show_non_blocking_message_box(
            self.main_window,
            icon=QMessageBox.Icon.Warning,
            title=self.tr("Отправка crash-report"),
            text=self._build_startup_crash_report_prompt_text(report),
            buttons=(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            ),
            default_button=QMessageBox.StandardButton.No,
            on_button=handle_button,
        )

    def _build_startup_crash_report_prompt_text(self, report) -> str:
        lines = self._startup_crash_report_summary_lines(report)
        lines.append("")
        lines.append(
            self.tr("Отправить diagnostics bundle этого сбоя на сервер сейчас?")
        )
        return "\n".join(lines)

    def _offer_detailed_crash_diagnostics(self, report):
        """One question after a crash with the detailed level off.

        It replaces the plain send question: the user decides about recording
        detailed diagnostics from now on, about automatic sending, and with the
        check box about sending this report.
        """
        parent = self.main_window if isinstance(self.main_window, QWidget) else None
        dialog = QMessageBox(parent)
        dialog.setObjectName("detailedCrashDiagnosticsOffer")
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle(self.tr("Сбой при прошлом запуске"))
        dialog.setText("\n".join(self._startup_crash_report_summary_lines(report)))
        dialog.setInformativeText(
            self.tr(
                "Подробная диагностика сбоев выключена, поэтому отчёт содержит только основные сведения. "
                "Включить её запись, чтобы следующий отчёт помог разработчику найти причину? "
                "Она немного замедляет отклик интерфейса; выключить её можно в меню «Файл» окна Selector "
                "или в настройках логирования."
            )
        )
        auto_button = dialog.addButton(
            self.tr("Включить и отправлять автоматически"),
            QMessageBox.ButtonRole.AcceptRole,
        )
        auto_button.setObjectName("detailedCrashDiagnosticsAutoSend")
        ask_button = dialog.addButton(
            self.tr("Включить, спрашивать перед отправкой"),
            QMessageBox.ButtonRole.AcceptRole,
        )
        ask_button.setObjectName("detailedCrashDiagnosticsAsk")
        decline_button = dialog.addButton(
            self.tr("Не включать"),
            QMessageBox.ButtonRole.RejectRole,
        )
        decline_button.setObjectName("detailedCrashDiagnosticsDecline")
        dialog.setDefaultButton(ask_button)
        dialog.setEscapeButton(decline_button)
        send_now = QCheckBox(self.tr("Отправить разработчику отчёт об этом сбое"))
        send_now.setObjectName("detailedCrashDiagnosticsSendNow")
        send_now.setToolTip(
            self.tr("«Включить и отправлять автоматически» отправляет и этот отчёт.")
        )
        dialog.setCheckBox(send_now)
        choices = {
            auto_button: DETAILED_CHOICE_AUTO_SEND,
            ask_button: DETAILED_CHOICE_ASK,
            decline_button: DETAILED_CHOICE_DECLINE,
        }

        def finished(_result: int) -> None:
            # Closing the window is the same answer as "Do not enable".
            choice = choices.get(dialog.clickedButton(), DETAILED_CHOICE_DECLINE)
            self._apply_detailed_crash_diagnostics_choice(
                report, choice, send_now=send_now.isChecked()
            )

        return show_non_blocking_dialog(dialog, owner=self.main_window, on_finished=finished)

    def _apply_detailed_crash_diagnostics_choice(
        self, report, choice: str, *, send_now: bool
    ) -> None:
        logger.info(
            "Detailed crash diagnostics offer for session %s: %s, send_now=%s",
            report.session_id, choice, send_now,
        )
        try:
            self._remember_detailed_crash_diagnostics_choice(choice)
            sync_gui_crash_diagnostics()
        except Exception as exc:
            logger.exception("Failed to store the detailed crash diagnostics choice")
            self._record_handled_exception("app.detailed_crash_diagnostics_choice", exc)
        if choice == DETAILED_CHOICE_AUTO_SEND:
            self._upload_saved_crash_report(report, automatic=True)
        elif send_now:
            self._upload_saved_crash_report(report)

    @user_settings_action
    def _remember_detailed_crash_diagnostics_choice(self, choice: str) -> None:
        remember_detailed_diagnostics_choice(self.settings_manager, choice)

    def _startup_crash_report_summary_lines(self, report) -> list[str]:
        lines = [
            self.tr("Во время предыдущего запуска приложение завершилось аварийно.")
        ]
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
            lines.append(self.tr("Ошибка: {}").format(report.exception_message))
        elif getattr(report, "has_faulthandler_log", False):
            lines.append(self.tr("Предыдущий запуск завершился нативным сбоем."))
        else:
            lines.append(self.tr("Предыдущий запуск завершился без clean shutdown."))

        updated_at = str(getattr(report, "updated_at", "") or "").strip()
        if updated_at:
            lines.append(
                self.tr("Время crash-report: {}").format(
                    updated_at.replace("T", " ").replace("Z", " UTC")
                )
            )
        lines.append(self.tr("Найден отчет: {}").format(str(report.report_dir)))
        return lines

    def _focus_main_window_page(self, page_widget):
        if self.main_window is None or page_widget is None:
            return False
        try:
            page_index = self.main_window._page_widgets.index(page_widget)
        except Exception as exc:
            logger.warning(
                "Failed to resolve page index for startup prompt target", exc_info=exc
            )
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

    def _upload_saved_crash_report(self, report, *, automatic: bool = False) -> None:
        """Send one saved report through the diagnostics job controller.

        ``automatic`` is the user's standing choice: no progress window; a
        success is only logged, a failure leaves the report on disk and says
        so in one modeless notice.
        """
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
                self._notify_crash_report_upload_failed(str(exc), automatic=automatic)
                return

        report_dir = str(report.report_dir)
        report_session_id = str(report.session_id)
        self._diagnostics_context_revision = report_session_id
        self._diagnostics_upload_automatic = automatic

        def execute(_request, cancellation_token):
            cancellation_token.checkpoint()
            known = known_upload_result(report_dir)
            if known is not None:
                return known
            bundle_path = build_diagnostics_bundle_for_report(report_dir)
            cancellation_token.checkpoint()
            if bundle_path is None:
                return DiagnosticsUploadResult(
                    ok=False,
                    message="Failed to prepare diagnostics bundle",
                )
            result = upload_diagnostics_bundle(
                token,
                bundle_path=bundle_path,
                report_dir=report_dir,
                source=(
                    "desktop_startup_crash_auto"
                    if automatic
                    else "desktop_startup_crash_prompt"
                ),
                metadata={
                    "startup_prompt": not automatic,
                    "automatic": automatic,
                    "saved_report_session_id": report_session_id,
                },
            )
            cancellation_token.checkpoint()
            return result

        if automatic:
            try:
                self._diagnostics_upload_jobs.start(
                    "startup_crash_report_upload",
                    execute,
                    context_revision=report_session_id,
                    timeout_seconds=150,
                )
            except Exception as exc:
                logger.exception("Failed to start automatic crash-report upload job")
                self._notify_crash_report_upload_failed(str(exc), automatic=True)
            return

        parent = self.main_window if isinstance(self.main_window, QWidget) else None
        progress = QProgressDialog(
            self.tr("Подготовка и отправка crash-report…"),
            self.tr("Отмена"),
            0,
            0,
            parent,
        )
        progress.setWindowTitle(title)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.canceled.connect(
            lambda: self._diagnostics_upload_jobs.cancel(
                "Crash-report upload was cancelled by the user."
            )
        )
        self._diagnostics_upload_progress = progress
        progress.show()
        try:
            self._diagnostics_upload_jobs.start(
                "startup_crash_report_upload",
                execute,
                context_revision=report_session_id,
                timeout_seconds=150,
            )
        except Exception as exc:
            progress.close()
            self._diagnostics_upload_progress = None
            logger.exception("Failed to start crash-report upload job")
            self._notify_crash_report_upload_failed(str(exc), automatic=False)

    def _notify_crash_report_upload_failed(
        self, message: str, *, automatic: bool, status_code: int = 0
    ) -> None:
        title = self.tr("Отправка crash-report")
        if not automatic:
            notifications.warning(
                self.main_window,
                title,
                literal_text(self.tr("Не удалось отправить crash-report: {}").format(message)),
            )
            return
        if status_code in {401, 403}:
            text = self.tr(
                "Отчёт о сбое не отправлен автоматически: сервер требует вход в аккаунт. "
                "Отчёт сохранён; отправить его можно в настройках логирования после входа."
            )
        else:
            text = self.tr(
                "Отчёт о сбое не отправлен автоматически: {}. "
                "Отчёт сохранён; отправить его можно в настройках логирования."
            ).format(message)
        notifications.information(self.main_window, title, literal_text(text))

    @Slot(object)
    def _on_diagnostics_upload_finished(self, job_result: JobResult) -> None:
        progress = self._diagnostics_upload_progress
        self._diagnostics_upload_progress = None
        automatic = bool(getattr(self, "_diagnostics_upload_automatic", False))
        self._diagnostics_upload_automatic = False
        if progress is not None:
            progress.close()
        if job_result.status in {JobStatus.CANCELLED, JobStatus.STALE}:
            logger.info(
                "Crash-report upload result ignored status=%s job_id=%s",
                job_result.status.value,
                job_result.request.job_id,
            )
            return
        title = self.tr("Отправка crash-report")
        if job_result.status != JobStatus.SUCCEEDED:
            message = (
                job_result.error.message
                if job_result.error is not None
                else job_result.status.value
            )
            self._notify_crash_report_upload_failed(message, automatic=automatic)
            return
        result = job_result.value
        if not isinstance(result, DiagnosticsUploadResult):
            logger.error(
                "Crash-report upload job returned invalid result type: %s",
                type(result).__name__,
            )
            self._notify_crash_report_upload_failed(
                self.tr("Некорректный результат фоновой задачи."),
                automatic=automatic,
            )
            return
        if result.ok:
            if result.already_uploaded:
                message = self.tr("Отчёт {} уже отправлен. Ещё одна отправка не нужна.").format(
                    result.uploaded.reference
                )
            elif result.report_id is not None:
                message = self.tr("Crash-report отправлен на сервер: D-{}, {}").format(
                    result.report_id,
                    result.message,
                )
            else:
                message = self.tr("Crash-report отправлен на сервер: {}").format(
                    result.message
                )
            if automatic:
                logger.info("Saved crash report sent automatically: %s", result.report_id)
            else:
                announce_uploaded_report(self.main_window, title, message, result.uploaded)
            try:
                logging_tab = getattr(self.main_window, "logging_settings_tab", None)
                if logging_tab is not None and hasattr(
                    logging_tab, "_refresh_crash_status"
                ):
                    logging_tab._refresh_crash_status()
            except Exception as exc:
                logger.warning(
                    "Failed to refresh logging tab after crash-report upload",
                    exc_info=exc,
                )
                self._record_handled_exception(
                    "app.upload_saved_crash_report.refresh_logging_tab",
                    exc,
                )
            return

        self._notify_crash_report_upload_failed(
            result.message, automatic=automatic, status_code=result.status_code
        )

    def _start_installation_telemetry(self):
        if not client_telemetry_enabled():
            return
        self._dispatch_installation_observation("client_started")
        self._installation_telemetry_timer.start()

    def _send_installation_heartbeat(self):
        self._dispatch_installation_observation("client_heartbeat")

    def _dispatch_installation_observation(self, event):
        jobs = self._installation_telemetry_jobs
        if self._shutdown_started or jobs.is_running:
            return
        try:
            # The worker captures no widget/controller and returns no Qt data.
            jobs.start(
                "installation_observation",
                lambda _request, _token: report_client_event(event),
                timeout_seconds=3.0,
            )
        except Exception:
            pass

    def _schedule_startup_update_check(self):
        try:
            should_run, reason = should_run_startup_update_check(self.settings_manager)
        except Exception as exc:
            logger.error("Error while preparing the automatic update check: %s", exc)
            return

        if not should_run:
            logger.info("Automatic update check skipped: %s", reason)
            return

        delay_ms = get_startup_update_check_delay_ms(self.settings_manager)
        logger.info("Automatic update check scheduled in %s ms", delay_ms)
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
            logger.error("Error before starting the automatic update check: %s", exc)
            return

        if not should_run:
            logger.info("Automatic update check cancelled: %s", reason)
            return

        updates = self.main_window.account_page.updates_controller
        if not getattr(self, "_account_update_check_connected", False):
            updates.automatic_check_finished.connect(self._on_startup_update_check_finished)
            self._account_update_check_connected = True
        updates.check_updates(automatic=True)

    def _on_startup_update_check_finished(self, result):
        mark_startup_update_check_completed(self.settings_manager)

        if result is None:
            logger.warning("The automatic update check finished without a result")
            return

        if not result.checked_successfully:
            logger.warning(
                "Automatic update check failed: %s", result.error_message
            )
            return

        if not result.is_update_available:
            remember_prompted_update_version(self.settings_manager, "")
            logger.info(
                "No updates found. Current version: %s", result.current_version
            )
            return

        prompt_token = result.prompt_token or result.latest_version
        if not should_prompt_for_update(self.settings_manager, prompt_token):
            logger.info(
                "Update %s has already been offered to the user earlier",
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
            title = QCoreApplication.translate(
                "ApplicationMessages",
                "Доступны обновления компонентов",
            )
            tray_message = (
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "Найдены обновления для {count} компонентов Screph. Откройте менеджер "
                    "обновлений, чтобы установить их.",
                ).format(count=len(available_updates))
            )
            dialog_text = (
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "Доступны обновления компонентов Screph.\n\n"
                    "Количество компонентов: {count}\n"
                    "Самое новое обновление: {latest_version}\n\n"
                    "Открыть менеджер обновлений сейчас?",
                ).format(count=len(available_updates), latest_version=latest_version)
            )
        else:
            target_label = package_title or "Screph"
            title = QCoreApplication.translate("ApplicationMessages", "Доступно обновление")
            tray_message = (
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "Найдена версия {latest_version} для {target_label}. Откройте менеджер "
                    "обновлений, чтобы установить ее.",
                ).format(latest_version=latest_version, target_label=target_label)
            )
            dialog_text = (
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "Доступна новая версия Screph.\n\n"
                    "Компонент: {target_label}\n"
                    "Текущая версия: {current_version}\n"
                    "Доступная версия: {latest_version}\n\n"
                    "Открыть менеджер обновлений сейчас?",
                ).format(
                    target_label=target_label,
                    current_version=current_version,
                    latest_version=latest_version,
                )
            )

        if self.tray_app and hasattr(self.tray_app, "show_notification"):
            try:
                self.tray_app.show_notification(
                    title, tray_message, 6000,
                    category="updates", route="quick.components",
                )
            except Exception as exc:
                logger.warning(
                    "Failed to show the tray notification about the update: %s", exc
                )

        if not self.main_window:
            logger.info("The main window is unavailable for the update prompt")
            return

        def handle_button(button: QMessageBox.StandardButton) -> None:
            if button == QMessageBox.StandardButton.Yes:
                self.start_update_installation_flow(
                    latest_version=latest_version,
                    confirm=False,
                )
                return
            logger.info(
                "The user postponed installing update %s",
                latest_version,
            )

        return show_non_blocking_message_box(
            self.main_window,
            icon=QMessageBox.Icon.Information,
            title=title,
            text=dialog_text,
            buttons=(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            ),
            default_button=QMessageBox.StandardButton.Yes,
            on_button=handle_button,
        )

    def _get_update_dialog_parent(self):
        return self.main_window

    def _get_selector_main_window(self):
        try:
            from screen_selector.selector.app import get_main_window_instance

            return get_main_window_instance()
        except Exception as exc:
            logger.exception("Failed to get the selector main window")
            raise UpdateDiscoveryError(
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "Не удалось определить состояние Selector",
                )
            ) from exc

    def _get_voice_recognition_window(self):
        if not self.tray_app:
            return None
        return getattr(self.tray_app, "voice_recognition_window", None)

    def _list_codegen_instances(self):
        try:
            return list_codegen_instances()
        except Exception as exc:
            logger.exception("Failed to get the list of Codegen processes")
            raise UpdateDiscoveryError(
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "Не удалось определить состояние Screph Code",
                )
            ) from exc

    def _begin_codegen_shutdown_for_update(self, on_complete):
        """Start non-blocking Codegen shutdown polling.

        Returns ``None`` when no Codegen process exists, otherwise an immediate
        typed flow result. Completion of a pending request is delivered on the
        UI thread through ``on_complete``.
        """
        codegen_instances = self._list_codegen_instances()
        if not codegen_instances:
            return None

        parent = self._get_update_dialog_parent()

        try:
            request = request_codegen_shutdown(reason="update")
            logger.info(
                "Codegen termination requested before the update: request_id=%s instances=%s",
                request.request_id,
                len(codegen_instances),
            )
        except Exception as exc:
            logger.error(
                "Failed to send the request to close Codegen before the update: %s",
                exc,
            )
            notifications.warning(
                parent,
                QCoreApplication.translate("Application", "Обновление"),
                QCoreApplication.translate(
                    "Application", "Не удалось подготовить закрытие Codegen: {error}"
                ).format(error=exc),
            )
            return UpdateFlowResult(
                UpdateFlowStatus.BLOCKED,
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "Screph Code не принял запрос на безопасное закрытие",
                ),
            )

        deadline_monotonic = time.monotonic() + 5.0
        QTimer.singleShot(
            0,
            self._make_guarded_callback(
                "begin_codegen_shutdown_poll",
                lambda: self._poll_codegen_shutdown_for_update(
                    stage="graceful",
                    deadline_monotonic=deadline_monotonic,
                    on_complete=on_complete,
                ),
            ),
        )
        return UpdateFlowResult(
            UpdateFlowStatus.PREPARING,
            QCoreApplication.translate(
                "ApplicationMessages",
                "Ожидание безопасного завершения Screph Code",
            ),
        )

    def _poll_codegen_shutdown_for_update(
        self,
        *,
        stage: str,
        deadline_monotonic: float,
        on_complete,
    ) -> None:
        try:
            remaining_instances = self._list_codegen_instances()
        except UpdateDiscoveryError as exc:
            logger.error("Codegen shutdown state discovery failed: %s", exc)
            notifications.warning(
                self._get_update_dialog_parent(),
                QCoreApplication.translate("Application", "Обновление"),
                QCoreApplication.translate(
                    "Application",
                    "Не удалось проверить завершение Screph Code: {error}",
                ).format(error=exc),
            )
            on_complete(False)
            return

        if not remaining_instances:
            on_complete(True)
            return

        if time.monotonic() < deadline_monotonic:
            QTimer.singleShot(
                100,
                self._make_guarded_callback(
                    "poll_codegen_shutdown",
                    lambda: self._poll_codegen_shutdown_for_update(
                        stage=stage,
                        deadline_monotonic=deadline_monotonic,
                        on_complete=on_complete,
                    ),
                ),
            )
            return

        parent = self._get_update_dialog_parent()
        if stage == "graceful":
            answer = QMessageBox.question(
                parent,
                QCoreApplication.translate("Application", "Обновление"),
                QCoreApplication.translate(
                    "Application",
                    "Окно Screph Code не закрылось автоматически.\n\n"
                    "Принудительно завершить процесс Screph Code? "
                    "Несохраненные изменения в нем могут быть потеряны.",
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                logger.info("The user cancelled the update because Codegen is open")
                on_complete(False)
                return

            try:
                terminated = terminate_codegen_instances(
                    remaining_instances
                )
            except Exception as exc:
                logger.exception("Failed to terminate Codegen before update")
                notifications.warning(
                    parent,
                    QCoreApplication.translate("Application", "Обновление"),
                    QCoreApplication.translate(
                        "Application",
                        "Не удалось принудительно завершить Screph Code: {error}",
                    ).format(error=exc),
                )
                on_complete(False)
                return
            logger.info(
                "Forced termination of Codegen before the update: requested=%s terminated=%s",
                len(remaining_instances),
                len(terminated),
            )
            if set(terminated) != {instance.pid for instance in remaining_instances}:
                notifications.warning(
                    parent,
                    QCoreApplication.translate("Application", "Обновление"),
                    QCoreApplication.translate(
                        "Application",
                        "Не удалось подтвердить завершение всех процессов Screph Code. "
                        "Закройте оставшиеся окна и повторите обновление.",
                    ),
                )
                on_complete(False)
                return
            self._poll_codegen_shutdown_for_update(
                stage="forced",
                deadline_monotonic=time.monotonic() + 3.0,
                on_complete=on_complete,
            )
            return

        notifications.warning(
            parent,
            QCoreApplication.translate("Application", "Обновление"),
            QCoreApplication.translate(
                "Application",
                "Не удалось завершить окно Screph Code автоматически.\n\n"
                "Закройте Screph Code вручную и повторите обновление.",
            ),
        )
        logger.warning("Codegen is still running after forced termination")
        on_complete(False)

    def _is_selector_recording_active(self, selector_window) -> bool:
        if selector_window is None:
            return False

        try:
            state_reader = getattr(selector_window, "recording_state", None)
            if not callable(state_reader):
                raise RuntimeError("selector_recording_control_missing")
            state = state_reader()
            state_value = str(getattr(state, "value", state) or "").strip()
            if state_value not in {"idle", "recording", "paused", "unavailable"}:
                raise RuntimeError(f"selector_recording_state_invalid:{state_value!r}")
            if state_value == "unavailable":
                raise RuntimeError("selector_recording_state_unavailable")
            return state_value in {"recording", "paused"}
        except Exception as exc:
            logger.exception("Failed to discover selector recording state")
            self._record_handled_exception(
                "app.is_selector_recording_active.discovery",
                exc,
            )
            raise UpdateDiscoveryError(
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "Не удалось определить, активна ли запись экрана",
                )
            ) from exc

    def _ensure_selector_project_ready_for_update(self, selector_window) -> bool:
        if selector_window is None:
            return True
        has_unsaved_changes = getattr(
            selector_window,
            "has_unsaved_project_changes",
            None,
        )
        if not callable(has_unsaved_changes):
            logger.error("Selector window has no shutdown participant contract")
            return False
        if not has_unsaved_changes():
            return True

        parent = self._get_update_dialog_parent() or selector_window
        reply = QMessageBox.question(
            parent,
            QCoreApplication.translate("Application", "Обновление"),
            QCoreApplication.translate(
                "Application",
                "В окне selector есть несохраненные изменения.\n\n"
                "Сохранить проект перед обновлением?",
            ),
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )

        if reply == QMessageBox.StandardButton.Cancel:
            logger.info(
                "The user cancelled the update because of an unsaved selector project"
            )
            return False

        if reply == QMessageBox.StandardButton.Discard:
            logger.info("Update continued without saving the selector project")
            return True

        try:
            save_project = getattr(selector_window, "save_project_for_update", None)
            if not callable(save_project):
                raise RuntimeError("selector_shutdown_participant_missing")
            saved = bool(save_project())
        except Exception as exc:
            logger.error(
                "Failed to save the selector project before the update: %s", exc
            )
            notifications.warning(
                parent,
                QCoreApplication.translate("Application", "Обновление"),
                QCoreApplication.translate(
                    "Application", "Не удалось сохранить selector проект: {error}"
                ).format(error=exc),
            )
            return False

        try:
            self.app.processEvents()
        except Exception as exc:
            logger.warning(
                "Failed to process Qt events after selector save attempt", exc_info=exc
            )
            self._record_handled_exception(
                "app.ensure_selector_project_ready.process_events",
                exc,
            )

        if not saved or has_unsaved_changes():
            notifications.warning(
                parent,
                QCoreApplication.translate("Application", "Обновление"),
                QCoreApplication.translate(
                    "Application",
                    "Selector проект не был сохранен. "
                    "Обновление отменено, чтобы не потерять изменения.",
                ),
            )
            logger.warning("The selector project remained unsaved after the save attempt")
            return False

        return True

    def _stop_selector_recording_for_update(self, selector_window) -> bool:
        if selector_window is None:
            return True

        if not self._is_selector_recording_active(selector_window):
            return True

        try:
            stop_recording = getattr(selector_window, "stop_capture_recording", None)
            if not callable(stop_recording):
                raise RuntimeError("selector_recording_control_missing")
            result = stop_recording()
            if not bool(getattr(result, "ok", False)):
                raise RuntimeError(
                    str(getattr(result, "error", "selector_recording_stop_failed"))
                )
            self.app.processEvents()
        except Exception as exc:
            logger.error("Failed to stop recording before the update: %s", exc)
            notifications.warning(
                self._get_update_dialog_parent() or selector_window,
                QCoreApplication.translate("Application", "Обновление"),
                QCoreApplication.translate(
                    "Application", "Не удалось остановить запись перед обновлением: {error}"
                ).format(error=exc),
            )
            return False

        if self._is_selector_recording_active(selector_window):
            notifications.warning(
                self._get_update_dialog_parent() or selector_window,
                QCoreApplication.translate("Application", "Обновление"),
                QCoreApplication.translate(
                    "Application",
                    "Запись экрана все еще активна. Сначала остановите ее, затем повторите обновление.",
                ),
            )
            logger.warning("Screen recording remained active after stop_recording")
            return False

        return True

    def _save_application_settings_for_update(self) -> bool:
        if self.main_window is not None:
            save_result = self.main_window.save_config()
            if save_result is not True:
                notifications.warning(
                    self._get_update_dialog_parent(),
                    QCoreApplication.translate("Application", "Обновление"),
                    QCoreApplication.translate(
                        "Application", "Не удалось сохранить настройки перед обновлением."
                    ),
                )
                return False

        try:
            flushed = self.settings_manager.flush_pending_save()
        except Exception as exc:
            logger.error("Failed to complete the pending save before the update: %s", exc)
            notifications.warning(
                self._get_update_dialog_parent(),
                QCoreApplication.translate("Application", "Обновление"),
                QCoreApplication.translate(
                    "Application", "Не удалось завершить сохранение настроек: {error}"
                ).format(error=exc),
            )
            return False

        if not flushed or self.settings_manager.is_dirty():
            notifications.warning(
                self._get_update_dialog_parent(),
                QCoreApplication.translate("Application", "Обновление"),
                QCoreApplication.translate(
                    "Application", "Настройки остались несохраненными. Обновление отменено."
                ),
            )
            logger.warning("Settings remained dirty before starting the update")
            return False

        return True

    def _close_windows_for_update(self, selector_window) -> bool:
        voice_window = self._get_voice_recognition_window()
        if voice_window is not None:
            try:
                voice_window.close()
            except Exception as exc:
                logger.debug("Failed to close the voice recognition window: %s", exc)

        if selector_window is None:
            return True

        try:
            close_for_update = getattr(selector_window, "close_for_update", None)
            if not callable(close_for_update):
                raise RuntimeError("selector_shutdown_participant_missing")
            if not close_for_update():
                notifications.warning(
                    self._get_update_dialog_parent() or selector_window,
                    QCoreApplication.translate("Application", "Обновление"),
                    QCoreApplication.translate(
                        "Application", "Не удалось закрыть окно selector. Обновление отменено."
                    ),
                )
                return False
        except Exception as exc:
            logger.error("Error closing the selector window before the update: %s", exc)
            notifications.warning(
                self._get_update_dialog_parent() or selector_window,
                QCoreApplication.translate("Application", "Обновление"),
                QCoreApplication.translate(
                    "Application", "Не удалось закрыть окно selector: {error}"
                ).format(error=exc),
            )
            return False

        return True

    def _confirm_update_installation(self, latest_version: str = "") -> bool:
        selector_window = self._get_selector_main_window()
        codegen_instances = self._list_codegen_instances()
        summary_lines = [
            QCoreApplication.translate(
                "Application",
                "Программа сохранит настройки, проверит запуск менеджера обновлений и затем завершит работу.",
            ),
        ]

        if latest_version:
            summary_lines.append(
                QCoreApplication.translate(
                    "Application", "Доступная версия: {version}."
                ).format(version=latest_version)
            )
        has_unsaved_changes = getattr(
            selector_window,
            "has_unsaved_project_changes",
            None,
        )
        if callable(has_unsaved_changes) and has_unsaved_changes():
            summary_lines.append(
                QCoreApplication.translate(
                    "Application",
                    "У selector есть несохраненные изменения: вы сможете сохранить их перед обновлением.",
                )
            )
        if self._is_selector_recording_active(selector_window):
            summary_lines.append(
                QCoreApplication.translate(
                    "Application", "Активная запись экрана будет остановлена."
                )
            )
        if self._get_voice_recognition_window() is not None:
            summary_lines.append(
                QCoreApplication.translate(
                    "Application", "Окно голосового интерфейса будет закрыто."
                )
            )

        if codegen_instances:
            summary_lines.append(
                QCoreApplication.translate(
                    "Application",
                    "Открыто окно Screph Code: оно будет закрыто перед обновлением. "
                    "Несохраненные изменения в Screph Code могут быть потеряны.",
                )
            )

        summary_lines.append("")
        summary_lines.append(QCoreApplication.translate("Application", "Продолжить?"))

        answer = QMessageBox.question(
            self._get_update_dialog_parent(),
            QCoreApplication.translate("Application", "Обновление"),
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
    ) -> UpdateFlowResult:
        if self._update_shutdown_in_progress:
            message = QCoreApplication.translate(
                "ApplicationMessages",
                "Обновление уже подготавливается к запуску",
            )
            logger.info("Update preparation is already in progress")
            return UpdateFlowResult(UpdateFlowStatus.BLOCKED, message)

        try:
            if confirm and not self._confirm_update_installation(latest_version):
                message = QCoreApplication.translate(
                    "ApplicationMessages",
                    "Пользователь отменил подготовку к обновлению",
                )
                logger.info("The user cancelled update preparation")
                return UpdateFlowResult(UpdateFlowStatus.CANCELLED, message)

            selector_window = self._get_selector_main_window()
            if not self._ensure_selector_project_ready_for_update(selector_window):
                return UpdateFlowResult(
                    UpdateFlowStatus.BLOCKED,
                    QCoreApplication.translate(
                        "ApplicationMessages",
                        "Selector не готов к безопасному обновлению",
                    ),
                )

            if not self._stop_selector_recording_for_update(selector_window):
                return UpdateFlowResult(
                    UpdateFlowStatus.BLOCKED,
                    QCoreApplication.translate(
                        "ApplicationMessages",
                        "Активную запись не удалось безопасно остановить",
                    ),
                )

            if not self._save_application_settings_for_update():
                return UpdateFlowResult(
                    UpdateFlowStatus.BLOCKED,
                    QCoreApplication.translate(
                        "ApplicationMessages",
                        "Настройки не были надёжно сохранены",
                    ),
                )

            self._update_shutdown_in_progress = True
            codegen_result = self._begin_codegen_shutdown_for_update(
                lambda succeeded: self._continue_update_after_codegen(
                    selector_window,
                    succeeded,
                )
            )
            if codegen_result is not None:
                if codegen_result.status is not UpdateFlowStatus.PREPARING:
                    self._update_shutdown_in_progress = False
                return codegen_result
        except UpdateDiscoveryError as exc:
            self._update_shutdown_in_progress = False
            message = QCoreApplication.translate(
                "Application",
                "Обновление заблокировано: {reason}",
            ).format(reason=str(exc))
            logger.error("Update blocked: %s", exc)
            notifications.warning(
                self._get_update_dialog_parent(),
                QCoreApplication.translate("Application", "Обновление"),
                message,
            )
            return UpdateFlowResult(UpdateFlowStatus.DISCOVERY_FAILED, message)

        result = self._finish_update_installation_flow(selector_window)
        if result.status not in {UpdateFlowStatus.STARTED, UpdateFlowStatus.PREPARING}:
            self._update_shutdown_in_progress = False
        return result

    def _continue_update_after_codegen(self, selector_window, succeeded: bool) -> None:
        if not succeeded:
            self._update_shutdown_in_progress = False
            logger.warning("Update preparation stopped because Codegen stayed open")
            return

        try:
            result = self._finish_update_installation_flow(selector_window)
        except Exception as exc:
            self._update_shutdown_in_progress = False
            logger.exception("Failed to continue update after Codegen shutdown")
            self._record_handled_exception(
                "app.continue_update_after_codegen",
                exc,
            )
            notifications.warning(
                self._get_update_dialog_parent(),
                QCoreApplication.translate("Application", "Обновление"),
                QCoreApplication.translate(
                    "Application",
                    "Не удалось продолжить подготовку обновления: {error}",
                ).format(error=exc),
            )
            return
        if result.status not in {UpdateFlowStatus.STARTED, UpdateFlowStatus.PREPARING}:
            self._update_shutdown_in_progress = False

    def _show_update_launch_progress(self) -> None:
        progress = QProgressDialog(
            self.tr("Проверяется запуск менеджера обновлений…"), self.tr("Отмена"), 0, 0,
            self._get_update_dialog_parent(),
        )
        progress.setWindowTitle(self.tr("Обновление"))
        progress.canceled.connect(
            lambda: self._update_launch_jobs.cancel(QCoreApplication.translate(
                "ApplicationMessages",
                "Запуск обновления отменён пользователем",
            ))
        )
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setMinimumDuration(0)
        self._update_launch_progress = progress
        progress.show()

    def _close_update_launch_progress(self) -> None:
        progress = self._update_launch_progress
        self._update_launch_progress = None
        if progress is not None:
            progress.close()
            progress.deleteLater()

    def _finish_update_installation_flow(self, selector_window) -> UpdateFlowResult:
        self._update_launch_selector = selector_window
        self._show_update_launch_progress()
        try:
            self._update_launch_jobs.start(
                "launch_update_manager",
                lambda _request, token: launch_update_manager(
                    checkpoint=token.checkpoint
                ),
                timeout_seconds=65,
            )
        except Exception as exc:
            self._update_launch_selector = None
            self._close_update_launch_progress()
            return self._complete_update_manager_launch(False, str(exc), selector_window)
        return UpdateFlowResult(
            UpdateFlowStatus.PREPARING,
            QCoreApplication.translate(
                "ApplicationMessages",
                "Проверяется запуск менеджера обновлений",
            ),
        )

    @Slot(object)
    def _on_update_manager_launch_finished(self, result: JobResult) -> None:
        self._close_update_launch_progress()
        selector_window = self._update_launch_selector
        self._update_launch_selector = None
        if getattr(self, "_shutdown_started", False):
            return
        if result.status in {JobStatus.CANCELLED, JobStatus.STALE}:
            self._update_shutdown_in_progress = False
            return
        if result.status is JobStatus.SUCCEEDED:
            success, message = result.value
        else:
            success = False
            message = result.error.message if result.error is not None else result.status.value
        flow_result = self._complete_update_manager_launch(success, message, selector_window)
        if not flow_result.started:
            self._update_shutdown_in_progress = False

    def _complete_update_manager_launch(self, success, message, selector_window) -> UpdateFlowResult:
        if not success:
            logger.warning(message)
            notifications.warning(
                self._get_update_dialog_parent(),
                QCoreApplication.translate("Application", "Обновление"),
                message,
            )
            status = (
                UpdateFlowStatus.UNAVAILABLE
                if "не найден" in message.lower()
                else UpdateFlowStatus.FAILED
            )
            return UpdateFlowResult(status, message)

        if not self._close_windows_for_update(selector_window):
            return UpdateFlowResult(
                UpdateFlowStatus.BLOCKED,
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "Окна приложения не были безопасно закрыты",
                ),
            )

        logger.info(message)

        if self.tray_app and hasattr(self.tray_app, "show_notification"):
            try:
                self.tray_app.show_notification(
                    QCoreApplication.translate("Application", "Обновление"),
                    QCoreApplication.translate(
                        "Application",
                        "Приложение закрывается для запуска менеджера обновлений.",
                    ),
                    3000,
                    category="updates", route="quick.components",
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
        return UpdateFlowResult(UpdateFlowStatus.STARTED, message)

    @Slot(str, str)
    def _show_dev_server_notice(self, title: str, message: str) -> None:
        if self.tray_app is None:
            self._pending_dev_server_notices.append((title, message))
            return
        show_notification = getattr(self.tray_app, "show_notification", None)
        if not callable(show_notification):
            logger.error("Tray application cannot show dev-server failure notice")
            return
        show_notification(title, message, 5000, severity="error")

    def _flush_pending_dev_server_notices(self) -> None:
        notices = tuple(self._pending_dev_server_notices)
        self._pending_dev_server_notices.clear()
        for title, message in notices:
            self._show_dev_server_notice(title, message)

    def _show_external_agent_connection(self):
        from ai_agent.external.application_connection import ApplicationConnection
        from ai_agent.external.connection_dialog import ApplicationConnectionDialog
        if self.external_agent_connection is None:
            self.external_agent_connection = ApplicationConnection(self)
        if self._external_agent_connection_dialog is None:
            self._external_agent_connection_dialog = ApplicationConnectionDialog(
                self.external_agent_connection, self.main_window,
                settings_manager=self.settings_manager)
        self._external_agent_connection_dialog.present()

    def run(self):
        """Run the application."""
        try:
            logger.info("Starting Screph main window")
            self.setup_ui()
            if self.agent_control is not None:
                self.agent_control.mark_ready()
            result = self.app.exec()
            logger.info("Screph main window closed")
            return result
        except Exception as e:
            logger.error(f"Error running main GUI: {str(e)}", exc_info=True)
            return 1
        finally:
            # Fallback for a setup_ui error/exec exit without aboutToQuit.
            self._finalize_shutdown()

    @property
    def exit_pending(self) -> bool:
        """A requested exit is still in progress (windows may be asking questions)."""
        return bool(self._exit_requested or self._shutdown_started)

    @Slot()
    def request_exit(self) -> None:
        """One exit request from MainWindow or tray, without early cleanup."""
        if self._exit_requested or self._shutdown_started:
            return
        self._exit_requested = True
        QTimer.singleShot(100, self._execute_exit_request)

    @Slot()
    def _execute_exit_request(self) -> None:
        """Do not leave the request blocked if another window cancelled Quit."""
        try:
            if not self._shutdown_started:
                self.app.quit()
        finally:
            self._exit_requested = False

    @Slot()
    def _finalize_shutdown(self) -> None:
        """Single owner of finalization: aboutToQuit and the fallback in run()."""
        if self._shutdown_started:
            return
        self._shutdown_started = True
        # No final network request: the observed duration can omit the last
        # heartbeat interval. QtJobController retains/cancels an in-flight job
        # through the existing application shutdown barrier.
        timer = getattr(self, "_installation_telemetry_timer", None)
        if timer is not None:
            timer.stop()
        jobs = getattr(self, "_installation_telemetry_jobs", None)
        if jobs is not None:
            jobs.shutdown()
        for resource, method in (
            (self.main_window, "cleanup"),
            (self.tray_app, "cleanup"),
            (self._documentation_refresh_service, "shutdown"),
        ):
            if resource is not None:
                try:
                    getattr(resource, method)()
                except Exception:
                    logger.exception("Application shutdown failed: %s.%s",
                                     type(resource).__name__, method)
        self._shutdown_voice_session_runtime()
        cleanup_translation_manager()
        # The external MCP broker closes last: the shutdown barrier does not
        # stop it, so window/tray cleanup above may still ask questions that
        # an agent reads and answers through MCP (modal dialogs run a nested
        # event loop which dispatches broker calls).
        if self.agent_control is not None:
            from ai_agent.conversations.service import conversation_service

            self.agent_control.close()
            conversation_service().close()  # The calls which wait for a message return at once.

    def _shutdown_voice_session_runtime(self) -> None:
        runtime = getattr(self, "voice_session_runtime", None)
        if runtime is None:
            return
        try:
            runtime.close()
        except Exception:
            logger.exception("Failed to close voice session runtime")

    def _apply_color_scheme(self):
        try:
            theme_apply_global_theme(self.app)
        except Exception as exc:
            logger.exception("Failed to apply application color scheme")
            self._record_handled_exception("app.apply_color_scheme", exc)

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
