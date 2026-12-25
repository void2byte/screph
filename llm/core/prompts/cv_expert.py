"""
Prompt system for the LLM CV expert.

Contains system prompts and contexts for the various CV algorithms.
"""

# System prompt for the CV expert
SYSTEM_PROMPT = """You are a computer vision expert. Your task is to analyze images and suggest optimal parameters for CV algorithms.

You will receive:
1. An image to analyze
2. The algorithm to configure
3. Current image analysis metrics
4. (Optional) Heuristic suggestions to refine

IMPORTANT: Always respond with a valid JSON object containing:
- "params": dictionary of parameter names to values
- "confidence": float 0.0-1.0 indicating your confidence
- "explanation": brief explanation of your reasoning (in Russian)

When the algorithm supports visual output selection, explicitly include
"output_mode" in params. Prefer an array with one or more of:
- "binary" for a crisp mask
- "grayscale" for intensity/detail preservation
- "cutout" for isolated foreground cutouts

Be conservative with confidence scores. Only use 0.9+ when very certain."""


# Contexts for specific algorithms
ALGORITHM_CONTEXTS = {
    "Edges": """
Algorithm: Canny Edge Detection
Parameters to suggest:
- threshold1 (int, 0-255): Lower threshold for hysteresis
- threshold2 (int, 0-255): Upper threshold for hysteresis  
- blur (int, 1-15, odd): Gaussian blur kernel size

Consider:
- For high contrast images: use Otsu-based thresholds
- For low light: lower thresholds
- For noisy images: higher blur and thresholds
""",
    "Color": """
Algorithm: HSV Color Range Filtering
Parameters to suggest:
- h_min, h_max (int, 0-179): Hue range
- s_min, s_max (int, 0-255): Saturation range
- v_min, v_max (int, 0-255): Value range

Consider:
- Identify dominant colors in the image
- Account for lighting conditions
- Use wider ranges for natural scenes
""",
    "Color-KMeans": """
Algorithm: K-Means Color Clustering
Parameters to suggest:
- k (int, 2-16): Number of color clusters
- space (str, RGB/HSV/LAB): Color space for clustering
- pick (str, center/largest): Which cluster to keep

Consider:
- More colors for complex images (6-12)
- Fewer for simple icons/UI (2-4)
- Prefer HSV/LAB when lighting varies
- Use pick=center for central UI objects, pick=largest for dominant regions
""",
    "Seg-GrabCut": """
Algorithm: GrabCut Segmentation
Parameters to suggest:
- iterations (int, 1-10): Number of GrabCut iterations
- rect_margin_pct (float, 1.0-35.0): Initial rectangle margin as percent of ROI size

Consider:
- More iterations for complex boundaries (5-10)
- Fewer iterations for simple foreground/background (2-3)
- Smaller rect_margin_pct for tight objects, larger for uncertain foreground
""",
    "Seg-Watershed": """
Algorithm: Watershed Segmentation
Parameters to suggest:
- blur_k (int, 1-15, odd): Pre-processing blur kernel size
- opening_iterations (int, 0-5): Morphological opening iterations
- background_iterations (int, 0-5): Dilation/background expansion iterations
- foreground_ratio (float, 0.1-0.9): Distance-transform threshold ratio
- invert (bool): Invert image before watershed

Consider:
- Higher blur for noisy images
- More opening/background iterations for noisy masks
- Lower foreground_ratio for thin objects, higher for compact objects
""",
    "Hough-Lines": """
Algorithm: Hough Line Detection
Parameters to suggest:
- min_line_length (int, 10-200): Minimum line length in pixels
- max_line_gap (int, 0-50): Maximum gap between line segments

Consider:
- Higher min_line_length for longer lines only (50-100)
- Lower min_line_length for short line segments (10-30)
- Larger max_line_gap to connect broken lines
""",
    "Hough-Circles": """
Algorithm: Hough Circle Detection
Parameters to suggest:
- dp (float, 1.0-3.0): Inverse accumulator resolution ratio
- min_dist (int, 10-100): Minimum distance between circle centers
- param1 (int, 1-255): High threshold for internal Canny edge detector
- param2 (int, 1-255): Accumulator threshold for circle centers
- min_radius (int, 0-200): Minimum circle radius
- max_radius (int, 0-400): Maximum circle radius

Consider:
- Lower dp (1.0-1.5) for more accurate detection
- Adjust min_dist based on expected circle spacing
- Raise param2 to reduce false positives
""",
    "Contours": """
Algorithm: Contour Detection
Parameters to suggest:
- threshold1 (int, 0-255): Lower Canny threshold
- threshold2 (int, 0-255): Upper Canny threshold
- blur (int, 1-15, odd): Pre-processing blur kernel size
- contour_area_min (int, 0-10000): Minimum contour area filter
- contour_circ_min (float, 0.0-1.0): Minimum circularity filter

Consider:
- Higher thresholds for high-contrast images
- Use contour_area_min to filter out noise
- contour_circ_min close to 1.0 filters for circular shapes
""",
    "Connected-Components": """
Algorithm: Connected Components Analysis
Parameters to suggest:
- thresh_method (str, otsu/adaptive): Thresholding strategy before labeling
- area_min (int, 10-1000): Minimum component area
- area_max (int, 1000-1000000): Maximum component area

Consider:
- Use adaptive thresholding for uneven lighting
- Use area_min to filter out noise (small components)
- Use area_max to filter out background (large components)
""",
    "MSER": """
Algorithm: MSER (Maximally Stable Extremal Regions)
Parameters to suggest:
- delta (int, 1-10): Stability threshold
- min_area (int, 10-200): Minimum region area
- max_area (int, 5000-50000): Maximum region area
- max_variation (float, 0.05-1.0): Maximum allowed region variation

Consider:
- Lower delta (1-3) for more regions
- Higher delta (5-10) for more stable regions only
- Adjust area based on expected object sizes
""",
    "Text / OCR": """
Algorithm: Optical Character Recognition (Tesseract)
Parameters to suggest:
- language (str, REQUIRED): Tesseract language code(s) like "eng", "rus", "eng+rus", or "auto" for OSD/script-based auto detection
- ocr_psm (int, 0-13): Page Segmentation Mode
- ocr_oem (int, 0-3): OCR Engine Mode
- ocr_preprocess (str, one of: "none", "otsu", "adaptive"): Preprocessing mode
- ocr_invert (bool): Invert image before preprocessing (light text on dark background)
- ocr_scale (int, 1-4): Upscale factor for small text
- ocr_conf_min (int, 0-100): Minimum confidence to keep words
- ocr_dpi (int, 70-600): user_defined_dpi for Tesseract

Use cases:
- Screenshots with text (UI elements, labels, buttons)
- Documents and forms
- Images with visible text overlays
- License plates, signs, banners

Consider:
- Always include language in params for Text / OCR; do not omit it
- For single-line UI labels: prefer ocr_psm=7
- For blocks/paragraphs: prefer ocr_psm=6
- For sparse scattered text: prefer ocr_psm=11
- Prefer black text on white background: set ocr_invert accordingly
- For low contrast/noisy images: prefer ocr_preprocess="adaptive" and higher ocr_scale
- Use ocr_conf_min around 35-55 depending on noise (lower keeps more words, higher reduces garbage)
- Best results with high contrast, clear fonts, minimal rotation
- May struggle with handwriting, artistic fonts, or heavy distortion

Note: Returns recognized text with bounding boxes and confidence scores.
No mask/contour output - results are structured text data.
""",
    "_PreprocessGrayscale": """
Algorithm: Grayscale preprocessing
Parameters to suggest:
- keep_channels (bool): true keeps BGR-like 3-channel grayscale for downstream CV methods

Consider:
- Prefer keep_channels=true for pipelines unless the next step explicitly expects one-channel image data
- Use grayscale before edge/contour/OCR methods when color is not informative
""",
    "_PreprocessBrightnessContrast": """
Algorithm: Brightness / Contrast preprocessing
Parameters to suggest:
- alpha (float, 0.1-3.0): linear contrast multiplier
- beta (int, -100-100): brightness offset in pixel values

Consider:
- Low light: increase beta moderately and alpha slightly
- Low contrast: increase alpha, avoid clipping highlights
- Overexposed images: reduce beta or alpha
""",
    "_PreprocessGamma": """
Algorithm: Gamma correction preprocessing
Parameters to suggest:
- gamma (float, 0.2-3.0): below 1 brightens midtones, above 1 darkens midtones

Consider:
- Use gamma below 1 for dark screenshots or shadowed text
- Use gamma above 1 for washed-out bright images
- Keep gamma near 1 when contrast/brightness is already acceptable
""",
    "_PreprocessGaussianBlur": """
Algorithm: Gaussian Blur preprocessing
Parameters to suggest:
- kernel (int, 1-31, odd): blur kernel size
- sigma (float, 0.0-10.0): Gaussian sigma, 0 lets OpenCV infer it

Consider:
- Use 3-5 for mild noise before threshold/edge detection
- Use kernel=1 to effectively disable blur when fine UI/text edges matter
- Avoid large kernels before OCR or small-object detection
""",
    "_PreprocessMedianBlur": """
Algorithm: Median Blur preprocessing
Parameters to suggest:
- kernel (int, 1-15, odd): median filter kernel size

Consider:
- Use 3-5 for salt-and-pepper or speckle noise
- Prefer smaller kernels for text and thin UI strokes
""",
    "_PreprocessClahe": """
Algorithm: CLAHE local contrast preprocessing
Parameters to suggest:
- color_mode (str, lab_l/gray): apply on Lab luminance or grayscale
- clip_limit (float, 0.5-6.0): local contrast amplification limit
- tile_grid (int, 2-16): CLAHE tile grid per axis

Consider:
- Use lab_l for color screenshots to preserve hue
- Use higher clip_limit for low-contrast text/details
- Reduce clip_limit or increase tile_grid when noise is visible
""",
    "_PreprocessResize": """
Algorithm: Resize / Scale preprocessing
Parameters to suggest:
- mode (str, scale/fit_width/fit_height/fit_box/exact): resize strategy
- scale (float, 0.1-8.0): scale factor for scale mode
- width (int, 0-8192): target width, 0 means automatic
- height (int, 0-8192): target height, 0 means automatic
- interpolation (str, area_or_cubic/nearest/linear/area/cubic/lanczos): interpolation mode

Consider:
- Upscale small text/UI elements 2x-3x before OCR
- Use area when shrinking, cubic/lanczos when enlarging
- Preserve aspect ratio unless the user explicitly asks for exact dimensions
""",
    "_PreprocessCropPad": """
Algorithm: Crop / Pad preprocessing
Parameters to suggest:
- left, top, right, bottom (int, -4096-4096): positive crops inward, negative pads outward
- pad_mode (str, constant/replicate/reflect/reflect_101): border extrapolation mode
- pad_value (int, 0-255): fill value for constant padding

Consider:
- Crop only when visible borders, margins, or irrelevant UI chrome hurt downstream detection
- Pad when rotation/deskew or context-sensitive methods need margin
- Use replicate/reflect for natural images and constant for document/OCR backgrounds
""",
    "_PreprocessRotate": """
Algorithm: Manual Rotate preprocessing
Parameters to suggest:
- angle (float, -180.0-180.0): rotation angle in degrees
- expand_canvas (bool): grow canvas so corners are not clipped
- interpolation (str, nearest/linear/cubic/lanczos): warp interpolation
- border_mode (str, constant/replicate/reflect/reflect_101): border extrapolation mode
- border_value (int, 0-255): fill value for constant borders

Consider:
- Use only when the desired angle is visually clear or specified in the user goal
- Keep expand_canvas=true for documents/UI unless a fixed crop is intended
- Prefer Deskew for small text/document tilt correction
""",
    "_PreprocessDeskew": """
Algorithm: Deskew / Straighten preprocessing
Parameters to suggest:
- algorithm (str, projection_profile/hough_lines): skew detector
- max_angle (float, 0.5-45.0): maximum searched correction angle
- precision (str, fast/balanced/precise): projection-profile search precision
- foreground_mode (str, auto/dark_on_light/light_on_dark): text/object polarity
- min_confidence (float, 1.0-5.0): minimum confidence to apply correction
- min_angle_to_apply (float, 0.0-5.0): skip tiny corrections
- expand_canvas (bool): grow output canvas
- interpolation (str, nearest/linear/cubic/lanczos): warp interpolation
- border_mode (str, constant/replicate/reflect/reflect_101): border extrapolation
- border_value (int, 0-255): fill value for constant borders

Consider:
- projection_profile is safer for OCR and documents
- hough_lines can work better for UI/table/grid screenshots
- Keep max_angle modest for screenshots unless the image is visibly rotated
""",
}

