from .normalization import normalize_ocr_params


def apply_text_ocr_params(panel, params: dict):
    params = normalize_ocr_params(params)

    if "ocr_conf_min" in params and hasattr(panel, "ocr_conf_min"):
        panel.ocr_conf_min.setValue(int(params["ocr_conf_min"]))
    if "ocr_psm" in params and hasattr(panel, "ocr_psm"):
        panel.ocr_psm.setValue(int(params["ocr_psm"]))
    if "ocr_oem" in params and hasattr(panel, "ocr_oem"):
        panel.ocr_oem.setValue(int(params["ocr_oem"]))
    if "ocr_scale" in params and hasattr(panel, "ocr_scale"):
        panel.ocr_scale.setValue(int(params["ocr_scale"]))
    if "ocr_dpi" in params and hasattr(panel, "ocr_dpi"):
        panel.ocr_dpi.setValue(int(params["ocr_dpi"]))
    if "ocr_invert" in params and hasattr(panel, "ocr_invert"):
        panel.ocr_invert.setChecked(bool(params["ocr_invert"]))
    if "ocr_preprocess" in params and hasattr(panel, "ocr_preprocess"):
        value = params["ocr_preprocess"]
        idx = panel.ocr_preprocess.findData(value)
        if idx < 0:
            try:
                idx = panel.ocr_preprocess.findText(str(value))
            except Exception:
                idx = -1
        if idx >= 0:
            panel.ocr_preprocess.setCurrentIndex(idx)
