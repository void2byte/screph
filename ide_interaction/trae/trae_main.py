"""
Main module for launching the Trae application.
Combines the functionality of window selection and interaction with it.
"""

if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    from runtime.program_changes.startup import activate_worker

    activate_worker()

import os
import sys
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox

import subprocess
import json
import time
import logging
import datetime
from typing import Any, Iterable, Optional
from ide_interaction.runtime_paths import get_trae_config_file, get_trae_log_dir
from screph_process.messages import translate

try:
    import pyperclip
except Exception:
    pyperclip = None

_RUN_AS_SCRIPT = __package__ in (None, "")
if _RUN_AS_SCRIPT:
    project_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(project_root))
    from ide_interaction.code_interaction import CodeInteractionBase
    try:
        from ide_interaction.trae.window_selector import WindowSelector
    except Exception:
        WindowSelector = None
    try:
        from ide_interaction.trae.window_interaction_autoit import WindowInteraction
    except Exception:
        WindowInteraction = None
else:
    from ..code_interaction import CodeInteractionBase
    try:
        from .window_selector import WindowSelector
    except Exception:
        WindowSelector = None
    try:
        from .window_interaction_autoit import WindowInteraction
    except Exception:
        WindowInteraction = None

# Logging setup
# Create the logs folder if it does not exist
logs_dir = get_trae_log_dir()
logs_dir.mkdir(parents=True, exist_ok=True)

# Build the log file name with the current date
log_filename = os.path.join(
    str(logs_dir), f"trae_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
)

# Configure the logger
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler(log_filename, encoding="utf-8"),
        logging.StreamHandler(),
    ],
)

# Create a logger for the module
logger = logging.getLogger("trae")
logger.info(f"Launching the Trae application. The log will be saved to {log_filename}")

# Path to the configuration file
CONFIG_FILE = str(get_trae_config_file())


class TraeApp:
    """
    Main Trae application for selecting a window and interacting with it
    """

    def __init__(self):
        """Application initialization"""
        logger.info("Initializing the TraeApp class")

        try:
            self.root = tk.Tk()
            self.root.title(translate("CodeIntegrationMessages", "Взаимодействие с окнами"))
            self.root.geometry("650x500")
            logger.debug("Tkinter main window created")

            # Create the objects for working with windows
            self.interaction = None
            self.selected_hwnd = None
            self.window_info = {}

            # Set up the interface
            logger.info("Starting the interface setup")
            self.setup_ui()
            logger.info("Interface set up successfully")

            # Load the saved configuration
            logger.info("Attempting to load the configuration")
            self.load_config()
        except Exception as e:
            logger.error(f"Error while initializing the application: {str(e)}")


