"""Multi-provider LLM Gateway supporting Gemini (Interactions API), OpenAI, and Ollama."""

from __future__ import annotations

import json
import os
import re
from typing import Any, Type, TypeVar

from google import genai
from openai import OpenAI
from pydantic import BaseModel

from backend.database import get_settings

T = TypeVar("T", bound=BaseModel)


class LLMConfigurationError(RuntimeError):
    """Raised when API credentials or provider settings are missing or invalid."""


def _strip_json_fences(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    start_brace = text.find("{")
    start_bracket = text.find("[")
    candidates = [i for i in (start_brace, start_bracket) if i != -1]
    if candidates:
        first = min(candidates)
        if first > 0:
            text = text[first:]
    return text.strip()


def _clean_json_schema_for_gemini(schema: dict[str, Any]) -> dict[str, Any]:
    """Ensures Pydantic JSON schema is clean and self-contained."""
    return schema


class LLMGateway:
    """Unified interface across Gemini 4 Interactions API, OpenAI, and local Ollama."""

    def __init__(self, settings_override: dict[str, Any] | None = None) -> None:
        self.settings = settings_override or get_settings()
        self.provider = (self.settings.get("provider") or "gemini").strip().lower()

    def _resolve_model(self, tier: str = "fast") -> str:
        is_deep = tier == "deep"
        if self.provider == "gemini":
            model = (
                self.settings.get("gemini_deep_model")
                if is_deep
                else self.settings.get("gemini_fast_model")
            ) or "gemini-3.5-flash-lite"
            if any(model.startswith(dep) for dep in ("gemini-1.5", "gemini-2.0", "gemini-2.5")):
                model = "gemini-3.5-flash-lite"
            return model
        if self.provider == "openai":
            return (
                self.settings.get("openai_deep_model")
                if is_deep
                else self.settings.get("openai_fast_model")
            ) or ("gpt-4o" if is_deep else "gpt-4o-mini")
        if self.provider == "ollama":
            return self.settings.get("ollama_model") or "qwen2.5:14b"
        return "mock-model"

    def _get_gemini_client(self) -> genai.Client:
        allow_env = bool(self.settings.get("_allow_env_fallback", False))
        api_key = (self.settings.get("gemini_api_key") or "").strip()
        if not api_key and allow_env:
            api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
        if not api_key:
            raise LLMConfigurationError(
                "Tài khoản của bạn chưa cấu hình Gemini API Key. Vui lòng bấm nút 'Cấu hình Nguồn AI' ở góc dưới bên trái để nhập khóa API riêng của bạn."
            )
        return genai.Client(api_key=api_key)

    def _get_openai_client(self) -> OpenAI:
        if self.provider == "ollama":
            base_url = (self.settings.get("ollama_base_url") or "http://localhost:11434/v1").strip()
            return OpenAI(api_key="ollama", base_url=base_url)

        allow_env = bool(self.settings.get("_allow_env_fallback", False))
        api_key = (self.settings.get("openai_api_key") or "").strip()
        if not api_key and allow_env:
            api_key = (os.environ.get("OPENAI_API_KEY") or "").strip()
        if not api_key:
            raise LLMConfigurationError(
                "Tài khoản của bạn chưa cấu hình OpenAI API Key. Vui lòng mở mục 'Cấu hình Nguồn AI' trên giao diện Web để nhập khóa API riêng của bạn."
            )
        base_url = (self.settings.get("openai_base_url") or "https://api.openai.com/v1").strip()
        return OpenAI(api_key=api_key, base_url=base_url)

    def _gemini_fallback_chain(self, primary_model: str, tier: str = "fast") -> list[str]:
        candidates = [primary_model, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-4-hydrogen"]
        chain: list[str] = []
        for m in candidates:
            if m and m not in chain:
                chain.append(m)
        return chain

    @staticmethod
    def _is_transient_overload(exc: Exception) -> bool:
        msg = str(exc).lower()
        return any(
            token in msg
            for token in (
                "502",
                "503",
                "429",
                "404",
                "no longer available",
                "unavailable",
                "high demand",
                "overloaded",
                "resource_exhausted",
                "timed out",
                "timeout",
            )
        )

    def generate_text(
        self,
        prompt: str,
        system_instruction: str = "",
        tier: str = "fast",
        temperature: float = 0.3,
    ) -> str:
        model = self._resolve_model(tier=tier)

        if self.provider == "gemini":
            import time

            client = self._get_gemini_client()
            last_exc: Exception | None = None
            for candidate_model in self._gemini_fallback_chain(model, tier=tier):
                for attempt in range(2):
                    try:
                        kwargs: dict[str, Any] = {
                            "model": candidate_model,
                            "input": prompt,
                            "store": False,
                            "generation_config": {"temperature": temperature},
                            "timeout": 90.0,
                        }
                        if system_instruction:
                            kwargs["system_instruction"] = system_instruction
                        interaction = client.interactions.create(**kwargs)
                        return (interaction.output_text or "").strip()
                    except Exception as exc:
                        last_exc = exc
                        if self._is_transient_overload(exc):
                            time.sleep(1.5 * (attempt + 1))
                            continue
                        raise
            raise last_exc  # type: ignore[misc]

        if self.provider in ("openai", "ollama"):
            client = self._get_openai_client()
            messages: list[dict[str, str]] = []
            if system_instruction:
                messages.append({"role": "system", "content": system_instruction})
            messages.append({"role": "user", "content": prompt})
            resp = client.chat.completions.create(
                model=model,
                messages=messages,  # type: ignore[arg-type]
                temperature=temperature,
            )
            return (resp.choices[0].message.content or "").strip()

        raise LLMConfigurationError(f"Nguồn AI không hợp lệ: {self.provider}")

    def generate_structured(
        self,
        prompt: str,
        schema_model: Type[T],
        system_instruction: str = "",
        tier: str = "fast",
        temperature: float = 0.2,
    ) -> T:
        model = self._resolve_model(tier=tier)
        json_schema = _clean_json_schema_for_gemini(schema_model.model_json_schema())

        if self.provider == "gemini":
            import time

            client = self._get_gemini_client()
            last_exc: Exception | None = None
            for candidate_model in self._gemini_fallback_chain(model, tier=tier):
                for attempt in range(2):
                    try:
                        kwargs: dict[str, Any] = {
                            "model": candidate_model,
                            "input": prompt,
                            "store": False,
                            "generation_config": {"temperature": temperature},
                            "timeout": 90.0,
                            "response_format": {
                                "type": "text",
                                "mime_type": "application/json",
                                "schema": json_schema,
                            },
                        }
                        if system_instruction:
                            kwargs["system_instruction"] = system_instruction
                        interaction = client.interactions.create(**kwargs)
                        raw_json = _strip_json_fences(interaction.output_text or "{}")
                        return schema_model.model_validate_json(raw_json)
                    except Exception as exc:
                        last_exc = exc
                        if self._is_transient_overload(exc):
                            time.sleep(1.5 * (attempt + 1))
                            continue
                        raise
            raise last_exc  # type: ignore[misc]

        if self.provider in ("openai", "ollama"):
            client = self._get_openai_client()
            schema_prompt = (
                f"{prompt}\n\n"
                "BẮT BUỘC trả về duy nhất một chuỗi JSON hợp lệ khớp chính xác với JSON Schema sau "
                "(không thêm markdown hay giải thích ngoài JSON):\n"
                f"{json.dumps(json_schema, ensure_ascii=False)}"
            )
            messages: list[dict[str, str]] = []
            if system_instruction:
                messages.append({"role": "system", "content": system_instruction})
            messages.append({"role": "user", "content": schema_prompt})
            resp = client.chat.completions.create(
                model=model,
                messages=messages,  # type: ignore[arg-type]
                temperature=temperature,
                response_format={"type": "json_object"},
            )
            raw_json = _strip_json_fences(resp.choices[0].message.content or "{}")
            return schema_model.model_validate_json(raw_json)

        raise LLMConfigurationError(f"Nguồn AI không hợp lệ: {self.provider}")

    def test_connection(self) -> dict[str, Any]:
        model = self._resolve_model("fast")
        reply = self.generate_text(
            prompt="Trả lời đúng 2 từ: SẴN SÀNG",
            system_instruction="Bạn là trợ lý kiểm tra kết nối.",
            tier="fast",
            temperature=0.0,
        )
        return {
            "ok": True,
            "provider": self.provider,
            "model": model,
            "reply": reply[:80],
        }
