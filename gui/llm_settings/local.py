"""Local LLM provider settings for the GUI."""

from __future__ import annotations


TITLE = "Local"
STATIC_MODELS: list[tuple[str, str]] = []

OLLAMA_VISION_MODELS = [
    {"name": "llava", "size_gb": 4.7, "description": "LLaVA 7B - хороший баланс"},
    {"name": "llava:13b", "size_gb": 8.0, "description": "LLaVA 13B - выше качество"},
    {"name": "bakllava", "size_gb": 4.7, "description": "BakLLaVA - улучшенная версия"},
    {"name": "moondream", "size_gb": 1.8, "description": "Moondream - легкая модель"},
    {"name": "minicpm-v", "size_gb": 5.5, "description": "MiniCPM-V - компактная"},
]