class TraeInteraction(CodeInteractionBase):
    mode = "trae"
    display_name = "Trae"

    def open(self, workspace: Path | None = None) -> bool:
        try:
            if workspace is not None:
                logger.info(
                    "Opening Trae: workspace=%s will be passed in the prompt/context; "
                    "the Trae window itself is chosen through the window setting.",
                    workspace,
                )
            subprocess.Popen([sys.executable, "-m", "ide_interaction.trae.trae_main"])
            return True
        except Exception:
            logger.exception("Failed to open Trae")
            return False

    def _create_window_interaction(self):
        if WindowInteraction is None:
            return None
        interaction = WindowInteraction()
        if getattr(interaction, "window_info", None):
            return interaction
        if interaction.load_config():
            return interaction
        return None

    def _read_truncated_text(self, path: Path | None, max_chars: int) -> str:
        if path is None:
            return ""
        try:
            text = Path(path).read_text(encoding="utf-8")
        except Exception:
            return ""
        if max_chars > 0 and len(text) > max_chars:
            return text[:max_chars] + "\n..."
        return text

    def _build_context_message(
        self,
        *,
        workspace: Path | None,
        project_json_path: Path | None,
        guide_path: Path | None,
    ) -> str:
        parts: list[str] = []
        if workspace is not None:
            parts.append(f"workspace: {workspace}")
        if guide_path is not None:
            parts.append(f"guide_path: {guide_path}")
            guide_text = self._read_truncated_text(guide_path, 12_000)
            if guide_text.strip():
                parts.append("guide:\n" + guide_text)
        if project_json_path is not None:
            parts.append(f"project_json: {project_json_path}")
            project_text = self._read_truncated_text(project_json_path, 30_000)
            if project_text.strip():
                parts.append("project_json_content:\n" + project_text)
        return "\n\n".join(parts).strip()

    def _write_request_artifact(
        self,
        *,
        message: str,
        kind: str,
        workspace: Path | None,
    ) -> Path | None:
        try:
            requests_dir = get_trae_log_dir().parent / "requests"
            requests_dir.mkdir(parents=True, exist_ok=True)
            request_id = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            request_path = requests_dir / f"{request_id}_{kind}.txt"
            payload = {
                "id": request_id,
                "kind": kind,
                "workspace": str(workspace) if workspace is not None else "",
                "message": message,
            }
            request_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            return request_path
        except Exception:
            logger.exception("Failed to write the Trae request artifact")
            return None

    def send_prompt_message(
        self,
        message: str,
        *,
        kind: str = "prompt",
        workspace: Path | None = None,
    ) -> Optional[Path]:
        normalized_message = str(message or "").strip()
        if not normalized_message:
            return None
        interaction = self._create_window_interaction()
        if interaction is None:
            logger.warning("Trae window is not configured")
            return None
        artifact_path = self._write_request_artifact(
            message=normalized_message,
            kind=kind,
            workspace=workspace,
        )
        if not interaction.send_text(normalized_message, with_focus=True):
            logger.warning("Failed to send the message to Trae")
            return None
        return artifact_path

    def send_context(
        self,
        workspace: Path | None,
        project_json_path: Path | None,
        guide_path: Path | None,
        *, project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
        from ide_interaction.agent_handoff_v2.receipts import (
            export_delivery_receipt,
        )

        if project_json_path is None:
            logger.error("Trae context requires a canonical project JSON")
            return None
        effective_workspace = workspace or (
            project_json_path.parent if project_json_path else Path.cwd()
        )
        preparation = prepare_agent_handoff(
            project_file_policy=project_file_policy,
            workspace=effective_workspace,
            canonical_project_path=project_json_path,
            guide_paths=(() if guide_path is None else (guide_path,)),
            adapter_profile_id="trae_window_manual",
            objective=(
                "Изучи переданные файлы проекта и используй его "
                "в следующей задаче."
            ),
            settings_manager=getattr(self, "settings_manager", None),
            required_to_prepare=(),
        )
        projection_paths = preparation.bundle.resource_paths(
            "agent_document_projection"
        )
        context_message = self._build_context_message(
            workspace=effective_workspace,
            project_json_path=(
                projection_paths[0]
                if preparation.projection_strategy_id == "simplified_documents"
                and projection_paths
                else preparation.bundle.canonical_path
            ),
            guide_path=(
                preparation.bundle.authoring_guide_paths[0]
                if preparation.bundle.authoring_guide_paths
                else None
            ),
        )
        if not context_message:
            return None
        message = preparation.composer_message
        message += (
            "\n\nTransport document: "
            + str(preparation.bundle.transport_path)
        )
        if context_message:
            message += "\n\nAttached content preview:\n" + context_message
        store = preparation.control_store
        claimed = store.claim_delivery(
            preparation.intent.delivery.delivery_id,
            lease_owner="trae_window_manual",
        )
        request_path = self.send_prompt_message(
            message,
            kind="project_context",
            workspace=effective_workspace,
        )
        if request_path is None:
            store.fail_attempt(
                claimed,
                error_code="adapter_unavailable",
                error_message="Trae transport request was not accepted",
                retryable=False,
            )
            return None
        store.add_evidence(
            claimed=claimed,
            kind="transport_accepted",
            producer="trae_window_manual",
            strength="transport",
            summary={"request_path": str(request_path)},
        )
        store.complete_attempt(claimed, delivery_state="adapter_accepted")
        export_delivery_receipt(
            store,
            preparation.intent.delivery.delivery_id,
        )
        return request_path

    def send_generation_request(
        self,
        workspace: Path | None,
        project_json_path: Path | None,
        guide_path: Path | None,
        *,
        delivery_resources: Iterable[Any] = (),
        objective: str | None = None,
        auto_generate: bool = True,
        project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
        from ide_interaction.agent_handoff_v2.receipts import (
            export_delivery_receipt,
        )

        if project_json_path is None:
            logger.error("Trae generation requires a canonical project JSON")
            return None
        effective_workspace = workspace or (
            project_json_path.parent if project_json_path else Path.cwd()
        )
        preparation = prepare_agent_handoff(
            workspace=effective_workspace,
            canonical_project_path=project_json_path,
            guide_paths=(() if guide_path is None else (guide_path,)),
            adapter_profile_id="trae_window_manual",
            objective=(str(objective or "").strip() or (
                "Сгенерируй или обнови рабочий код автоматизации, внеси "
                "изменения и кратко сообщи об изменённых файлах и проверке."
            )),
            settings_manager=getattr(self, "settings_manager", None),
            required_to_prepare=(),
            delivery_resources=tuple(delivery_resources),
            project_file_policy=project_file_policy,
        )
        projection_paths = preparation.bundle.resource_paths(
            "agent_document_projection"
        )
        context_message = self._build_context_message(
            workspace=effective_workspace,
            project_json_path=(
                projection_paths[0]
                if preparation.projection_strategy_id == "simplified_documents"
                and projection_paths
                else preparation.bundle.canonical_path
            ),
            guide_path=(
                preparation.bundle.authoring_guide_paths[0]
                if preparation.bundle.authoring_guide_paths
                else None
            ),
        )
        base_message = (
            preparation.composer_message
            + "\n\nTransport document: "
            + str(preparation.bundle.transport_path)
        )
        message = (
            base_message
            if not context_message
            else base_message + "\n\n" + context_message
        )
        store = preparation.control_store
        claimed = store.claim_delivery(
            preparation.intent.delivery.delivery_id,
            lease_owner="trae_window_manual",
        )
        request_path = self.send_prompt_message(
            message,
            kind="generate_code",
            workspace=effective_workspace,
        )
        if request_path is None:
            store.fail_attempt(
                claimed,
                error_code="adapter_unavailable",
                error_message="Trae transport request was not accepted",
                retryable=False,
            )
            return None
        store.add_evidence(
            claimed=claimed,
            kind="transport_accepted",
            producer="trae_window_manual",
            strength="transport",
            summary={"request_path": str(request_path)},
        )
        store.complete_attempt(claimed, delivery_state="adapter_accepted")
        export_delivery_receipt(
            store,
            preparation.intent.delivery.delivery_id,
        )
        return request_path

    def send_selection_request_v2(
        self,
        *,
        workspace: Path,
        project_json_path: Path,
        task_context: dict[str, Any],
        delivery_resources=(),
        project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
        from ide_interaction.agent_handoff_v2.receipts import (
            export_delivery_receipt,
        )

        effective_workspace = Path(workspace).resolve()
        preparation = prepare_agent_handoff(
            workspace=effective_workspace,
            canonical_project_path=Path(project_json_path),
            adapter_profile_id="trae_window_manual",
            objective=(
                "Используй typed selection context как staged-контекст "
                "новой области; immutable base generation остаётся canonical."
            ),
            settings_manager=getattr(self, "settings_manager", None),
            required_to_prepare=(),
            task_context=task_context,
            delivery_resources=tuple(delivery_resources),
            project_file_policy=project_file_policy,
        )
        store = preparation.control_store
        claimed = store.claim_delivery(
            preparation.intent.delivery.delivery_id,
            lease_owner="trae_window_manual:selection",
        )
        try:
            request_path = self.send_prompt_message(
                preparation.composer_message
                + "\n\nTransport document: "
                + str(preparation.bundle.transport_path),
                kind="selection_context_v2",
                workspace=effective_workspace,
            )
            if request_path is None:
                raise RuntimeError("Trae did not accept the selection request")
            store.add_evidence(
                claimed=claimed,
                kind="transport_accepted",
                producer="trae_window_manual",
                strength="transport",
                summary={"request_path": str(request_path)},
            )
            store.complete_attempt(
                claimed,
                delivery_state="adapter_accepted",
            )
            try:
                export_delivery_receipt(
                    store,
                    preparation.intent.delivery.delivery_id,
                )
            except Exception:
                logger.exception("Trae selection receipt export failed")
            return request_path
        except Exception as exc:
            store.fail_attempt(
                claimed,
                error_code="adapter_unavailable",
                error_message=str(exc),
                retryable=False,
            )
            return None

    def setup_ui(self):
        """Setting up the user interface"""
        # Main frame
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # Title
        ttk.Label(
            main_frame, text=translate("CodeIntegrationMessages", "Взаимодействие с окнами"), font=("Helvetica", 14, "bold")
        ).pack(pady=(0, 10))

        # Create the tabs
        notebook = ttk.Notebook(main_frame)
        notebook.pack(fill=tk.BOTH, expand=True)

        # Window selection tab
        window_frame = ttk.Frame(notebook, padding="10")
        notebook.add(window_frame, text=translate("CodeIntegrationMessages", "Выбор окна"))
        self.setup_window_tab(window_frame)

        # Text sending tab
        interaction_frame = ttk.Frame(notebook, padding="10")
        notebook.add(interaction_frame, text=translate("CodeIntegrationMessages", "Отправка текста"))
        self.setup_interaction_tab(interaction_frame)

        # Settings tab
        settings_frame = ttk.Frame(notebook, padding="10")
        notebook.add(settings_frame, text=translate("CodeIntegrationMessages", "Настройки"))
        self.setup_settings_tab(settings_frame)

        # Buttons at the bottom
        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(fill=tk.X, pady=10)

        ttk.Button(btn_frame, text=translate("CodeIntegrationMessages", "Выход"), command=self.root.quit).pack(
            side=tk.RIGHT, padx=5
        )

    def setup_window_tab(self, parent):
        """Setting up the window selection tab"""
        # Button for starting window selection
        ttk.Button(
            parent, text=translate("CodeIntegrationMessages", "Открыть селектор окон"), command=self.open_window_selector
        ).pack(pady=(0, 10))

        # Frame for showing information about the selected window
        info_frame = ttk.LabelFrame(parent, text=translate(
            "CodeIntegrationMessages",
            "Информация о выбранном окне",
        ))
        info_frame.pack(fill=tk.BOTH, expand=True, pady=5)

        # Text field for information
        self.window_info_text = tk.Text(info_frame, height=8, wrap=tk.WORD)
        self.window_info_text.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.window_info_text.config(state=tk.DISABLED)

        # Button for refreshing the information
        ttk.Button(
            parent, text=translate("CodeIntegrationMessages", "Обновить информацию об окне"), command=self.update_window_info
        ).pack(pady=5)

    def setup_interaction_tab(self, parent):
        """Setting up the text sending tab"""
        # Frame for sending text
        send_frame = ttk.LabelFrame(parent, text=translate(
            "CodeIntegrationMessages",
            "Отправка текста в выбранное окно",
        ))
        send_frame.pack(fill=tk.BOTH, expand=True, pady=5)

        # Text field for entering text
        text_frame = ttk.Frame(send_frame)
        text_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        ttk.Label(text_frame, text=translate("CodeIntegrationMessages", "Текст для отправки:")).pack(
            anchor=tk.W, padx=5, pady=2
        )

        self.text_input = tk.Text(text_frame, height=8, wrap=tk.WORD)
        self.text_input.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        # Frame for sending options
        options_frame = ttk.Frame(send_frame)
        options_frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Label(options_frame, text=translate(
            "CodeIntegrationMessages",
            "Задержка перед отправкой (сек):",
        )).pack(
            side=tk.LEFT, padx=(0, 5)
        )
        self.delay_var = tk.StringVar(value="3")
        ttk.Spinbox(
            options_frame, from_=1, to=10, textvariable=self.delay_var, width=5
        ).pack(side=tk.LEFT)

        # Frame for the buttons
        btn_frame = ttk.Frame(send_frame)
        btn_frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Button(
            btn_frame,
            text=translate("CodeIntegrationMessages", "Отправить из буфера обмена"),
            command=self.send_from_clipboard,
        ).pack(side=tk.LEFT, padx=5)

        ttk.Button(btn_frame, text=translate("CodeIntegrationMessages", "Отправить текст"), command=self.send_text).pack(
            side=tk.RIGHT, padx=5
        )

        # Sending status
        self.status_var = tk.StringVar(value=translate(
            "CodeIntegrationMessages",
            "Готов к отправке",
        ))
        ttk.Label(
            parent, textvariable=self.status_var, font=("Helvetica", 10, "italic")
        ).pack(pady=5)

    def setup_settings_tab(self, parent):
        """Setting up the settings tab"""
        # Frame for the cursor position
        cursor_frame = ttk.LabelFrame(parent, text=translate(
            "CodeIntegrationMessages",
            "Настройка позиции курсора",
        ))
        cursor_frame.pack(fill=tk.X, pady=5)

        ttk.Label(
            cursor_frame,
            text=translate(
                "CodeIntegrationMessages",
                "По умолчанию курсор устанавливается на 100 пикселей левее и выше от "
                "правого нижнего угла окна.",
            ),
            wraplength=550,
        ).pack(padx=5, pady=5)

        offset_frame = ttk.Frame(cursor_frame)
        offset_frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Label(offset_frame, text=translate("CodeIntegrationMessages", "Смещение X:")).pack(side=tk.LEFT, padx=(0, 5))
        self.offset_x_var = tk.StringVar(value="100")
        ttk.Entry(offset_frame, textvariable=self.offset_x_var, width=5).pack(
            side=tk.LEFT, padx=(0, 10)
        )

        ttk.Label(offset_frame, text=translate("CodeIntegrationMessages", "Смещение Y:")).pack(side=tk.LEFT, padx=(0, 5))
        self.offset_y_var = tk.StringVar(value="100")
        ttk.Entry(offset_frame, textvariable=self.offset_y_var, width=5).pack(
            side=tk.LEFT
        )

        ttk.Button(
            cursor_frame,
            text=translate("CodeIntegrationMessages", "Проверить позицию курсора"),
            command=self.test_cursor_position,
        ).pack(padx=5, pady=5)

        # Frame for additional settings
        extra_frame = ttk.LabelFrame(parent, text=translate(
            "CodeIntegrationMessages",
            "Дополнительные настройки",
        ))
        extra_frame.pack(fill=tk.X, pady=5)

        # Automatically clear the text field after sending
        self.clear_after_send_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            extra_frame,
            text=translate("CodeIntegrationMessages", "Очищать текстовое поле после отправки"),
            variable=self.clear_after_send_var,
        ).pack(anchor=tk.W, padx=5, pady=5)

        # Use Enter for sending
        self.use_enter_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            extra_frame,
            text=translate("CodeIntegrationMessages", "Нажимать Enter после вставки текста"),
            variable=self.use_enter_var,
        ).pack(anchor=tk.W, padx=5, pady=5)

        # Buttons for saving settings
        ttk.Button(parent, text=translate("CodeIntegrationMessages", "Сохранить настройки"), command=self.save_settings).pack(
            pady=10
        )

    def open_window_selector(self):
        """Opens the window selector"""
        if WindowSelector is None:
            self.status_var.set(
                "Не удалось открыть селектор окон: отсутствуют зависимости (pywin32)."
            )
            messagebox.showerror(
                translate("CodeIntegrationMessages", "Селектор окон недоступен"),
                translate(
                    "CodeIntegrationMessages",
                    "Не удалось импортировать модуль выбора окна. Установите зависимости "
                    "(pywin32).",
                ),
            )
            return

        # Create the selector object
        selector = WindowSelector()
        selector.refresh_window_list()

        # Add the selector window close handler
        def on_selector_close():
            # Destroy the selector window
            selector.root.destroy()

            # Update the information in the main window after closing the selector, with a small delay
            self.root.after(100, self.refresh_after_selection)

        # Override the window close action
        selector.root.protocol("WM_DELETE_WINDOW", on_selector_close)

        # Override the selection saving method
        original_save_selection = selector.save_selection

        def enhanced_save_selection():
            # Call the original method
            original_save_selection()

            # Close the selector window
            on_selector_close()

        # Replace the saving method
        selector.save_selection = enhanced_save_selection

        # Run the main loop
        selector.root.mainloop()

    def refresh_after_selection(self):
        """Updates the information after a window is selected in the selector"""
        # Load the configuration
        if self.load_config():
            # Show a notification about the successful update
            self.status_var.set("Выбрано новое окно! Информация обновлена.")

            # Show a messagebox with information
            messagebox.showinfo(
                translate("CodeIntegrationMessages", "Окно выбрано"),
                translate(
                    "CodeIntegrationMessages",
                    "Выбрано окно: {title}\n"
                    "HWND: {selected_hwnd}",
                ).format(title=self.window_info['title'], selected_hwnd=self.selected_hwnd),
            )

    def load_config(self):
        """
        Loads the configuration

        Returns:
            bool: True if loading succeeded, otherwise False
        """
        logger.info(f"Starting to load the configuration from {CONFIG_FILE}")

        if not os.path.exists(CONFIG_FILE):
            logger.warning(f"Configuration file not found: {CONFIG_FILE}")
            self.status_var.set("Конфигурация не найдена. Выберите окно.")
            return False

        try:
            # Load the configuration from a file
            logger.debug(f"Reading the configuration file...")
            with open(CONFIG_FILE, "r") as f:
                config = json.load(f)

            logger.debug(f"Loaded configuration: {config}")

            # Check whether the selected window exists
            logger.debug(f"Checking the existence of a window with HWND: {config['hwnd']}")
            try:
                import win32gui

                if not win32gui.IsWindow(config["hwnd"]):
                    logger.warning(f"The window with HWND {config['hwnd']} no longer exists")
                    self.status_var.set(
                        f"Окно с HWND {config['hwnd']} больше не существует. Выберите новое окно."
                    )
                    return False
                logger.debug(f"The window with HWND {config['hwnd']} exists")
            except ImportError as ie:
                logger.error(f"Error while importing win32gui: {str(ie)}")
                # Continue without checking the window
                logger.warning("Continuing without checking the window")

            # Save the information
            logger.debug("Saving window information")
            self.selected_hwnd = config["hwnd"]
            self.window_info = config

            # Create the interaction object
            logger.debug("Creating the WindowInteraction object")
            if WindowInteraction is None:
                self.interaction = None
                self.status_var.set(
                    "Взаимодействие с окном недоступно: отсутствуют зависимости (autoit)."
                )
            else:
                self.interaction = WindowInteraction(self.selected_hwnd)

            # Update the information in the interface
            logger.debug("Calling the method that updates the information in the interface")
            self.update_window_info_text()

            logger.info("Configuration loaded successfully")
            self.status_var.set("Конфигурация загружена успешно")
            return True

        except Exception as e:
            logger.error(f"Error while loading the configuration: {str(e)}")
            self.status_var.set(f"Ошибка при загрузке конфигурации: {str(e)}")
            return False


    def update_window_info(self):
        """Updates the information about the selected window"""
        if not self.interaction:
            self.status_var.set("Окно не выбрано. Используйте селектор окон.")
            return

        if self.interaction.update_window_info():
            self.window_info = self.interaction.get_window_info()
            self.update_window_info_text()
            self.status_var.set("Информация об окне обновлена")
        else:
            self.status_var.set("Не удалось обновить информацию об окне")

    def update_window_info_text(self):
        """Updates the text field with information about the selected window"""
        if not self.window_info:
            return

        # Get information about the window position
        left, top, right, bottom = self.window_info["rect"]
        width = right - left
        height = bottom - top

        # Calculate the position for the input field
        try:
            offset_x = int(self.offset_x_var.get())
            offset_y = int(self.offset_y_var.get())
        except ValueError:
            offset_x = 100
            offset_y = 100

        input_x = right - offset_x
        input_y = bottom - offset_y

        # Build the text
        info_text = f"HWND: {self.selected_hwnd}\n"
        info_text += translate(
            "CodeIntegrationMessages",
            "Заголовок: {title}\n",
        ).format(title=self.window_info['title'])
        info_text += translate(
            "CodeIntegrationMessages",
            "Класс: {class_name}\n",
        ).format(class_name=self.window_info['class_name'])
        info_text += translate(
            "CodeIntegrationMessages",
            "Размер: {width}x{height}, Позиция: ({left}, {top})\n",
        ).format(width=width, height=height, left=left, top=top)
        info_text += translate(
            "CodeIntegrationMessages",
            "Позиция для ввода: ({input_x}, {input_y})",
        ).format(input_x=input_x, input_y=input_y)

        # Update the text field
        self.window_info_text.config(state=tk.NORMAL)
        self.window_info_text.delete("1.0", tk.END)
        self.window_info_text.insert(tk.END, info_text)
        self.window_info_text.config(state=tk.DISABLED)

    def send_text(self):
        """Sends the text from the text field"""
        if not self.interaction:
            self.status_var.set("Окно не выбрано. Используйте селектор окон.")
            return

        # Get the text from the input field
        text = self.text_input.get("1.0", tk.END).strip()
        if not text:
            self.status_var.set("Введите текст для отправки")
            return

        # Get the delay
        try:
            delay = int(self.delay_var.get())
        except ValueError:
            delay = 3

        # Set the status
        self.status_var.set(f"Подготовка к отправке. Отправка через {delay} секунд...")
        self.root.update()

        # Send the text
        if self.interaction.send_text_with_countdown(text, delay):
            self.status_var.set("Текст успешно отправлен")

            # Clear the input field if needed
            if self.clear_after_send_var.get():
                self.text_input.delete("1.0", tk.END)
        else:
            self.status_var.set("Не удалось отправить текст")

    def send_from_clipboard(self):
        """Sends text from the clipboard"""
        # Get the text from the clipboard
        try:
            if pyperclip is not None:
                text = pyperclip.paste()
            else:
                text = self.root.clipboard_get()

            if not text:
                self.status_var.set("Буфер обмена пуст")
                return

            # Show the text in the input field
            self.text_input.delete("1.0", tk.END)
            self.text_input.insert(tk.END, text)

            # Send the text
            self.send_text()

        except Exception as e:
            self.status_var.set(f"Ошибка при работе с буфером обмена: {str(e)}")

    def test_cursor_position(self):
        """Tests the cursor position"""
        if not self.interaction:
            self.status_var.set("Окно не выбрано. Используйте селектор окон.")
            return

        # Get information about the window position
        left, top, right, bottom = self.window_info["rect"]

        # Calculate the position for the input field
        try:
            offset_x = int(self.offset_x_var.get())
            offset_y = int(self.offset_y_var.get())
        except ValueError:
            offset_x = 100
            offset_y = 100

        input_x = right - offset_x
        input_y = bottom - offset_y

        # Activate the window
        if not self.interaction.activate_window():
            self.status_var.set("Не удалось активировать окно")
            return

        # Set the status
        self.status_var.set(
            f"Установка курсора в позицию ({input_x}, {input_y}) через 3 секунды..."
        )
        self.root.update()

        # Give time for switching
        time.sleep(3)

        # Set the cursor
        import pyautogui

        pyautogui.moveTo(input_x, input_y)

        self.status_var.set(f"Курсор установлен в позицию ({input_x}, {input_y})")

    def save_settings(self):
        """Saves the settings"""
        # Save the cursor offsets
        try:
            offset_x = int(self.offset_x_var.get())
            offset_y = int(self.offset_y_var.get())

            # Saving to a configuration file can be added here
            # In this version we just update the information in the interface
            self.update_window_info_text()

            self.status_var.set("Настройки сохранены")

        except ValueError:
            self.status_var.set("Ошибка: смещения должны быть числами")


for _method_name in (
    "setup_ui",
    "setup_window_tab",
    "setup_interaction_tab",
    "setup_settings_tab",
    "open_window_selector",
    "refresh_after_selection",
    "load_config",
    "update_window_info_text",
    "update_window_info",
    "send_text",
    "send_from_clipboard",
    "test_cursor_position",
    "save_settings",
):
    if not hasattr(TraeApp, _method_name):
        setattr(TraeApp, _method_name, getattr(TraeInteraction, _method_name))


# Function for launching the application
def main():
    app = TraeApp()
    app.root.mainloop()


if __name__ == "__main__":
    main()
