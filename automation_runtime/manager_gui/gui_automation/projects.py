import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple, Optional, Union, Dict, Any

from utils.app_paths import get_runtime_file

from .core import GuiBotController


@dataclass
class GuiElement:
    id: str
    display_id: str
    bounding_box: Dict[str, Any]
    description: str
    image_path: Optional[str]

    @property
    def area(self) -> Tuple[int, int, int, int]:
        bb = self.bounding_box
        return bb["x1"], bb["y1"], bb["width"], bb["height"]

    @property
    def center(self) -> Tuple[int, int]:
        bb = self.bounding_box
        return bb["x1"] + bb["width"] // 2, bb["y1"] + bb["height"] // 2


def get_am_parameters(
    default_threshold: float = 0.6,
    default_timeout: float = 30.0,
    default_interval: float = 0.5,
) -> Tuple[float, float, float]:
    threshold = float(os.getenv("AM_THRESHOLD", str(default_threshold)))
    timeout = float(os.getenv("AM_TIMEOUT", str(default_timeout)))
    interval = float(os.getenv("AM_INTERVAL", str(default_interval)))
    return threshold, timeout, interval


def _resolve_threshold(override: Optional[float]) -> float:
    if override is not None:
        return override
    env_threshold = os.environ.get("AM_THRESHOLD") or os.environ.get(
        "AUTOPILOT_THRESHOLD"
    )
    if env_threshold:
        try:
            return float(env_threshold)
        except ValueError:
            pass
    return 0.6


def _find_project_json(path_or_name: Union[str, Path]) -> Path:
    """
    Пытается найти JSON-файл проекта.
    1. Если передан существующий путь — возвращает его.
    2. Если передан просто "имя_проекта", ищет в ScrephData/automation_runtime/project/имя_проекта/имя_проекта.json
    3. Если файл не найден, выбрасывает FileNotFoundError с подробностями.
    """
    p = Path(path_or_name)
    if p.exists() and p.is_file():
        return p

    project_root = get_runtime_file("automation_runtime", "project")

    project_json = project_root / str(path_or_name) / f"{path_or_name}.json"
    if project_json.exists():
        return project_json

    rel_project_json = project_root / p
    if rel_project_json.exists():
        return rel_project_json

    raise FileNotFoundError(
        f"Не удалось найти JSON-файл проекта для '{path_or_name}'.\n"
        f"Проверены пути:\n"
        f" - {p.absolute()}\n"
        f" - {project_json.absolute()}\n"
        f" - {rel_project_json.absolute()}"
    )

def load_project(
    json_path: Union[str, Path],
    threshold: Optional[float] = None,
) -> Tuple[GuiBotController, List[GuiElement]]:
    json_path = _find_project_json(json_path)
    data = json.loads(json_path.read_text(encoding="utf-8"))
    elements: List[GuiElement] = []
    for el in data["gui_elements"]:
        image_path = None
        if el.get("image_series"):
            image_path = el["image_series"][0].get("image_path")
        elements.append(
            GuiElement(
                id=el["id"],
                display_id=el["display_id"],
                bounding_box=el["bounding_box"],
                description=el.get("description_human", ""),
                image_path=image_path,
            )
        )
    value = _resolve_threshold(threshold)
    templates_dir = json_path.parent
    template_config = {
        "templates_dir": str(templates_dir),
        "threshold": value,
    }
    controller = GuiBotController(template_config=template_config)
    for element in elements:
        if element.image_path:
            full_path = templates_dir / element.image_path
            controller._template_recognizer.add_template(element.id, str(full_path))
    
    # РЈСЃС‚Р°РЅР°РІР»РёРІР°РµРј СЃРѕР·РґР°РЅРЅС‹Р№ РєРѕРЅС‚СЂРѕР»Р»РµСЂ РєР°Рє default РґР»СЏ С„СѓРЅРєС†РёР№ РІСЂРѕРґРµ wait_for_image_on_screen
    from .core import set_default_controller
    set_default_controller(controller)
    
    return controller, elements


