from typing import Protocol

from utils.code_tool_guides import (
    CLICKERMANN_GUIDE_PATH,
    PYAUTOGUI_GUIDE_PATH,
)


class ProjectSaveService(Protocol):
    def _copy_guide(self, project_dir: str, guide_path: str) -> None: ...

    def _generate_pyautogui_main_py(self, project_dir: str, project_name: str) -> None: ...

    def _generate_clickermann_script(self, project_dir: str, project_name: str) -> None: ...
