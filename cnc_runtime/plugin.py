"""Optional Screph integration; the standalone runtime never imports this file."""
from dataclasses import replace

from mode_plugins.api import PluginHandle, PluginSpec, ProcessingPolicy, PlatformSpec
from PySide6.QtCore import QT_TRANSLATE_NOOP


# Finite image/geometry operations. Registration alone never admits an operation
# to a machine workflow; this projection belongs to this plugin.
CNC_PLANAR_STEPS = frozenset({
    "canny", "hsv_mask", "kmeans_mask", "grabcut", "watershed", "superpixels",
    "yolo_seg", "hough_lines", "hough_circles", "mser", "contours_detect",
    "adaptive_threshold", "point_region_grow", "shape_analyze", "line_rect_layout",
    "feature_match", "before_after_diff", "align_to_reference", "mobile_sam",
    "fast_sam", "efficient_sam", "camera_undistort", "filter_detections",
    "image_lighting", "python_code", "preprocess_grayscale",
    "preprocess_brightness_contrast", "preprocess_gamma", "preprocess_gaussian_blur",
    "preprocess_median_blur", "preprocess_clahe", "preprocess_resize",
    "preprocess_crop_pad", "preprocess_rotate", "preprocess_deskew",
    "apply_mask_to_image", "invert_mask", "morph", "extract_contours",
    "calibrated_plane_measure", "roi_extract", "normalize_lighting",
    "threshold_mask", "morphology", "connected_components", "find_contours",
    "filter_contours", "template_match", "align_reference_ecc", "reference_diff",
    "measure_distance", "measure_contour", "measure_rotated_rect", "measure_circle",
    "measure_angle", "check_tolerance", "export_vector",
})


def package_hooks(language, selection=None):
    """Freeze GUI language and target before the package worker starts."""
    from screen_selector.selector.application.industrial_program_service import IndustrialPackageHooks
    from .authoring_exchange import create_session
    from .distribution import export_package
    from .target_platform import target

    selection = selection or {"platform_id": "linuxcnc"}
    platform = target(selection["platform_id"], selection.get("custom_name", ""))
    target_args = ("--target-platform", platform["platform_id"])
    if platform["platform_id"] == "custom":
        target_args += ("--target-name", platform["custom_name"])

    def prepare(root):
        return export_package(root / "source")

    def configure(spec, root):
        create_session(root / "authoring")
        return replace(spec, argv=(*spec.argv, "--language", language, *target_args),
                       environment={**spec.environment,
                                    "SCREPH_CNC_AUTHORING_SESSION": str(root / "authoring")})

    def mount(service, workbench, root):
        from .processing_authoring import AuthoringSession
        return AuthoringSession(service, workbench, root / "authoring")

    return IndustrialPackageHooks("screph.cnc-runtime", prepare, configure, mount)


def install(host):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QAction
    from .plugin_workspace import CNCWorkspace

    def open_runtime(role=None):
        from .authoring_exchange import ROLES
        from i18n.translation_manager import get_translation_manager
        if role is not None and role not in ROLES:
            raise ValueError("Unknown CNC processing role")
        language = get_translation_manager().get_current_language()
        selected = host.service("project.target").current()
        host.service("industrial.program").open(hooks=package_hooks(language, selected), payload=role)

    class RuntimeAction(QAction):
        def retranslate_ui(self):
            self.setText(QCoreApplication.translate("CNCWorkspace", "Открыть CNC Runtime"))

        def event(self, event):
            if event.type() == QEvent.Type.LanguageChange:
                self.retranslate_ui()
            return super().event(event)

    workspace = CNCWorkspace(host, open_runtime)
    host.add_widget(workspace, slot="cv.header")
    action = RuntimeAction(host.parent)
    action.setObjectName("cncRuntimeAction")
    action.retranslate_ui()
    action.triggered.connect(lambda _checked=False: open_runtime())
    host.add_action(action, slot="shell.file")

    def refresh():
        workspace.retranslate_ui()
        action.retranslate_ui()

    def transition_blocker():
        try:
            return host.service("industrial.program").configuration_blocker()
        except RuntimeError:
            return None  # Retained hidden contribution; its port is inactive.

    from mode_plugins.platform_ui import with_platform_controls
    return with_platform_controls(host, PluginHandle(refresh=refresh, transition_blocker=transition_blocker), "industrial", "cnc_planar",
                                  prepare=open_runtime)


def plugin():
    return PluginSpec(
        id="cnc", mode="industrial", context="cnc_planar",
        title=QT_TRANSLATE_NOOP("ProgramModePresentation", "Плоская обработка ЧПУ"),
        translation_context="ProgramModePresentation", install=install,
        default_platform="linuxcnc",
        platforms=(
            PlatformSpec("linuxcnc", "LinuxCNC", QT_TRANSLATE_NOOP("ModePlatforms", "Подготовка G-code и проверка траекторий в CNC Runtime для LinuxCNC."),
                         artifact_kind="cnc_gcode", guidance="G21/G17/G90, I/J относительно начала дуги (G91.1). Указать инструмент, материал, привязку и безопасную высоту. Проверить программу в симуляции до станка.",
                         requirements=("Калибровка изображения", "Инструмент, материал и привязка", "Проверка станочных ограничений"),
                         docs_url="https://linuxcnc.org/docs/stable/html/gcode/g-code.html"),
            PlatformSpec("ncstudio", "NcStudio (Weihong)", QT_TRANSLATE_NOOP("ModePlatforms", "Файловый экспорт G-code для NcStudio. Передача файлом с проверкой версии контроллера."),
                         artifact_kind="cnc_gcode_offline", guidance="Использовать NcStudio-адаптер CNC Runtime: G21/G17/G90/G54 и относительные I/J, без LinuxCNC G91.1. Уточнить модель и версию контроллера, проверить в его симуляции. Квитанция файла не подтверждает исполнение станком.",
                         requirements=("Калибровка изображения", "Модель и версия NcStudio", "Проверка диалекта на контроллере"),
                         docs_url="https://www.weihong.com.cn/products/detail/45"),
        ),
        policy=ProcessingPolicy(
            allowed_steps=CNC_PLANAR_STEPS,
            hidden_surfaces=frozenset({"industrial.workspace", "video.workspace", "gui_automation.workspace"}),
            allow_temporal_structure=False,
        ),
    )
