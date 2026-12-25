"""
Module of project save strategies.

Provides an abstraction for the various ways of saving a project
with a unified interface and no code duplication.
"""

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional, List, TYPE_CHECKING

from utils.agent_instructions import AGENT_INSTRUCTIONS_OUTPUT_NAME
from utils.project_localization import project_text, validate_project_language

if TYPE_CHECKING:
    from screen_selector.selector.application.save_service import (
        ProjectSaveService,
    )

logger = logging.getLogger(__name__)


@dataclass
class SaveContext:
    """Project save context."""

    project_dir: str
    project_name: str
    json_path: str
    elements: List
    agent_guide_path: str
    language_code: str
    data_manager: Optional[object] = None


def _copy_agent_guide(
    context: SaveContext,
    action_handler: "ProjectSaveService",
) -> None:
    if not context.agent_guide_path:
        raise ValueError("SaveContext.agent_guide_path is required")
    action_handler._copy_guide(
        context.project_dir,
        context.agent_guide_path,
        AGENT_INSTRUCTIONS_OUTPUT_NAME,
    )


class SaveStrategy(ABC):
    """Base class of a save strategy."""

    @abstractmethod
    def prepare_project(
        self, context: SaveContext, action_handler: "ProjectSaveService"
    ) -> bool:
        """
        Prepares the project after the JSON is saved (copying files, code generation, etc.).

        Args:
            context: Save context with information about the project.
            action_handler: Reference to ProjectSaveService for access to the generation methods.

        Returns:
            True if preparation succeeded, False on error.
        """
        pass

    @abstractmethod
    def get_success_message(self, context: SaveContext) -> str:
        """Returns the message about a successful save."""
        pass

    @abstractmethod
    def get_dialog_message(self, context: SaveContext) -> str:
        """Returns the message for the success dialog."""
        pass


class BasicSaveStrategy(SaveStrategy):
    """Save only the canonical project without runtime tools."""

    def prepare_project(
        self, context: SaveContext, action_handler: "ProjectSaveService"
    ) -> bool:
        try:
            _copy_agent_guide(context, action_handler)
            return True
        except Exception:
            logger.exception("Failed to prepare the agent guide")
            return False

    def get_success_message(self, context: SaveContext) -> str:
        return project_text(context.language_code, "save_project_path").format(
            path=context.json_path
        )

    def get_dialog_message(self, context: SaveContext) -> str:
        msg = project_text(context.language_code, "save_project_dir").format(
            path=context.project_dir
        )
        return msg


class ScrephCvSaveStrategy(SaveStrategy):
    """Save a project for Screph CV and publish its agent authoring guide."""

    def prepare_project(
        self, context: SaveContext, action_handler: "ProjectSaveService"
    ) -> bool:
        try:
            _copy_agent_guide(context, action_handler)
            return True
        except Exception:
            logger.exception("Failed to prepare the Screph CV guide")
            return False

    def get_success_message(self, context: SaveContext) -> str:
        msg = project_text(context.language_code, "save_project_cv").format(
            path=context.project_dir
        )
        return msg

    def get_dialog_message(self, context: SaveContext) -> str:
        msg = (
            project_text(context.language_code, "save_project_dir").format(
                path=context.project_dir
            )
            + "\n\n"
            + project_text(context.language_code, "save_uses_cv")
        )
        return msg


class InputEmulationSaveStrategy(SaveStrategy):
    """Strategy for a project that uses the installed Screph Automate runtime."""

    def prepare_project(
        self, context: SaveContext, action_handler: "ProjectSaveService"
    ) -> bool:
        """Copies the guide and generates main.py for the installed runtime."""
        try:
            _copy_agent_guide(context, action_handler)

            # Generate main.py
            action_handler._generate_project_main_py(
                context.project_dir,
                context.project_name,
                validate_project_language(context.language_code),
            )

            return True
        except Exception as e:
            logger.error(
                f"Error while preparing the project with emulation: {e}", exc_info=True
            )
            return False

    def get_success_message(self, context: SaveContext) -> str:
        msg = project_text(context.language_code, "save_project_automate").format(
            path=context.project_dir
        )
        return msg

    def get_dialog_message(self, context: SaveContext) -> str:
        msg = (
            project_text(context.language_code, "save_project_dir").format(
                path=context.project_dir
            )
            + "\n\n"
            + project_text(context.language_code, "save_uses_automate")
        )
        return msg


class PyAutoGuiSaveStrategy(SaveStrategy):
    """Save strategy that uses PyAutoGUI."""

    def prepare_project(
        self, context: SaveContext, action_handler: "ProjectSaveService"
    ) -> bool:
        """Copies the PyAutoGUI guide and generates main.py."""
        try:
            _copy_agent_guide(context, action_handler)

            # Generate main.py for PyAutoGUI
            action_handler._generate_pyautogui_main_py(
                context.project_dir,
                context.project_name,
                validate_project_language(context.language_code),
            )

            return True
        except Exception as e:
            logger.error(f"Error while preparing the PyAutoGUI project: {e}", exc_info=True)
            return False

    def get_success_message(self, context: SaveContext) -> str:
        msg = project_text(context.language_code, "save_project_pyautogui").format(
            path=context.project_dir
        )
        return msg

    def get_dialog_message(self, context: SaveContext) -> str:
        msg = (
            project_text(context.language_code, "save_project_dir").format(
                path=context.project_dir
            )
            + "\n\n"
            + project_text(context.language_code, "save_uses_pyautogui")
        )
        return msg
