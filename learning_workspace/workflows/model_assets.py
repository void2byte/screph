"""Model assets.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication

from runtime.qt_jobs import JobResult, JobStatus
from training_experiments.mask_propagation import MASK_PROPAGATION_PROVIDER_REF
from training_experiments.prompt_segmentation import (
    MOBILE_SAM_ASSET,
    install_prompt_segmentation_asset,
    probe_prompt_segmentation_asset,
)
from training_experiments.sam2_mask_propagation import (
    SAM2_HIERA_TINY_ASSET,
    SAM2_MASK_PROPAGATION_PROVIDER_REF,
    install_sam2_asset,
    probe_sam2_asset,
)
from training_experiments.torchvision_weights import torch_hub_dir_from_torch_home
from training_experiments.training_model_assets import (
    TrainingModelAsset,
    install_training_model_asset,
    training_model_asset,
)
from utils.ml_cache_environment import managed_torch_home
from utils.server_client import download_url_to_file

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

import logging

logger = logging.getLogger("learning_workspace.coordinator")


def start_pretrained_weights_install(
    workspace: LearningWorkspaceCoordinator,
    task_ref: str,
    architecture: str,
) -> None:
    if workspace._job_controller.is_running:
        workspace.training_panel.set_pretrained_weights_download_finished(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Сначала дождитесь завершения другой фоновой операции.",
            )
        )
        return
    asset = training_model_asset(task_ref, architecture)
    torch_hub_dir = torch_hub_dir_from_torch_home(managed_torch_home())
    workspace._job_kind = "pretrained-weights-install"
    workspace.training_panel.set_pretrained_weights_download_busy(
        task_ref,
        architecture,
    )
    try:
        workspace._job_controller.start(
            "learning.install-pretrained-weights",
            lambda _request, token: workspace._install_pretrained_weights_job(
                asset,
                torch_hub_dir,
                token,
            ),
        )
    except Exception as error:
        workspace._job_kind = ""
        workspace.training_panel.set_pretrained_weights_download_finished(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Не удалось начать загрузку весов: {error}",
            ).format(error=str(error))
        )


def install_pretrained_weights_job(
    workspace: LearningWorkspaceCoordinator,
    asset: TrainingModelAsset,
    torch_hub_dir: Path,
    token,
) -> dict[str, str]:
    def report_progress(_label: str, received: int, total: int) -> None:
        token.checkpoint()
        workspace.pretrained_weights_download_progress.emit(
            asset.task_ref,
            asset.architecture,
            int(received),
            int(total),
        )

    def cancellation_requested() -> bool:
        token.checkpoint()
        return False

    def download(temporary: Path) -> None:
        download_url_to_file(
            url=asset.url,
            destination=temporary,
            label=asset.display_name,
            timeout_sec=120,
            progress_callback=report_progress,
            cancellation_callback=cancellation_requested,
        )

    installed = install_training_model_asset(
        asset,
        torch_hub_dir,
        download,
    )
    return {
        "task_ref": asset.task_ref,
        "architecture": asset.architecture,
        "path": str(installed),
    }


def cancel_pretrained_weights_install(workspace: LearningWorkspaceCoordinator) -> None:
    if (
        workspace._job_kind == "pretrained-weights-install"
        and workspace._job_controller.is_running
    ):
        workspace._job_controller.cancel(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Загрузка весов отменена пользователем.",
            )
        )


def finish_pretrained_weights_install(
    workspace: LearningWorkspaceCoordinator, result: JobResult
) -> None:
    if result.status is JobStatus.SUCCEEDED:
        message = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Веса установлены и прошли полную проверку SHA-256. Проверяем выбранную модель ещё раз; обучение не запущено.",
        )
    elif result.status is JobStatus.CANCELLED:
        message = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Загрузка весов остановлена. Проверяем локальное состояние: файл мог успеть пройти проверку и установиться. Предобученные веса остаются выбранными, обучение не запущено.",
        )
    else:
        error = (
            result.error.message
            if result.error is not None
            else QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "неизвестная ошибка",
            )
        )
        message = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Веса не установлены: {error}. Предобученные веса остаются выбранными, обучение не запущено.",
        ).format(error=error)
    workspace.training_panel.set_pretrained_weights_download_finished(message)
    if result.status in {JobStatus.SUCCEEDED, JobStatus.CANCELLED}:
        workspace._request_training_environment_probe()


def refresh_prompt_model_status(workspace: LearningWorkspaceCoordinator) -> str:
    if workspace._job_kind == "prompt-model-install":
        return "installing"
    try:
        probe = probe_prompt_segmentation_asset(managed_torch_home())
        status = str(probe["status"])
    except Exception as error:
        logger.exception("Cannot inspect the MobileSAM asset")
        workspace.segmentation_panel.set_prompt_model_status(
            "broken",
            QCoreApplication.translate(
                "LearningMessages",
                "Не удалось проверить MobileSAM: {error}",
            ).format(error=error),
        )
        return "broken"
    if status == "missing":
        message = (
            QCoreApplication.translate(
                "LearningMessages",
                "MobileSAM не установлен. Установите проверенный файл 40,7 MB кнопкой "
                "ниже; код и терминал не нужны.",
            )
        )
    elif status == "broken":
        message = (
            QCoreApplication.translate(
                "LearningMessages",
                "Локальный файл MobileSAM повреждён или отличается от закреплённого "
                "SHA-256. Переустановите его кнопкой ниже.",
            )
        )
    elif workspace._ml_runtime_status != "valid":
        status = "runtime"
        message = (
            QCoreApplication.translate(
                "LearningMessages",
                "MobileSAM установлен, но ML-компоненты Screph не готовы. Откройте "
                "«Компоненты и зависимости» в панели обучения.",
            )
        )
    else:
        status = "valid"
        message = (
            QCoreApplication.translate(
                "LearningMessages",
                "MobileSAM установлен и проверен по полному SHA-256. Выполнение локальное; "
                "результат требует вашего решения.",
            )
        )
    workspace.segmentation_panel.set_prompt_model_status(status, message)
    return status


def start_prompt_model_install(workspace: LearningWorkspaceCoordinator) -> None:
    if workspace._job_controller.is_running:
        workspace.segmentation_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Сначала дождитесь завершения другой фоновой операции.",
            )
        )
        return
    workspace._job_kind = "prompt-model-install"
    workspace.segmentation_panel.set_prompt_model_install_busy(
        True,
        QCoreApplication.translate(
            "LearningMessages",
            "Загружаем закреплённый MobileSAM и проверяем полный SHA-256…",
        ),
    )
    try:
        workspace._job_controller.start(
            "learning.install-prompt-segmentation-model",
            lambda _request, token: workspace._install_prompt_model_job(token),
        )
    except Exception as error:
        workspace._job_kind = ""
        workspace.segmentation_panel.set_prompt_model_install_busy(False)
        status = workspace._refresh_prompt_model_status()
        workspace.segmentation_panel.set_prompt_model_status(
            status,
            QCoreApplication.translate(
                "LearningMessages",
                "Не удалось начать загрузку MobileSAM: {error}",
            ).format(error=error),
        )


def install_prompt_model_job(
    workspace: LearningWorkspaceCoordinator, token
) -> dict[str, str]:
    def report_progress(_label: str, received: int, total: int) -> None:
        token.checkpoint()
        workspace.prompt_model_download_progress.emit(int(received), int(total))

    def cancellation_requested() -> bool:
        token.checkpoint()
        return False

    def download(temporary: Path) -> None:
        download_url_to_file(
            url=MOBILE_SAM_ASSET.url,
            destination=temporary,
            label=MOBILE_SAM_ASSET.display_name,
            timeout_sec=120,
            progress_callback=report_progress,
            cancellation_callback=cancellation_requested,
        )

    installed = install_prompt_segmentation_asset(
        managed_torch_home(),
        download,
    )
    return {"path": str(installed), "digest": MOBILE_SAM_ASSET.digest}


def cancel_prompt_model_install(workspace: LearningWorkspaceCoordinator) -> None:
    if workspace._job_kind == "prompt-model-install":
        workspace._job_controller.cancel(QCoreApplication.translate(
            "LearningMessages",
            "Загрузка MobileSAM отменена пользователем.",
        ))


def finish_prompt_model_install(
    workspace: LearningWorkspaceCoordinator, result: JobResult
) -> None:
    workspace.segmentation_panel.set_prompt_model_install_busy(False)
    status = workspace._refresh_prompt_model_status()
    if result.status is JobStatus.SUCCEEDED:
        workspace.segmentation_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "MobileSAM установлен и проверен. Обучающая разметка не изменена.",
            )
        )
    elif result.status is JobStatus.CANCELLED:
        workspace.segmentation_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Загрузка MobileSAM остановлена.",
            )
        )
    else:
        error = (
            result.error.message if result.error is not None else QCoreApplication.translate(
                "LearningMessages",
                "неизвестная ошибка",
            )
        )
        workspace.segmentation_panel.set_prompt_model_status(
            status,
            QCoreApplication.translate(
                "LearningMessages",
                "MobileSAM не установлен: {error}",
            ).format(error=error),
        )


def on_mask_propagation_provider_changed(
    workspace: LearningWorkspaceCoordinator,
    _provider_ref: str = "",
) -> None:
    workspace._refresh_mask_propagation_provider_status()
    workspace._refresh_mask_propagation_context()


def refresh_mask_propagation_provider_status(
    workspace: LearningWorkspaceCoordinator,
) -> str:
    provider_ref = workspace.segmentation_panel.mask_propagation_provider
    if provider_ref == MASK_PROPAGATION_PROVIDER_REF:
        workspace.segmentation_panel.set_mask_propagation_provider_status(
            "valid",
            QCoreApplication.translate(
                "LearningMessages",
                "OpenCV переносит маску быстро на CPU. Он лучше всего работает на соседних "
                "кадрах с небольшим движением; каждую маску нужно проверить.",
            ),
        )
        return "valid"
    if provider_ref != SAM2_MASK_PROPAGATION_PROVIDER_REF:
        workspace.segmentation_panel.set_mask_propagation_provider_status(
            "broken",
            QCoreApplication.translate("LearningMessages", "Неизвестный способ переноса маски."),
        )
        return "broken"
    if workspace._job_kind == "mask-propagation-model-install":
        return "installing"
    try:
        probe = probe_sam2_asset(managed_torch_home())
        status = str(probe["status"])
    except Exception as error:
        logger.exception("Cannot inspect the SAM 2.1 asset")
        workspace.segmentation_panel.set_mask_propagation_provider_status(
            "broken",
            QCoreApplication.translate(
                "LearningMessages",
                "Не удалось проверить SAM 2.1 Tiny: {error}",
            ).format(error=error),
        )
        return "broken"
    if status == "missing":
        message = (
            QCoreApplication.translate(
                "LearningMessages",
                "SAM 2.1 Tiny не установлен. Кнопка ниже загрузит официальный checkpoint "
                "156 MB и проверит полный SHA-256; терминал не нужен.",
            )
        )
    elif status == "broken":
        message = (
            QCoreApplication.translate(
                "LearningMessages",
                "Файл SAM 2.1 Tiny повреждён или не совпадает с закреплённым SHA-256. "
                "Переустановите его кнопкой ниже.",
            )
        )
    elif workspace._ml_runtime_status != "valid" or not workspace._sam2_runtime_enabled:
        status = "runtime"
        message = (
            QCoreApplication.translate(
                "LearningMessages",
                "Checkpoint SAM 2.1 установлен, но пакет Meta SAM 2 в ML-компонентах не "
                "включён или не готов. Откройте компоненты кнопкой ниже.",
            )
        )
    else:
        status = "valid"
        message = (
            QCoreApplication.translate(
                "LearningMessages",
                "SAM 2.1 Tiny и checkpoint готовы. Модель выполняется в отдельном "
                "ML-процессе; результат остаётся временным до вашей проверки.",
            )
        )
    workspace.segmentation_panel.set_mask_propagation_provider_status(status, message)
    return status


def start_mask_propagation_model_install(
    workspace: LearningWorkspaceCoordinator,
) -> None:
    if (
        workspace.segmentation_panel.mask_propagation_provider
        != SAM2_MASK_PROPAGATION_PROVIDER_REF
    ):
        return
    if workspace._job_controller.is_running:
        workspace.segmentation_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Сначала дождитесь завершения другой фоновой операции.",
            )
        )
        return
    workspace._job_kind = "mask-propagation-model-install"
    workspace.segmentation_panel.set_mask_propagation_model_install_busy(
        True,
        QCoreApplication.translate(
            "LearningMessages",
            "Загружаем официальный SAM 2.1 Tiny и проверяем полный SHA-256…",
        ),
    )
    try:
        workspace._job_controller.start(
            "learning.install-sam2-mask-propagation-model",
            lambda _request, token: workspace._install_mask_propagation_model_job(
                token
            ),
        )
    except Exception as error:
        workspace._job_kind = ""
        workspace.segmentation_panel.set_mask_propagation_model_install_busy(False)
        workspace._refresh_mask_propagation_provider_status()
        workspace._show_operation_failure(str(error))


def install_mask_propagation_model_job(
    workspace: LearningWorkspaceCoordinator, token
) -> dict[str, str]:
    def report_progress(_label: str, received: int, total: int) -> None:
        token.checkpoint()
        workspace.mask_propagation_model_download_progress.emit(
            int(received),
            int(total),
        )

    def cancellation_requested() -> bool:
        token.checkpoint()
        return False

    def download(temporary: Path) -> None:
        download_url_to_file(
            url=SAM2_HIERA_TINY_ASSET.url,
            destination=temporary,
            label=SAM2_HIERA_TINY_ASSET.display_name,
            timeout_sec=180,
            progress_callback=report_progress,
            cancellation_callback=cancellation_requested,
        )

    installed = install_sam2_asset(managed_torch_home(), download)
    return {"path": str(installed), "digest": SAM2_HIERA_TINY_ASSET.digest}


def cancel_mask_propagation_model_install(
    workspace: LearningWorkspaceCoordinator,
) -> None:
    if workspace._job_kind == "mask-propagation-model-install":
        workspace._job_controller.cancel(
            QCoreApplication.translate(
                "LearningMessages",
                "Загрузка SAM 2.1 Tiny отменена пользователем.",
            )
        )


def finish_mask_propagation_model_install(
    workspace: LearningWorkspaceCoordinator, result: JobResult
) -> None:
    workspace.segmentation_panel.set_mask_propagation_model_install_busy(False)
    status = workspace._refresh_mask_propagation_provider_status()
    if result.status is JobStatus.SUCCEEDED:
        workspace.segmentation_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "SAM 2.1 Tiny установлен и проверен. Разметка не изменена.",
            )
        )
    elif result.status is JobStatus.CANCELLED:
        workspace.segmentation_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Загрузка SAM 2.1 Tiny остановлена.",
            )
        )
    else:
        error = (
            result.error.message if result.error is not None else QCoreApplication.translate(
                "LearningMessages",
                "неизвестная ошибка",
            )
        )
        workspace.segmentation_panel.set_mask_propagation_provider_status(
            status,
            QCoreApplication.translate(
                "LearningMessages",
                "SAM 2.1 Tiny не установлен: {error}",
            ).format(error=error),
        )
