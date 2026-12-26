"""Runtime dependency manifest primitives."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from screph_process import platform_support

SOURCE_LOCAL = "local"
SOURCE_GLOBAL = "global"
SOURCE_CUSTOM = "custom"
SOURCE_INSTALL_GLOBAL = "install_global"
SOURCE_SKIP = "skip"

DEFAULT_POLICY = "install_local_show_global_savings"


@dataclass(frozen=True)
class DependencyPackage:
    id: str
    title: str
    root_requirement: str
    import_names: tuple[str, ...]
    estimated_local_size_mb: int
    default_checked: bool = True
    description: str = ""

    @property
    def default_settings(self) -> dict[str, Any]:
        return {"enabled": bool(self.default_checked)}


@dataclass(frozen=True)
class DependencyComponent:
    id: str
    title: str
    group: str
    feature_gate: str
    estimated_local_size_mb: int
    default_checked: bool = True
    default_policy: str = "install_local"
    allowed_sources: tuple[str, ...] = (
        SOURCE_LOCAL,
        SOURCE_GLOBAL,
        SOURCE_CUSTOM,
        SOURCE_INSTALL_GLOBAL,
    )
    local_path_parts: tuple[str, ...] = ()
    probe_kind: str = "python_imports"
    probe_args: tuple[str, ...] = ()
    global_executable_names: tuple[str, ...] = ()
    known_global_paths: tuple[str, ...] = ()
    required_imports: tuple[str, ...] = ()
    required_root_requirements: tuple[str, ...] = ()
    source_url: str = ""
    license_name: str = ""
    description: str = ""
    packages: tuple[DependencyPackage, ...] = ()
    supported_platforms: tuple[str, ...] = ("windows",)
    managed_platforms: tuple[str, ...] = ("windows",)

    def available_sources(self, platform: str | None = None) -> tuple[str, ...]:
        platform = platform or platform_support.current_platform()
        if platform not in self.supported_platforms:
            return (SOURCE_SKIP,)
        available = tuple(
            source for source in self.allowed_sources
            if platform in self.managed_platforms
            or source not in {SOURCE_LOCAL, SOURCE_INSTALL_GLOBAL}
        )
        return available if SOURCE_SKIP in available else available + (SOURCE_SKIP,)

    def default_settings_for_platform(self, platform: str | None = None) -> dict[str, Any]:
        settings = self.default_settings
        if SOURCE_LOCAL not in self.available_sources(platform):
            settings["selected_source"] = SOURCE_SKIP
        return settings

    @property
    def default_settings(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.default_checked),
            "selected_source": SOURCE_LOCAL,
            "global_path": "",
            "local_path": "",
            "custom_path": "",
            "external_payload_path": "",
            "use_detected_global": False,
            "allow_global_install": False,
            "package_overrides": {
                package.id: package.default_settings for package in self.packages
            },
        }

    def package_by_id(self) -> dict[str, DependencyPackage]:
        return {package.id: package for package in self.packages}


@dataclass(frozen=True)
class RuntimeDependencyManifest:
    components: tuple[DependencyComponent, ...] = field(default_factory=tuple)

    def by_id(self) -> dict[str, DependencyComponent]:
        return {component.id: component for component in self.components}

    def component(self, component_id: str) -> DependencyComponent:
        try:
            return self.by_id()[component_id]
        except KeyError as exc:
            raise KeyError(
                f"Unknown runtime dependency component: {component_id}"
            ) from exc

    def default_component_settings(self) -> dict[str, dict[str, Any]]:
        return {
            component.id: component.default_settings_for_platform()
            for component in self.components
        }


def default_runtime_dependency_manifest() -> RuntimeDependencyManifest:
    components: Iterable[DependencyComponent] = (
        DependencyComponent(
            id="codex.runtime",
            title="Codex for Windows" if platform_support.current_platform() == "windows" else "Codex CLI",
            group="code_tools",
            feature_gate="codex", estimated_local_size_mb=428, default_checked=False,
            allowed_sources=(SOURCE_LOCAL, SOURCE_GLOBAL, SOURCE_CUSTOM, SOURCE_SKIP),
            local_path_parts=("deps", "codex", "not-installed", "bin", "codex.exe"),
            probe_kind="executable", probe_args=("--version",),
            global_executable_names=("codex.exe",) if platform_support.current_platform() == "windows" else ("codex",),
            source_url="https://developers.openai.com/codex/cli/",
            license_name="Apache-2.0 and third-party notices",
            description="Native Codex CLI; shared ChatGPT account and coding runtime.",
            supported_platforms=("windows", "linux"),
        ),
        DependencyComponent(
            id="python.automation",
            title="Python runtime",
            group="python",
            feature_gate="generated_scripts",
            estimated_local_size_mb=120,
            local_path_parts=("deps", "runtimes", "python-3.12", "python.exe"),
            probe_kind="python",
            source_url="https://www.python.org/downloads/windows/",
            license_name="Python Software Foundation License",
            supported_platforms=("windows", "linux", "macos"),
        ),
        DependencyComponent(
            id="script.runtime",
            title="Automation script runtime",
            group="automation",
            feature_gate="generated_scripts",
            estimated_local_size_mb=260,
            local_path_parts=(
                "deps",
                "venvs",
                "automation-py312",
                "Scripts",
                "python.exe",
            ),
            required_imports=("numpy", "PIL", "cv2", "pyautogui"),
            license_name="Mixed Python package licenses",
            supported_platforms=("windows", "linux", "macos"),
        ),
        DependencyComponent(
            id="cv.runtime",
            title="OpenCV/CV runtime",
            group="cv",
            feature_gate="cv_analysis",
            estimated_local_size_mb=220,
            local_path_parts=(
                "deps",
                "venvs",
                "automation-py312",
                "Scripts",
                "python.exe",
            ),
            required_imports=("numpy", "PIL", "cv2"),
            license_name="Mixed Python package licenses",
            supported_platforms=("windows", "linux", "macos"),
        ),
        DependencyComponent(
            id="ocr.neural.runtime",
            title="Neural OCR runtime (CPU)",
            group="ocr",
            feature_gate="ocr",
            estimated_local_size_mb=320,
            default_checked=False,
            allowed_sources=(SOURCE_LOCAL, SOURCE_CUSTOM, SOURCE_SKIP),
            local_path_parts=("deps", "venvs", "ocr-neural-py312", "Scripts", "python.exe"),
            required_imports=("numpy", "PIL", "cv2", "onnxruntime", "rapidocr"),
            source_url="https://github.com/RapidAI/RapidOCR",
            license_name="Apache-2.0, MIT and third-party notices",
            description="Optional isolated RapidOCR / ONNX Runtime CPU environment; models are managed separately.",
            supported_platforms=("windows",),
        ),
        DependencyComponent(
            id="ocr.runtime",
            title="Tesseract OCR runtime",
            group="ocr",
            feature_gate="ocr",
            estimated_local_size_mb=180,
            local_path_parts=("deps", "ocr", "tesseract", "tesseract.exe"),
            probe_kind="executable",
            probe_args=("--version",),
            global_executable_names=("tesseract", "tesseract.exe"),
            known_global_paths=(
                r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
            ),
            required_imports=("pytesseract",),
            source_url="https://tesseract-ocr.github.io/tessdoc/Installation.html",
            license_name="Apache-2.0",
            supported_platforms=("windows", "linux", "macos"),
        ),
        DependencyComponent(
            id="video.runtime",
            title="FFmpeg video runtime",
            group="video",
            feature_gate="video_editing",
            estimated_local_size_mb=84,
            local_path_parts=("deps", "video", "ffmpeg", "bin", "ffmpeg.exe"),
            probe_kind="executable",
            probe_args=("-version",),
            global_executable_names=("ffmpeg", "ffmpeg.exe"),
            source_url="https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
            license_name="GPL/LGPL depending on upstream FFmpeg build configuration",
            description=(
                "Local FFmpeg executable used for frame-accurate video cuts "
                "without relying on a developer machine PATH entry."
            ),
            supported_platforms=("windows", "linux", "macos"),
        ),
        DependencyComponent(
            id="voice.local",
            title="Local voice runtime",
            group="voice",
            feature_gate="local_voice_annotation",
            estimated_local_size_mb=90,
            local_path_parts=(
                "deps",
                "venvs",
                "automation-py312",
                "Scripts",
                "python.exe",
            ),
            required_imports=("vosk", "pyaudio"),
            license_name="Mixed Python package licenses",
        ),
        DependencyComponent(
            id="ml.runtime",
            title="ML dependencies",
            group="ml",
            feature_gate="ml_analysis",
            supported_platforms=("windows", "linux"),
            estimated_local_size_mb=6705,
            default_checked=True,
            local_path_parts=("deps", "venvs", "ml-py312", "Scripts", "python.exe"),
            required_imports=(
                "training_experiments.candidate_runtime",
                "training_experiments.classification_worker",
                "training_experiments.detection_worker",
                "training_experiments.final_evaluation_worker",
                "training_experiments.ignite_training",
                "training_experiments.inference_worker",
                "training_experiments.resume_checkpoint",
                "training_experiments.run_control.recovery",
                "training_experiments.run_control.supervisor",
                "training_experiments.run_control.worker_process",
                "training_experiments.sam2_mask_propagation_worker",
                "training_experiments.segmentation_worker",
                "training_experiments.ultralytics_detection_worker",
                "training_experiments.ultralytics_segmentation_worker",
                "vision.sequence_models.assets",
                "vision.sequence_models.backends",
                "vision.sequence_models.sam2_source_identity",
                "vision.sequence_models.worker",
            ),
            required_root_requirements=("screph-ml-workers",),
            license_name="Mixed Python package licenses",
            packages=(
                DependencyPackage(
                    id="torch",
                    title="PyTorch",
                    root_requirement="torch",
                    import_names=("torch",),
                    estimated_local_size_mb=4200,
                    description="Core tensor and neural-network runtime.",
                ),
                DependencyPackage(
                    id="torchvision",
                    title="TorchVision",
                    root_requirement="torchvision",
                    import_names=("torchvision",),
                    estimated_local_size_mb=520,
                    description="Vision operators and model helpers for PyTorch.",
                ),
                DependencyPackage(
                    id="ultralytics",
                    title="Ultralytics",
                    root_requirement="ultralytics",
                    import_names=("ultralytics",),
                    estimated_local_size_mb=650,
                    description="YOLO/FastSAM runtime helpers.",
                ),
                DependencyPackage(
                    id="lap",
                    title="LAP assignment solver",
                    root_requirement="lap",
                    import_names=("lap",),
                    estimated_local_size_mb=4,
                    default_checked=True,
                    description="Assignment solver included for YOLO ByteTrack and BoT-SORT tracking.",
                ),
                DependencyPackage(
                    id="timm",
                    title="timm",
                    root_requirement="timm",
                    import_names=("timm",),
                    estimated_local_size_mb=180,
                    description="Image model collection used by ML workflows.",
                ),
                DependencyPackage(
                    id="transformers",
                    title="Transformers",
                    root_requirement="transformers",
                    import_names=("transformers",),
                    estimated_local_size_mb=900,
                    description="Transformer model runtime for OmniParser/captioning.",
                ),
                DependencyPackage(
                    id="einops",
                    title="einops",
                    root_requirement="einops",
                    import_names=("einops",),
                    estimated_local_size_mb=1,
                    description="Tensor reshaping used by Florence captioning.",
                ),
                DependencyPackage(
                    id="huggingface_hub",
                    title="Hugging Face Hub",
                    root_requirement="huggingface-hub",
                    import_names=("huggingface_hub",),
                    estimated_local_size_mb=50,
                    description="Pinned model download client.",
                ),
                DependencyPackage(
                    id="sam-2",
                    title="Meta SAM 2",
                    root_requirement="sam-2",
                    import_names=("sam2",),
                    estimated_local_size_mb=200,
                    default_checked=False,
                    description=(
                        "Official video predictor used for explicit temporal "
                        "mask proposals."
                    ),
                ),
            ),
        ),
        DependencyComponent(
            id="codegen.runtime",
            title="Codegen/OpenHands runtime",
            group="codegen",
            feature_gate="codegen",
            estimated_local_size_mb=380,
            local_path_parts=(
                "deps",
                "venvs",
                "codegen-py312",
                "Scripts",
                "python.exe",
            ),
            required_imports=("litellm", "pydantic", "httpx", "tenacity", "debugpy"),
            license_name="Mixed Python package licenses",
            supported_platforms=("windows", "linux", "macos"),
        ),
    )
    return RuntimeDependencyManifest(tuple(components))
