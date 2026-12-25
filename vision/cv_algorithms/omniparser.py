"""
OmniParser: Algorithm for detecting and describing UI elements.

Uses Microsoft's OmniParser V2 models for:
1. Detection of interactive UI elements (buttons, icons, input fields)
2. Generation of text descriptions for each element

Documentation: https://github.com/microsoft/OmniParser
"""

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any

import numpy as np
from vision.model_artifacts import (
    assert_operator_managed_model_path,
    load_local_transformers_from_pretrained,
)
from vision.model_settings_access import OmniParserRuntimeSettings
from vision.model_paths import contained_model_path
from vision.omniparser.local_florence import LocalFlorenceCode
from vision.omniparser.models_registry import get_model_info
from screph_process.messages import translate

logger = logging.getLogger(__name__)

# Cache for loaded models (avoid reloading)
_icon_detect_cache: dict[tuple, Any] = {}
_icon_caption_cache: dict[tuple, tuple[Any, Any]] = {}
_caption_code: LocalFlorenceCode | None = None
_model_lock = threading.RLock()


@dataclass
class UIElement:
    """Detected UI element."""
    
    bbox: Tuple[int, int, int, int]  # (x1, y1, x2, y2)
    label: str  # Text description
    confidence: float  # Detection confidence (0-1)
    class_id: int  # Class ID
    class_name: str  # Class name (button, icon, input, etc.)
    interactable: bool  # Whether the element is interactive
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to a dictionary (JSON-compatible)."""
        # Convert numpy types to native Python types for JSON
        bbox = tuple(int(x) for x in self.bbox)
        return {
            "bbox": bbox,
            "label": self.label,
            "confidence": float(self.confidence),
            "class_id": int(self.class_id),
            "class_name": self.class_name,
            "interactable": bool(self.interactable),
        }
    
    @property
    def center(self) -> Tuple[int, int]:
        """Element center."""
        x1, y1, x2, y2 = self.bbox
        return ((x1 + x2) // 2, (y1 + y2) // 2)
    
    @property
    def area(self) -> int:
        """Element area in pixels."""
        x1, y1, x2, y2 = self.bbox
        return (x2 - x1) * (y2 - y1)


def _load_icon_detect_model(model_path: str, *, device: str):
    """
    Load the icon_detect detection model.

    Args:
        model_path: Path to the model folder

    Returns:
        Loaded YOLO model
    """
    with _model_lock:
        from ultralytics import YOLO

        trusted_model_file = assert_operator_managed_model_path(
            Path(model_path) / "model.pt",
            allowed_roots=[Path(model_path)],
        )
        stat = trusted_model_file.stat()
        key = (str(trusted_model_file), stat.st_mtime_ns, stat.st_size, device)
        if key in _icon_detect_cache:
            return _icon_detect_cache[key]
        _icon_detect_cache.clear()
        # icon_detect is loaded only from a local operator-managed checkpoint.
        model = YOLO(str(trusted_model_file))
        model.to(device)
        _icon_detect_cache[key] = model
        logger.info("icon_detect model loaded: %s (%s)", trusted_model_file, device)
        return model


def _load_icon_caption_model(model_path: str, *, device: str):
    """
    Load the captioning model (Florence).

    Args:
        model_path: Path to the model folder

    Returns:
        Tuple (model, processor)
    """
    global _caption_code
    with _model_lock:
        from transformers import BartTokenizerFast, CLIPImageProcessor
        import torch
        trusted_model_root = assert_operator_managed_model_path(
            model_path,
            allowed_roots=[Path(model_path)],
        )
        if not trusted_model_root.is_dir():
            raise NotADirectoryError(trusted_model_root)
        files = []
        for filename in get_model_info("icon_caption_v2").required_local_files:
            path = contained_model_path(trusted_model_root, filename)
            if not path.is_file() or path.stat().st_size == 0:
                raise FileNotFoundError(f"Incomplete Florence model: {path}")
            stat = path.stat()
            files.append((filename, stat.st_mtime_ns, stat.st_size))
        key = (str(trusted_model_root), device, tuple(files))
        if key in _icon_caption_cache:
            return _icon_caption_cache[key]
        _icon_caption_cache.clear()
        if _caption_code is not None:
            _caption_code.close()
            _caption_code = None
        code = LocalFlorenceCode(trusted_model_root)
        try:
            image_processor = load_local_transformers_from_pretrained(
                CLIPImageProcessor, trusted_model_root,
            )
            tokenizer = BartTokenizerFast(tokenizer_file=str(trusted_model_root / "tokenizer.json"))
            processor = code.processor_class(image_processor=image_processor, tokenizer=tokenizer)
            config = load_local_transformers_from_pretrained(code.config_class, trusted_model_root)
            model = load_local_transformers_from_pretrained(
                code.model_class, trusted_model_root, config=config,
                torch_dtype=torch.float16 if str(device).startswith("cuda") else torch.float32,
            ).to(device)
        except BaseException:
            code.close()
            raise
        _caption_code = code
        _icon_caption_cache[key] = (model, processor)
        logger.info("icon_caption model loaded on %s", device)
        return model, processor


def _generate_caption(
    image: np.ndarray,
    bbox: Tuple[int, int, int, int],
    model,
    processor,
) -> str:
    """
    Generate a description for a UI element.

    Args:
        image: Source image
        bbox: Element bounding box (x1, y1, x2, y2)
        model: Captioning model
        processor: Model processor

    Returns:
        Text description of the element
    """
    try:
        import torch
        from PIL import Image
        
        # Cut out the element region
        x1, y1, x2, y2 = bbox
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(image.shape[1], x2), min(image.shape[0], y2)
        
        crop = image[y1:y2, x1:x2]
        if crop.size == 0:
            raise ValueError("OmniParser caption crop is empty")
        
        # Convert to PIL Image
        pil_image = Image.fromarray(crop[:, :, ::-1])
        
        # Generate a description
        parameter = next(model.parameters())
        inputs = processor(images=pil_image, text="<CAPTION>", return_tensors="pt").to(
            parameter.device, dtype=parameter.dtype,
        )
        
        with torch.no_grad():
            generated_ids = model.generate(
                **inputs,
                max_new_tokens=50,
                num_beams=3,
            )
        
        caption = processor.decode(generated_ids[0], skip_special_tokens=True)
        return caption.strip()
        
    except Exception as e:
        raise RuntimeError(f"OmniParser caption generation failed: {e}") from e


def run_omniparser(
    roi_img: np.ndarray,
    icon_detect_path: Optional[str] = None,
    icon_caption_path: Optional[str] = None,
    confidence: float = 0.3,
    enable_captioning: bool = True,
    interactable_only: bool = False,
    device: Optional[str] = None,
    settings_manager=None,
) -> List[UIElement]:
    """Detect elements in a BGR image using one serialized local model session."""
    with _model_lock:
        return _run_omniparser(
            roi_img, icon_detect_path, icon_caption_path, confidence,
            enable_captioning, interactable_only, device, settings_manager,
        )


def _run_omniparser(
    roi_img: np.ndarray,
    icon_detect_path: Optional[str],
    icon_caption_path: Optional[str],
    confidence: float,
    enable_captioning: bool,
    interactable_only: bool,
    device: Optional[str],
    settings_manager,
) -> List[UIElement]:
    """
    Run OmniParser on an image.

    Detects UI elements and optionally generates their text descriptions.

    Args:
        roi_img: Input image (BGR numpy array)
        icon_detect_path: Path to the icon_detect model (auto-detected if None)
        icon_caption_path: Path to the icon_caption model (auto-detected if None)
        confidence: Minimum confidence threshold (0-1)
        enable_captioning: Enable description generation
        interactable_only: Return only interactive elements
        device: Inference device ('cuda', 'cpu', None for auto)

    Returns:
        List of UIElement with the detected elements
    """
    runtime_settings = OmniParserRuntimeSettings.load(
        settings_manager, report_missing_backend=False,
    )
    # Auto-detect model paths
    if icon_detect_path is None or (enable_captioning and icon_caption_path is None):
        from vision.omniparser.model_manager import OmniParserModelManager
        from vision.omniparser.models_registry import get_recommended_models

        manager = OmniParserModelManager(models_dir=runtime_settings.models_dir)
        recommended = get_recommended_models()
        
        if icon_detect_path is None:
            icon_detect_path = manager.get_model_path(recommended["icon_detect"])
            
        if icon_caption_path is None and enable_captioning:
            icon_caption_path = manager.get_model_path(recommended["icon_caption"])
    
    # Check that the detection model is present
    if icon_detect_path is None:
        raise RuntimeError(
            translate(
                "VisionMessages",
                "Модель icon_detect не найдена. Загрузите модели через OmniParser Settings.",
            )
        )
    
    # Load the detection model
    if device is None:
        device = "cpu"
        if runtime_settings.gpu_enabled:
            import torch

            device = "cuda" if torch.cuda.is_available() else "cpu"
    detect_model = _load_icon_detect_model(icon_detect_path, device=device)
    
    # Run detection
    results = detect_model.predict(
        roi_img,
        conf=confidence,
        device=device,
        verbose=False,
    )
    
    elements: List[UIElement] = []
    
    if len(results) == 0 or results[0].boxes is None:
        return elements
    
    boxes = results[0].boxes
    
    # Load the captioning model if needed
    caption_model = None
    caption_processor = None
    logger.debug(
        f"Captioning: enable_captioning={enable_captioning}, "
        f"icon_caption_path={icon_caption_path}"
    )
    if enable_captioning:
        if icon_caption_path is None:
            raise RuntimeError("OmniParser captioning is enabled but its model is missing")
        caption_model, caption_processor = _load_icon_caption_model(
            icon_caption_path, device=device,
        )
    
    # Process the results
    for i in range(len(boxes)):
        box = boxes[i]
        
        # Get bbox coordinates (convert to Python int for JSON)
        bbox_np = box.xyxy[0].cpu().numpy().astype(int)
        x1, y1, x2, y2 = int(bbox_np[0]), int(bbox_np[1]), int(bbox_np[2]), int(bbox_np[3])
        height, width = roi_img.shape[:2]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(width, x2), min(height, y2)
        if x2 <= x1 or y2 <= y1:
            continue
        conf = float(box.conf[0].cpu().numpy())
        class_id = int(box.cls[0].cpu().numpy())
        
        # Class name (if available)
        class_name = results[0].names.get(class_id, f"class_{class_id}")
        
        # Determine interactivity (heuristic)
        interactable = class_name.lower() in [
            "button", "icon", "input", "checkbox", "radio",
            "link", "dropdown", "slider", "toggle"
        ]
        
        if interactable_only and not interactable:
            continue
        
        # Generate a description
        label = class_name
        if enable_captioning and caption_model is not None:
            generated_label = _generate_caption(
                roi_img, 
                (x1, y1, x2, y2), 
                caption_model, 
                caption_processor
            )
            logger.debug(
                f"Caption for element {i}: class={class_name} -> label='{generated_label}'"
            )
            label = generated_label
        else:
            logger.debug(
                f"Caption skipped for element {i}: "
                f"enable_captioning={enable_captioning}, caption_model={caption_model is not None}"
            )
        
        element = UIElement(
            bbox=(x1, y1, x2, y2),
            label=label,
            confidence=conf,
            class_id=class_id,
            class_name=class_name,
            interactable=interactable,
        )
        elements.append(element)
    
    # Sort by confidence (descending)
    elements.sort(key=lambda e: e.confidence, reverse=True)
    
    logger.info(f"OmniParser: found {len(elements)} UI elements")
    return elements


def clear_omniparser_cache():
    """Clear the OmniParser model cache to free memory."""
    global _caption_code
    with _model_lock:
        _icon_detect_cache.clear()
        _icon_caption_cache.clear()
        if _caption_code is not None:
            _caption_code.close()
            _caption_code = None

        # Free CUDA memory if available
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except ImportError:
            pass
    
    logger.info("OmniParser cache cleared")


def elements_to_contours(
    elements: List[UIElement],
    image_shape: Tuple[int, int, int],
) -> List[np.ndarray]:
    """
    Convert UIElement to OpenCV contours for the overlay.

    Args:
        elements: List of UIElement
        image_shape: Image dimensions (height, width, channels)

    Returns:
        List of contours (np.ndarray)
    """
    contours = []
    
    for elem in elements:
        x1, y1, x2, y2 = elem.bbox
        
        # Create a rectangular contour
        contour = np.array([
            [[x1, y1]],
            [[x2, y1]],
            [[x2, y2]],
            [[x1, y2]],
        ], dtype=np.int32)
        
        contours.append(contour)
    
    return contours


def elements_to_bboxes(
    elements: List[UIElement],
) -> List[Dict[str, Any]]:
    """
    Convert UIElement to the bounding boxes format.

    Args:
        elements: List of UIElement

    Returns:
        List of dictionaries with bbox and metadata
    """
    return [
        {
            "bbox": elem.bbox,
            "label": elem.label,
            "confidence": elem.confidence,
            "class": elem.class_name,
            "interactable": elem.interactable,
        }
        for elem in elements
    ]