def validate_project(
    json_path: Union[str, Path],
) -> Tuple[bool, List[str]]:
    """
    РџСЂРѕРІРµСЂСЏРµС‚ РєРѕСЂСЂРµРєС‚РЅРѕСЃС‚СЊ СЃС‚СЂСѓРєС‚СѓСЂС‹ РїСЂРѕРµРєС‚Р° Рё РЅР°Р»РёС‡РёРµ РІСЃРµС… С€Р°Р±Р»РѕРЅРѕРІ.
    
    Args:
        json_path: РџСѓС‚СЊ Рє JSON-С„Р°Р№Р»Сѓ РїСЂРѕРµРєС‚Р°
    
    Returns:
        РљРѕСЂС‚РµР¶ (is_valid, errors):
        - is_valid: True РµСЃР»Рё РїСЂРѕРµРєС‚ РІР°Р»РёРґРµРЅ
        - errors: РЎРїРёСЃРѕРє РѕС€РёР±РѕРє/РїСЂРµРґСѓРїСЂРµР¶РґРµРЅРёР№
    """
    errors: List[str] = []
    
    try:
        json_path = _find_project_json(json_path)
    except FileNotFoundError as e:
        return False, [str(e)]
    
    # Р§РёС‚Р°РµРј JSON
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        return False, [f"РћС€РёР±РєР° РїР°СЂСЃРёРЅРіР° JSON: {e}"]
    except Exception as e:
        return False, [f"РћС€РёР±РєР° С‡С‚РµРЅРёСЏ С„Р°Р№Р»Р°: {e}"]
    
    # РџСЂРѕРІРµСЂСЏРµРј СЃС‚СЂСѓРєС‚СѓСЂСѓ
    if "gui_elements" not in data:
        errors.append("РћС‚СЃСѓС‚СЃС‚РІСѓРµС‚ РѕР±СЏР·Р°С‚РµР»СЊРЅС‹Р№ РєР»СЋС‡ 'gui_elements'")
        return False, errors
    
    if not isinstance(data["gui_elements"], list):
        errors.append("'gui_elements' РґРѕР»Р¶РµРЅ Р±С‹С‚СЊ СЃРїРёСЃРєРѕРј")
        return False, errors
    
    templates_dir = json_path.parent
    
    # РџСЂРѕРІРµСЂСЏРµРј РєР°Р¶РґС‹Р№ СЌР»РµРјРµРЅС‚
    for i, el in enumerate(data["gui_elements"]):
        el_id = el.get("id", f"element_{i}")
        
        # РџСЂРѕРІРµСЂСЏРµРј РѕР±СЏР·Р°С‚РµР»СЊРЅС‹Рµ РїРѕР»СЏ
        if "id" not in el:
            errors.append(f"Р­Р»РµРјРµРЅС‚ {i}: РѕС‚СЃСѓС‚СЃС‚РІСѓРµС‚ 'id'")
        
        if "display_id" not in el:
            errors.append(f"Р­Р»РµРјРµРЅС‚ '{el_id}': РѕС‚СЃСѓС‚СЃС‚РІСѓРµС‚ 'display_id'")
        
        if "bounding_box" not in el:
            errors.append(f"Р­Р»РµРјРµРЅС‚ '{el_id}': РѕС‚СЃСѓС‚СЃС‚РІСѓРµС‚ 'bounding_box'")
        else:
            bb = el["bounding_box"]
            for key in ["x1", "y1", "width", "height"]:
                if key not in bb:
                    errors.append(f"Р­Р»РµРјРµРЅС‚ '{el_id}': РІ bounding_box РѕС‚СЃСѓС‚СЃС‚РІСѓРµС‚ '{key}'")
        
        # РџСЂРѕРІРµСЂСЏРµРј С€Р°Р±Р»РѕРЅС‹
        if el.get("image_series"):
            for j, img in enumerate(el["image_series"]):
                if "image_path" in img:
                    image_path = templates_dir / img["image_path"]
                    if not image_path.exists():
                        errors.append(
                            f"Р­Р»РµРјРµРЅС‚ '{el_id}': С€Р°Р±Р»РѕРЅ РЅРµ РЅР°Р№РґРµРЅ: {img['image_path']}"
                        )
    
    is_valid = len(errors) == 0
    return is_valid, errors