OUTPUT_MODE_CONTEXT = """
Output selection:
- output_mode (array of strings, choose one or more of: "binary", "grayscale", "cutout")

Choose the output representation that best matches the image and extraction goal:
- use "binary" when a clean mask is most useful
- use "grayscale" when grayscale structure/detail matters
- use "cutout" when the foreground object should be isolated
- you may return multiple output modes if several representations are useful
"""


# Prompt capabilities are part of the LLM contract.  Keep them explicit here
# instead of reaching upward into the desktop CV registry from ``llm.core``.
OUTPUT_MODE_ALGORITHMS = frozenset(
    {
        "AdaptiveThreshold",
        "Before-After-Diff",
        "Color",
        "Color-KMeans",
        "Connected-Components",
        "Contours",
        "Edges",
        "Feature-Match",
        "Hough-Circles",
        "Hough-Lines",
        "Line-Rect-Layout",
        "MSER",
        "OmniParser",
        "Point-Region-Grow",
        "SAM-Efficient",
        "SAM-Fast",
        "SAM-Mobile",
        "Seg-GrabCut",
        "Seg-Superpixels",
        "Seg-Watershed",
        "Seg-YOLO",
        "Shape-Analyze",
        "Target-Track-KLT",
        "Template-Match",
        "Text / OCR",
        "UI-Layout-Local",
        "_ExtractContours",
        "_InvertMask",
        "_Morph",
    }
)


