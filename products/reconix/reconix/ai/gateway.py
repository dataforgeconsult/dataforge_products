"""Client for the AI gateway (mfm.ai-gateway.com).

The gateway is called with an OpenAI-compatible chat-completions contract:
    POST {RECONIX_AI_GATEWAY_URL}{RECONIX_AI_CHAT_PATH}
    Authorization: Bearer {RECONIX_AI_GATEWAY_API_KEY}
    {"model": "deepseek-4.1", "messages": [...], "temperature": 0.1}
Path, auth header and scheme are configurable in case the gateway differs. Models are tried in order
(default model, then fallbacks) so a model outage does not stop reports.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Optional

import httpx

from ..settings import Settings, get_settings

log = logging.getLogger(__name__)


class AIGatewayError(RuntimeError):
    pass


class AIGateway:
    def __init__(self, settings: Optional[Settings] = None, transport: Optional[httpx.BaseTransport] = None):
        self.s = settings or get_settings()
        self._transport = transport

    def _client(self) -> httpx.Client:
        if not self.s.ai_gateway_api_key:
            raise AIGatewayError("RECONIX_AI_GATEWAY_API_KEY is not configured for this environment")
        headers = {self.s.ai_auth_header: f"{self.s.ai_auth_scheme} {self.s.ai_gateway_api_key}".strip(),
                   "Content-Type": "application/json"}
        return httpx.Client(base_url=self.s.ai_gateway_url.rstrip("/"), headers=headers,
                            timeout=self.s.ai_timeout_seconds, transport=self._transport)

    def list_models(self) -> list[str]:
        with self._client() as c:
            r = c.get(self.s.ai_models_path)
            r.raise_for_status()
            data = r.json()
        items = data.get("data", data) if isinstance(data, dict) else data
        return [m["id"] if isinstance(m, dict) else str(m) for m in items]

    def chat(self, messages: list[dict[str, str]], model: Optional[str] = None, json_mode: bool = False,
             temperature: Optional[float] = None, max_tokens: Optional[int] = None) -> tuple[str, str]:
        """Returns (content, model_used)."""
        models = [model] + [m for m in self.s.ai_models if m != model] if model else self.s.ai_models
        last_err: Optional[Exception] = None
        with self._client() as c:
            for m in models:
                body: dict[str, Any] = {"model": m, "messages": messages,
                                        "temperature": self.s.ai_temperature if temperature is None else temperature}
                if max_tokens:
                    body["max_tokens"] = max_tokens
                if json_mode:
                    body["response_format"] = {"type": "json_object"}
                for attempt in range(self.s.ai_max_retries + 1):
                    try:
                        r = c.post(self.s.ai_chat_path, json=body)
                        if r.status_code == 400 and json_mode and "response_format" in body:
                            body.pop("response_format")  # model without JSON mode -> rely on prompt
                            r = c.post(self.s.ai_chat_path, json=body)
                        if r.status_code in (429, 500, 502, 503, 504):
                            raise AIGatewayError(f"gateway {r.status_code}: {r.text[:300]}")
                        r.raise_for_status()
                        data = r.json()
                        content = data["choices"][0]["message"]["content"]
                        return content, data.get("model", m)
                    except (httpx.HTTPError, AIGatewayError, KeyError, ValueError) as e:
                        last_err = e
                        log.warning("AI gateway model=%s attempt=%s failed: %s", m, attempt + 1, e)
                        time.sleep(min(2 ** attempt, 10))
        raise AIGatewayError(f"all models failed ({models}): {last_err}")


def extract_json(text: str) -> dict[str, Any]:
    """Parse JSON from a model reply that may contain code fences or prose."""
    t = text.strip()
    t = re.sub(r"^```(?:json|yaml)?\s*|\s*```$", "", t, flags=re.S)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        start, end = t.find("{"), t.rfind("}")
        if start >= 0 and end > start:
            return json.loads(t[start:end + 1])
        raise
