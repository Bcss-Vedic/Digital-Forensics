"""Shared Local LLM Inference Gateway supporting Ollama and local vLLM.

All inference stays strictly local. No external/cloud AI APIs are permitted.
"""

import json
import time
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class LLMResponse:
    """Structured response from the local LLM gateway."""

    text: str
    model_name: str
    provider: str
    latency_ms: float
    raw: dict[str, Any]


class LocalLLMGateway:
    """Configurable gateway for local Ollama or vLLM inference."""

    def __init__(self) -> None:
        self.settings = get_settings()

    def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        model: Optional[str] = None,
        temperature: float = 0.1,
        json_mode: bool = False,
        images: Optional[list[str]] = None,
    ) -> LLMResponse:
        """Send a completion request to the configured local LLM provider."""
        target_model = model or self.settings.llm_default_model
        provider = self.settings.llm_provider.lower()
        start = time.perf_counter()

        if provider == "ollama":
            url = f"{self.settings.ollama_base_url.rstrip('/')}/api/chat"
            messages = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            user_msg: dict[str, Any] = {"role": "user", "content": prompt}
            if images:
                user_msg["images"] = images
            messages.append(user_msg)

            payload: dict[str, Any] = {
                "model": target_model,
                "messages": messages,
                "stream": False,
                "options": {"temperature": temperature},
            }
            if json_mode:
                payload["format"] = "json"

            with httpx.Client(timeout=self.settings.llm_request_timeout_seconds) as client:
                resp = client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()

            text = data.get("message", {}).get("content", "")
        elif provider == "vllm":
            # vLLM exposes an OpenAI-compatible local endpoint
            url = f"{self.settings.ollama_base_url.rstrip('/')}/v1/chat/completions"
            messages = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            user_msg: dict[str, Any] = {"role": "user", "content": prompt}
            if images:
                user_msg["images"] = images
            messages.append(user_msg)
            payload = {
                "model": target_model,
                "messages": messages,
                "temperature": temperature,
            }
            with httpx.Client(timeout=self.settings.llm_request_timeout_seconds) as client:
                resp = client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
            text = data["choices"][0]["message"]["content"]
        else:
            raise ValueError(f"Unsupported local LLM provider: {provider}")

        latency_ms = (time.perf_counter() - start) * 1000.0
        logger.info(
            "local_llm_inference",
            provider=provider,
            model=target_model,
            latency_ms=round(latency_ms, 2),
        )
        return LLMResponse(
            text=text,
            model_name=target_model,
            provider=provider,
            latency_ms=latency_ms,
            raw=data,
        )

    def generate_json(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        model: Optional[str] = None,
    ) -> tuple[dict[str, Any], LLMResponse]:
        """Generate and parse a JSON object from the local LLM."""
        resp = self.generate(
            prompt=prompt,
            system_prompt=system_prompt,
            model=model,
            temperature=0.0,
            json_mode=True,
        )
        try:
            parsed = json.loads(resp.text)
        except json.JSONDecodeError:
            parsed = {"raw_text": resp.text, "parse_error": "Model did not return valid JSON"}
        return parsed, resp
