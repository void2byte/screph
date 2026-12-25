from typing import Protocol

class ProjectSaveService(Protocol):
    def _copy_guide(
        self,
        project_dir: str,
        guide_path: str,
        output_name: str | None = None,
    ) -> None: ...

    def _generate_project_main_py(
        self,
        project_dir: str,
        project_name: str,
        language_code: str,
    ) -> None: ...

    def _generate_pyautogui_main_py(
        self,
        project_dir: str,
        project_name: str,
        language_code: str,
    ) -> None: ...
