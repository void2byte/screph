from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from typing import Any, Optional

from .contracts import LLMInvokeRequest, LLMInvokeResponse, LLMTextRequest
from .runtime import CoreLLMSettings, generate_text_response


def _image_to_b64_jpeg(image_path: str, max_size: int = 1024, quality: int = 85) -> str:
    from PIL import Image

    img = Image.open(image_path).convert("RGB")
    img.thumbnail((max_size, max_size))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def _extract_text_from_openai_response(resp: Any) -> str:
    try:
        msg = resp.choices[0].message
    except Exception:
        return ""
    content = getattr(msg, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
            else:
                text = getattr(item, "text", None)
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(p for p in parts if p).strip()
    return ""


def _extract_tool_or_function_payload(resp: Any) -> str:
    try:
        msg = resp.choices[0].message
    except Exception:
        return ""

    tool_calls = getattr(msg, "tool_calls", None) or None
    if tool_calls:
        try:
            call0 = tool_calls[0]
        except Exception:
            call0 = None
        if call0 is not None:
            fn = getattr(call0, "function", None) or {}
            name = (
                getattr(fn, "name", None)
                or (fn.get("name") if isinstance(fn, dict) else None)
                or ""
            )
            args_raw = (
                getattr(fn, "arguments", None)
                or (fn.get("arguments") if isinstance(fn, dict) else None)
                or ""
            )
            args_obj: Any = {}
            if isinstance(args_raw, str):
                try:
                    args_obj = json.loads(args_raw)
                except Exception:
                    args_obj = {}
            elif isinstance(args_raw, dict):
                args_obj = args_raw
            return json.dumps({"type": "tool", "name": str(name), "args": args_obj}, ensure_ascii=False)

    function_call = getattr(msg, "function_call", None) or None
    if function_call:
        name = getattr(function_call, "name", None) or ""
        args_raw = getattr(function_call, "arguments", None) or ""
        args_obj: Any = {}
        if isinstance(args_raw, str):
            try:
                args_obj = json.loads(args_raw)
            except Exception:
                args_obj = {}
        elif isinstance(args_raw, dict):
            args_obj = args_raw
        return json.dumps({"type": "tool", "name": str(name), "args": args_obj}, ensure_ascii=False)
    return ""


def invoke_llm(request: LLMInvokeRequest) -> LLMInvokeResponse:
    provider = str(request.provider or "").strip().lower()
    model = str(request.model or "").strip()
    system_prompt = str(request.system_prompt or "").strip()
    user_prompt = str(request.user_prompt or "").strip()
    if not provider:
        raise ValueError("Не выбран провайдер")
    if not model:
        raise ValueError("Не выбрана модель")
    if not user_prompt:
        raise ValueError("Пустой пользовательский запрос")

    image_b64: Optional[str] = None
    image_path = (request.image_path or "").strip()
    if image_path:
        if not Path(image_path).exists():
            raise ValueError("Файл изображения не найден")
        image_b64 = _image_to_b64_jpeg(image_path)

    if provider in {"openai", "local", "litellm"}:
        from openai import OpenAI

        kwargs: dict[str, Any] = {}
        if provider == "local":
            kwargs["api_key"] = str(request.api_key or "local").strip() or "local"
            if request.base_url:
                kwargs["base_url"] = str(request.base_url).strip()
        else:
            if request.api_key:
                kwargs["api_key"] = str(request.api_key).strip()
            if provider == "litellm" and request.base_url:
                kwargs["base_url"] = str(request.base_url).strip()

        client = OpenAI(**kwargs)

        user_content: Any
        if image_b64:
            user_content = [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
                {"type": "text", "text": user_prompt},
            ]
        else:
            user_content = user_prompt

        request_kwargs: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        if request.temperature is not None:
            request_kwargs["temperature"] = float(request.temperature)

        resp = client.chat.completions.create(**request_kwargs)
        text = _extract_text_from_openai_response(resp)
        if not text and request.allow_tool_calls_passthrough:
            text = _extract_tool_or_function_payload(resp)
        return LLMInvokeResponse(
            text=text or "",
            provider=provider,
            model=model,
            image_sent=bool(image_b64),
        )

    if provider == "anthropic":
        from anthropic import Anthropic

        client = Anthropic(api_key=str(request.api_key or "").strip())
        content: list[dict[str, Any]] = []
        if image_b64:
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": image_b64,
                    },
                }
            )
        content.append({"type": "text", "text": user_prompt})

        request_kwargs: dict[str, Any] = {
            "model": model,
            "system": system_prompt,
            "messages": [{"role": "user", "content": content}],
        }
        if request.temperature is not None:
            request_kwargs["temperature"] = float(request.temperature)
        resp = client.messages.create(**request_kwargs)
        text = resp.content[0].text if getattr(resp, "content", None) else ""
        return LLMInvokeResponse(
            text=text or "",
            provider=provider,
            model=model,
            image_sent=bool(image_b64),
        )

    if provider == "gemini":
        import google.generativeai as genai
        from PIL import Image

        genai.configure(api_key=str(request.api_key or "").strip())
        gem_model = genai.GenerativeModel(model)
        prompt = f"{system_prompt}\n\n{user_prompt}".strip()
        content: list[Any] = [prompt]
        if image_path and image_b64:
            content.append(Image.open(image_path))
        request_kwargs: dict[str, Any] = {}
        generation_config: dict[str, Any] = {}
        if request.temperature is not None:
            generation_config["temperature"] = float(request.temperature)
        if generation_config:
            request_kwargs["generation_config"] = generation_config
        resp = gem_model.generate_content(content, **request_kwargs)
        return LLMInvokeResponse(
            text=(getattr(resp, "text", "") or ""),
            provider=provider,
            model=model,
            image_sent=bool(image_b64),
        )

    settings = CoreLLMSettings(
        provider=provider,
        model=model,
        api_key=request.api_key,
        base_url=request.base_url,
    )
    llm_response = generate_text_response(
        settings=settings,
        request=LLMTextRequest(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=request.temperature,
        ),
    )
    return LLMInvokeResponse(
        text=llm_response.text or "",
        provider=provider,
        model=model,
        image_sent=False,
    )

