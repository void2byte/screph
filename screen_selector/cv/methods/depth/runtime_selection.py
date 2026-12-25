"""Use the same selected ML component as other model operations."""

from runtime.dependencies import RuntimeDependencyService
from runtime.dependencies.service import RuntimeDependencyServiceError
from PySide6.QtCore import QCoreApplication



def selected_depth_python(*, panel=None, python_executable=None):
    if python_executable is not None:
        return python_executable  # exact executable validated by the process owner
    settings = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if settings is None:
        raise ValueError(QCoreApplication.translate('DepthCVMethod', "Для расчёта глубины выберите ML-среду во вкладке «Компоненты и среды»."))
    try:
        command = RuntimeDependencyService(settings_manager=settings).python_command_for_component("ml.runtime")
    except (RuntimeDependencyServiceError, OSError) as exc:
        raise ValueError(QCoreApplication.translate('DepthCVMethod', "ML-среда недоступна: {reason}. Выберите или восстановите ML во вкладке «Компоненты и среды».").format(reason=exc)) from exc
    if len(command) != 1:
        raise ValueError(QCoreApplication.translate('DepthCVMethod', "ML-среда должна указывать один исполняемый файл Python."))
    return command[0]