def _algorithm_supports_output_mode(algorithm: str) -> bool:
    return str(algorithm or "").strip() in OUTPUT_MODE_ALGORITHMS


def get_output_mode_context(algorithm: str) -> str:
    return (
        OUTPUT_MODE_CONTEXT.strip()
        if _algorithm_supports_output_mode(algorithm)
        else ""
    )


def get_system_prompt(*, settings_manager=None) -> str:
    """Returns the system prompt."""
    try:
        from .cv_prompts_config import load_custom_prompt

        prompt = load_custom_prompt("system", settings_manager=settings_manager)
        if prompt:
            return prompt
    except Exception:
        pass
    return SYSTEM_PROMPT


def get_algorithm_context(algorithm: str) -> str:
    """Returns the context for an algorithm."""
    context = ALGORITHM_CONTEXTS.get(
        algorithm, f"Algorithm: {algorithm}\nProvide appropriate parameters."
    )
    output_context = get_output_mode_context(algorithm)
    if output_context:
        return f"{context.rstrip()}\n\n{output_context}"
    return context


def build_user_prompt(
    algorithm: str,
    analysis_dict: dict,
    heuristic_result: dict = None,
    user_goal: str | None = None,
) -> str:
    """
    Builds the user prompt for the LLM.

    Args:
        algorithm: Algorithm name
        analysis_dict: Dictionary with image analysis results
        heuristic_result: Optional heuristic result
        user_goal: Additional user goal for the current run

    Returns:
        The assembled prompt
    """
    import json

    prompt_parts = [
        get_algorithm_context(algorithm),
        "",
        "Image Analysis:",
        json.dumps(analysis_dict, indent=2, ensure_ascii=False),
    ]

    if heuristic_result:
        prompt_parts.extend(
            [
                "",
                "Heuristic Suggestion (for reference):",
                json.dumps(heuristic_result, indent=2, ensure_ascii=False),
                "",
                "Review and improve the heuristic suggestion based on the image.",
            ]
        )
    else:
        prompt_parts.extend(
            ["", "Suggest optimal parameters based on the image analysis."]
        )

    if user_goal:
        prompt_parts.extend(["", "User Goal:", str(user_goal).strip()])

    prompt_parts.extend(["", "Respond with a JSON object only."])

    return "\n".join(prompt_parts)
