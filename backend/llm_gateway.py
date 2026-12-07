"""Multi-provider LLM Gateway supporting Gemini, OpenAI, Claude, DeepSeek, Groq, OpenRouter, and Ollama."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Type, TypeVar

import httpx
from google import genai
from openai import OpenAI
from pydantic import BaseModel

from backend.database import get_settings

T = TypeVar("T", bound=BaseModel)

OPENAI_COMPAT_PROVIDERS = {
    "openai": ("openai_api_key", "https://api.openai.com/v1", "OpenAI"),
    "deepseek": ("deepseek_api_key", "https://api.deepseek.com/v1", "DeepSeek"),
    "groq": ("groq_api_key", "https://api.groq.com/openai/v1", "Groq"),
    "openrouter": ("openrouter_api_key", "https://openrouter.ai/api/v1", "OpenRouter"),
    "ollama": ("", "http://localhost:11434/v1", "Ollama Local"),
}


class LLMConfigurationError(RuntimeError):
    """Raised when API credentials or provider settings are missing or invalid."""


def _strip_json_fences(raw: str) -> str:
    text = (raw or "").strip()
    # Loại bỏ khối suy luận <think>...</think> từ các model reasoning (Qwen 3.8, DeepSeek-R1...)
    text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE).strip()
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
    end_brace = text.rfind("}")
    end_bracket = text.rfind("]")
    end_candidates = [i for i in (end_brace, end_bracket) if i != -1]
    if end_candidates:
        last = max(end_candidates)
        text = text[: last + 1]
    return text.strip()


def _repair_truncated_json(raw: str) -> str:
    """Attempts to balance unclosed brackets/braces if an LLM truncated JSON near the end."""
    text = _strip_json_fences(raw)
    if not text:
        return "{}"
    # Nếu bị cắt giữa chuỗi quote thì đóng quote
    in_str = False
    escaped = False
    stack: list[str] = []
    for ch in text:
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_str:
            escaped = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if not in_str:
            if ch in "{[":
                stack.append("}" if ch == "{" else "]")
            elif ch in "}]" and stack and stack[-1] == ch:
                stack.pop()
    repaired = text
    if in_str:
        repaired += '"'
    repaired = re.sub(r",\s*$", "", repaired)
    if stack:
        repaired += "".join(reversed(stack))
    return repaired


class LLMGateway:
    """Unified interface across Gemini, OpenAI, Anthropic Claude, DeepSeek, Groq, OpenRouter, and Ollama."""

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
            ) or ("gemini-4-hydrogen" if is_deep else "gemini-3.5-flash-lite")
            if any(model.startswith(dep) for dep in ("gemini-1.5", "gemini-2.0", "gemini-2.5", "gemini-4-argon")):
                model = "gemini-4-hydrogen" if is_deep else "gemini-3.5-flash-lite"
            return model
        if self.provider == "openai":
            model = (
                self.settings.get("openai_deep_model") if is_deep else self.settings.get("openai_fast_model")
            ) or ("gpt-6.2-sol" if is_deep else "gpt-6-luna")
            if model in ("gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1", "o4-mini"):
                model = "gpt-6.2-sol" if is_deep else "gpt-6-luna"
            return model
        if self.provider == "claude":
            model = (
                self.settings.get("claude_deep_model") if is_deep else self.settings.get("claude_fast_model")
            ) or ("claude-sonnet-5-5" if is_deep else "claude-haiku-5-5")
            if model in ("claude-3-5-haiku-latest", "claude-3-7-sonnet-latest", "claude-sonnet-4-5"):
                model = "claude-sonnet-5-5" if is_deep else "claude-haiku-5-5"
            return model
        if self.provider == "deepseek":
            model = (
                self.settings.get("deepseek_deep_model") if is_deep else self.settings.get("deepseek_fast_model")
            ) or ("deepseek-v4-pro" if is_deep else "deepseek-flash")
            if model in ("deepseek-chat", "deepseek-reasoner"):
                model = "deepseek-v4-pro" if is_deep else "deepseek-flash"
            return model
        if self.provider == "groq":
            model = (
                self.settings.get("groq_deep_model") if is_deep else self.settings.get("groq_fast_model")
            ) or ("openai/gpt-oss-120b" if is_deep else "openai/gpt-oss-20b")
            if model in ("llama-3.1-8b-instant", "llama-3.3-70b-versatile"):
                model = "openai/gpt-oss-120b" if is_deep else "openai/gpt-oss-20b"
            return model
        if self.provider == "openrouter":
            return (
                self.settings.get("openrouter_deep_model") if is_deep else self.settings.get("openrouter_fast_model")
            ) or ("anthropic/claude-sonnet-5-5" if is_deep else "google/gemini-3.5-flash-lite")
        if self.provider == "ollama":
            return self.settings.get("ollama_model") or "qwen3.8:27b"
        return "mock-model"

    def _get_gemini_client(self) -> genai.Client:
        allow_env = bool(self.settings.get("_allow_env_fallback", False))
        api_key = (self.settings.get("gemini_api_key") or "").strip()
        if not api_key and allow_env:
            api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
        if not api_key:
            raise LLMConfigurationError(
                "Tài khoản của bạn chưa cấu hình Gemini API Key. Vui lòng bấm 'Cấu hình Nguồn AI' ở góc dưới bên trái để nhập khóa API riêng."
            )
        return genai.Client(api_key=api_key)

    def _get_claude_key(self) -> str:
        allow_env = bool(self.settings.get("_allow_env_fallback", False))
        api_key = (self.settings.get("claude_api_key") or "").strip()
        if not api_key and allow_env:
            api_key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
        if not api_key:
            raise LLMConfigurationError(
                "Chưa cấu hình Anthropic Claude API Key. Vui lòng mở 'Cấu hình Nguồn AI' để nhập khóa API (sk-ant-...)."
            )
        return api_key

    def _get_openai_compat_client(self) -> OpenAI:
        if self.provider == "ollama":
            base_url = (self.settings.get("ollama_base_url") or "http://localhost:11434/v1").strip()
            return OpenAI(api_key="ollama", base_url=base_url)

        key_field, default_base, label = OPENAI_COMPAT_PROVIDERS[self.provider]
        allow_env = bool(self.settings.get("_allow_env_fallback", False))
        api_key = (self.settings.get(key_field) or "").strip()
        if not api_key and allow_env and self.provider == "openai":
            api_key = (os.environ.get("OPENAI_API_KEY") or "").strip()
        if not api_key:
            raise LLMConfigurationError(
                f"Tài khoản của bạn chưa cấu hình {label} API Key. Vui lòng mở 'Cấu hình Nguồn AI' để nhập khóa API riêng."
            )

        base_url = (
            (self.settings.get("openai_base_url") or default_base).strip()
            if self.provider == "openai"
            else default_base
        )
        default_headers: dict[str, str] = {}
        if self.provider == "openrouter":
            default_headers = {
                "HTTP-Referer": "https://lamluanvan.vercel.app",
                "X-Title": "ScholarStudio AI",
            }
        return OpenAI(api_key=api_key, base_url=base_url, default_headers=default_headers or None, timeout=28.0, max_retries=0)

    def _gemini_fallback_chain(self, primary_model: str, tier: str = "fast") -> list[str]:
        candidates = [primary_model, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-4-hydrogen"]
        chain: list[str] = []
        for m in candidates:
            if m and m not in chain:
                chain.append(m)
        return chain

    def _groq_fallback_chain(self, primary_model: str, tier: str = "fast") -> list[str]:
        if tier == "deep":
            candidates = [primary_model, "qwen/qwen3.8-27b", "openai/gpt-oss-120b", "openai/gpt-oss-20b"]
        else:
            candidates = [primary_model, "qwen/qwen3.8-27b", "openai/gpt-oss-20b", "openai/gpt-oss-120b"]
        chain: list[str] = []
        for m in candidates:
            if m and m not in chain:
                chain.append(m)
        return chain

    @staticmethod
    def _parse_retry_after_seconds(exc: Exception) -> float | None:
        msg = str(exc)
        m_ms = re.search(r"try again in\s+(\d+(?:\.\d+)?)\s*ms", msg, flags=re.IGNORECASE)
        if m_ms:
            return max(0.5, float(m_ms.group(1)) / 1000.0 + 0.35)
        m_s = re.search(r"try again in\s+(\d+(?:\.\d+)?)\s*s", msg, flags=re.IGNORECASE)
        if m_s:
            return min(15.0, float(m_s.group(1)) + 0.5)
        if "429" in msg or "rate limit" in msg.lower():
            return 2.0
        return None

    def _openai_compat_chat_with_retry(
        self,
        client: OpenAI,
        primary_model: str,
        tier: str,
        messages: list[dict[str, str]],
        temperature: float,
        want_json: bool = False,
    ) -> str:
        models_to_try = self._groq_fallback_chain(primary_model, tier=tier) if self.provider == "groq" else [primary_model]
        last_exc: Exception | None = None
        deadline = time.monotonic() + 38.0  # Giữ tổng thời gian luôn dưới trần 60s của Vercel Serverless

        for mdl in models_to_try:
            for attempt in range(2):
                remaining = deadline - time.monotonic()
                if remaining <= 4.0:
                    break
                kwargs_oai: dict[str, Any] = {
                    "model": mdl,
                    "messages": messages,
                    "max_tokens": 3072,
                    "timeout": min(25.0, remaining),
                }
                if not mdl.startswith(("o1", "o3", "o4", "deepseek-reasoner")):
                    kwargs_oai["temperature"] = temperature
                if want_json and self.provider in ("openai", "deepseek", "groq", "ollama") and not mdl.startswith(("o1", "o3", "o4", "deepseek-reasoner")):
                    kwargs_oai["response_format"] = {"type": "json_object"}
                try:
                    resp = client.chat.completions.create(**kwargs_oai)
                    return (resp.choices[0].message.content or "").strip()
                except Exception as exc:
                    last_exc = exc
                    msg_l = str(exc).lower()
                    if "response_format" in kwargs_oai and ("json" in msg_l or "400" in msg_l):
                        kwargs_oai.pop("response_format", None)
                        try:
                            resp = client.chat.completions.create(**kwargs_oai)
                            return (resp.choices[0].message.content or "").strip()
                        except Exception as exc2:
                            last_exc = exc2
                            exc = exc2
                    wait_s = self._parse_retry_after_seconds(exc)
                    if wait_s is not None:
                        if wait_s <= 4.5 and attempt == 0 and (deadline - time.monotonic()) > wait_s + 8.0:
                            time.sleep(wait_s)
                            continue
                        break
                    raise
        raise last_exc or TimeoutError("Hết thời gian chờ phản hồi từ API AI (vui lòng bấm Thử lại hoặc đổi Model nhanh hơn).")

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

    def _call_claude_messages(
        self,
        model: str,
        prompt: str,
        system_instruction: str = "",
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> str:
        api_key = self._get_claude_key()
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system_instruction:
            body["system"] = system_instruction

        with httpx.Client(timeout=55.0) as client:
            resp = client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json=body,
            )
            if resp.status_code >= 400:
                try:
                    err_detail = resp.json().get("error", {}).get("message") or resp.text
                except Exception:
                    err_detail = resp.text
                raise RuntimeError(f"Claude API ({resp.status_code}): {err_detail}")
            data = resp.json()
            parts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
            return "\n".join(parts).strip()

    def generate_text(
        self,
        prompt: str,
        system_instruction: str = "",
        tier: str = "fast",
        temperature: float = 0.3,
    ) -> str:
        model = self._resolve_model(tier=tier)

        if self.provider == "gemini":
            client = self._get_gemini_client()
            last_exc: Exception | None = None
            deadline = time.monotonic() + 38.0
            for candidate_model in self._gemini_fallback_chain(model, tier=tier):
                remaining = deadline - time.monotonic()
                if remaining <= 4.0:
                    break
                try:
                    kwargs: dict[str, Any] = {
                        "model": candidate_model,
                        "input": prompt,
                        "store": False,
                        "generation_config": {"temperature": temperature},
                        "timeout": min(24.0, remaining),
                    }
                    if system_instruction:
                        kwargs["system_instruction"] = system_instruction
                    interaction = client.interactions.create(**kwargs)
                    return (interaction.output_text or "").strip()
                except Exception as exc:
                    last_exc = exc
                    if self._is_transient_overload(exc):
                        time.sleep(1.0)
                        continue
                    raise
            raise last_exc or TimeoutError("Hết thời gian chờ phản hồi từ Gemini API.")

        if self.provider == "claude":
            return self._call_claude_messages(
                model=model,
                prompt=prompt,
                system_instruction=system_instruction,
                temperature=temperature,
            )

        if self.provider in OPENAI_COMPAT_PROVIDERS:
            client = self._get_openai_compat_client()
            messages: list[dict[str, str]] = []
            if system_instruction:
                messages.append({"role": "system", "content": system_instruction})
            messages.append({"role": "user", "content": prompt})
            raw_out = self._openai_compat_chat_with_retry(
                client=client,
                primary_model=model,
                tier=tier,
                messages=messages,
                temperature=temperature,
                want_json=False,
            )
            return re.sub(r"<think>[\s\S]*?</think>", "", raw_out, flags=re.IGNORECASE).strip()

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
        json_schema = schema_model.model_json_schema()

        if self.provider == "gemini":
            client = self._get_gemini_client()
            last_exc: Exception | None = None
            deadline = time.monotonic() + 38.0
            for candidate_model in self._gemini_fallback_chain(model, tier=tier):
                remaining = deadline - time.monotonic()
                if remaining <= 4.0:
                    break
                try:
                    kwargs: dict[str, Any] = {
                        "model": candidate_model,
                        "input": prompt,
                        "store": False,
                        "generation_config": {"temperature": temperature},
                        "timeout": min(24.0, remaining),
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
                        time.sleep(1.0)
                        continue
                    raise
            raise last_exc or TimeoutError("Hết thời gian chờ phản hồi từ Gemini API.")

        schema_prompt = (
            f"{prompt}\n\n"
            "BẮT BUỘC trả về duy nhất một chuỗi JSON hợp lệ khớp chính xác với JSON Schema sau "
            "(không thêm markdown ``` hay giải thích ngoài JSON):\n"
            f"{json.dumps(json_schema, ensure_ascii=False)}"
        )

        if self.provider == "claude":
            raw = self._call_claude_messages(
                model=model,
                prompt=schema_prompt,
                system_instruction=system_instruction,
                temperature=temperature,
            )
            return schema_model.model_validate_json(_strip_json_fences(raw))

        if self.provider in OPENAI_COMPAT_PROVIDERS:
            client = self._get_openai_compat_client()
            last_err: Exception | None = None
            for attempt in range(2):
                extra_hint = (
                    "\nLƯU Ý: Hãy viết nội dung các trường `notes` thật ngắn gọn (dưới 15 từ mỗi mục) để JSON hoàn chỉnh, không bị cắt ngang."
                    if attempt == 1
                    else ""
                )
                messages: list[dict[str, str]] = []
                if system_instruction:
                    messages.append({"role": "system", "content": system_instruction})
                messages.append({"role": "user", "content": schema_prompt + extra_hint})
                raw_text = self._openai_compat_chat_with_retry(
                    client=client,
                    primary_model=model,
                    tier=tier,
                    messages=messages,
                    temperature=temperature,
                    want_json=True,
                )
                for candidate_json in (_strip_json_fences(raw_text), _repair_truncated_json(raw_text)):
                    try:
                        return schema_model.model_validate_json(candidate_json)
                    except Exception as val_err:
                        last_err = val_err
            raise last_err  # type: ignore[misc]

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
