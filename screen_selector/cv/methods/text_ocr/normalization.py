def normalize_bool(value):
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return bool(value)
    s = str(value).strip().lower()
    if s in ("true", "1", "yes", "y", "on", "да"):
        return True
    if s in ("false", "0", "no", "n", "off", "нет"):
        return False
    return None


def normalize_int(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    try:
        if isinstance(value, str):
            value = value.strip()
        return int(float(value))
    except Exception:
        return None


def normalize_ocr_preprocess(value):
    if value is None:
        return None
    s = str(value).strip().lower()
    aliases = {
        "none": "none",
        "off": "none",
        "no": "none",
        "false": "none",
        "raw": "none",
        "otsu": "otsu",
        "otsu_threshold": "otsu",
        "otsu-threshold": "otsu",
        "binary_otsu": "otsu",
        "adaptive": "adaptive",
        "adaptivethreshold": "adaptive",
        "adaptive_threshold": "adaptive",
        "adaptive-threshold": "adaptive",
        "gaussian_adaptive": "adaptive",
    }
    return aliases.get(s, s)


def normalize_ocr_language(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return ""
    return text.replace(",", "+")


def normalize_ocr_params(params: dict) -> dict:
    if not isinstance(params, dict):
        return {}

    key_map = {
        "psm": "ocr_psm",
        "page_segmentation_mode": "ocr_psm",
        "tesseract_psm": "ocr_psm",
        "oem": "ocr_oem",
        "engine_mode": "ocr_oem",
        "tesseract_oem": "ocr_oem",
        "preprocess": "ocr_preprocess",
        "preprocessing": "ocr_preprocess",
        "binarization": "ocr_preprocess",
        "thresholding": "ocr_preprocess",
        "invert": "ocr_invert",
        "inverted": "ocr_invert",
        "white_on_black": "ocr_invert",
        "black_on_white": "ocr_invert",
        "scale": "ocr_scale",
        "upscale": "ocr_scale",
        "resize_factor": "ocr_scale",
        "conf_min": "ocr_conf_min",
        "min_conf": "ocr_conf_min",
        "min_confidence": "ocr_conf_min",
        "confidence_threshold": "ocr_conf_min",
        "dpi": "ocr_dpi",
        "user_defined_dpi": "ocr_dpi",
        "language": "ocr_language",
        "lang": "ocr_language",
        "langs": "ocr_language",
        "ocr_lang": "ocr_language",
        "tesseract_lang": "ocr_language",
    }

    out = dict(params)
    for k, v in list(out.items()):
        if not isinstance(k, str):
            continue
        nk = key_map.get(k.strip().lower())
        if nk and nk not in out:
            out[nk] = v

    if "ocr_psm" in out:
        v = normalize_int(out.get("ocr_psm"))
        if v is not None:
            out["ocr_psm"] = max(0, min(13, v))
    if "ocr_oem" in out:
        v = normalize_int(out.get("ocr_oem"))
        if v is not None:
            out["ocr_oem"] = max(0, min(3, v))
    if "ocr_scale" in out:
        v = normalize_int(out.get("ocr_scale"))
        if v is not None:
            out["ocr_scale"] = max(1, min(4, v))
    if "ocr_conf_min" in out:
        v = normalize_int(out.get("ocr_conf_min"))
        if v is not None:
            out["ocr_conf_min"] = max(0, min(100, v))
    if "ocr_dpi" in out:
        v = normalize_int(out.get("ocr_dpi"))
        if v is not None:
            out["ocr_dpi"] = max(70, min(600, v))
    if "ocr_invert" in out:
        b = normalize_bool(out.get("ocr_invert"))
        if b is None:
            s = str(out.get("ocr_invert")).strip().lower()
            if s == "black_on_white":
                b = False
            elif s == "white_on_black":
                b = True
        if b is not None:
            out["ocr_invert"] = b
    if "ocr_preprocess" in out:
        out["ocr_preprocess"] = normalize_ocr_preprocess(out.get("ocr_preprocess"))
    if "ocr_language" in out:
        normalized_language = normalize_ocr_language(out.get("ocr_language"))
        if normalized_language is not None:
            out["ocr_language"] = normalized_language

    return out
