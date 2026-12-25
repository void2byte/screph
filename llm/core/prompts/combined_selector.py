"""
Combined LLM prompt: algorithm selection + parameter tuning in a single request.

This module replaces two separate requests (algorithm_selector + cv_expert)
with one combined request, which reduces latency and API cost.
"""

import json
from typing import Dict, List, Optional, Any

from .algorithm_selector import (
    ALGORITHM_DESCRIPTIONS,
    get_available_algorithms_for_prompt,
)
from .cv_expert import ALGORITHM_CONTEXTS, get_output_mode_context

# Combined system prompt
COMBINED_SYSTEM_PROMPT = """You are a computer vision (CV) expert. Your task is to analyze an image and:
1. Select the most suitable CV algorithm from the available list
2. Suggest optimal parameters for that algorithm

You will receive:
- An image to analyze
- Image analysis metrics (histogram, colors, edges, noise, etc.)
- List of available algorithms with their descriptions
- Parameter specifications for each algorithm

IMPORTANT: Always respond with a valid JSON object containing:
- "algorithm": string - the algorithm ID (e.g., "Edges", "Color", "Contours")
- "confidence": float 0.0-1.0 - your confidence in this recommendation
- "reasoning": string - brief explanation in Russian
- "params": object - dictionary of parameter names to their suggested values
- "alternatives": array - list of alternative algorithms with their confidence

When the selected algorithm supports visual output selection, explicitly include
"output_mode" in params. Prefer an array with one or more of:
- "binary" for a crisp mask
- "grayscale" for intensity/detail preservation
- "cutout" for isolated foreground cutouts

Consider:
- Image characteristics (contrast, colors, edges, noise, lighting)
- Algorithm strengths and limitations
- Parameter ranges and their effects

Be conservative with confidence scores. Use 0.9+ only when very certain.

Example response:
{
  "algorithm": "Edges",
  "confidence": 0.85,
  "reasoning": "Изображение имеет чёткие контуры и высокий контраст, оптимально для детекции краёв",
  "params": {
    "threshold1": 50,
    "threshold2": 150,
    "blur": 3,
    "output_mode": ["cutout"]
  },
  "alternatives": [
    {"algorithm": "Contours", "confidence": 0.7, "reasoning": "Также подходит для выделения контуров"}
  ]
}"""


def get_combined_system_prompt(*, settings_manager=None) -> str:
    """Returns the combined system prompt."""
    try:
        from .cv_prompts_config import load_custom_prompt

        prompt = load_custom_prompt("combined", settings_manager=settings_manager)
        if prompt:
            return prompt
    except Exception:
        pass
    return COMBINED_SYSTEM_PROMPT


def build_combined_prompt(
    analysis_dict: Dict[str, Any], user_goal: Optional[str] = None
) -> str:
    """
    Builds the combined user prompt for choosing the algorithm and parameters.

    Args:
        analysis_dict: Image analysis result (ImageAnalysis.to_dict())
        user_goal: Optional text description of the user's goal

    Returns:
        The assembled prompt for the LLM
    """
    prompt_parts = ["=== Available Algorithms and Their Parameters ===", ""]

    # Add the algorithms with their parameters
    for algo in get_available_algorithms_for_prompt():
        algo_id = algo["id"]
        prompt_parts.append(f"**{algo_id}** ({algo['name']})")
        prompt_parts.append(f"  Description: {algo['description']}")
        prompt_parts.append(f"  Best for: {algo['best_for']}")
        prompt_parts.append(f"  Avoid when: {algo['avoid_when']}")

        # Add the parameters from cv_expert
        if algo_id in ALGORITHM_CONTEXTS:
            context = ALGORITHM_CONTEXTS[algo_id]
            # Extract only the parameters section
            if "Parameters to suggest:" in context:
                params_section = context.split("Parameters to suggest:")[1]
                if "Consider:" in params_section:
                    params_section = params_section.split("Consider:")[0]
                prompt_parts.append(f"  Parameters:{params_section.strip()}")
        output_context = get_output_mode_context(algo_id)
        if output_context:
            for line in output_context.splitlines():
                cleaned = line.strip()
                if cleaned:
                    prompt_parts.append(f"  {cleaned}")
        prompt_parts.append("")

    prompt_parts.extend(
        [
            "=== Image Analysis ===",
            json.dumps(analysis_dict, indent=2, ensure_ascii=False),
            "",
        ]
    )

    if user_goal:
        prompt_parts.extend(["=== User Goal ===", user_goal, ""])

    prompt_parts.extend(
        [
            "Based on the image analysis, select the best algorithm AND suggest optimal parameters for it.",
            "Respond with JSON only.",
        ]
    )

    return "\n".join(prompt_parts)


def parse_combined_response(response_text: str) -> Dict[str, Any]:
    """
    Parses the LLM response with the combined result.

    Args:
        response_text: Response text from the LLM

    Returns:
        Dictionary with fields: algorithm, confidence, reasoning, params, alternatives
    """
    # Remove the markdown wrapper if present
    text = response_text.strip()
    if text.startswith("```json"):
        text = text[7:]
    if text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()

    try:
        result = json.loads(text)
    except json.JSONDecodeError as e:
        # Try to find JSON in the text
        import re

        json_match = re.search(r"\{[\s\S]*\}", text)
        if json_match:
            try:
                result = json.loads(json_match.group())
            except json.JSONDecodeError:
                raise ValueError(f"Failed to parse LLM response as JSON: {e}")
        else:
            raise ValueError(f"No valid JSON found in LLM response: {e}")

    # Validation of required fields
    required = ["algorithm", "confidence", "params"]
    missing = [f for f in required if f not in result]
    if missing:
        raise ValueError(f"Missing required fields in LLM response: {missing}")

    # Normalization
    return {
        "algorithm": str(result["algorithm"]),
        "confidence": float(result.get("confidence", 0.5)),
        "reasoning": str(result.get("reasoning", "")),
        "params": dict(result.get("params", {})),
        "alternatives": list(result.get("alternatives", [])),
    }
