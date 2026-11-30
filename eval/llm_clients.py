"""평가셋 LLM 라벨러용 호출 클라이언트(기획 120 2장). 운영 코드(trendsit/core/llm.py)와 따로 둔다.

- Anthropic(opus): 공식 SDK. 키는 키체인에서 순서대로(수업용 → 개인). 잔액 부족·인증 오류면 다음 키로 바꾸고 로그 한 줄
- OpenRouter(gemini, gpt): httpx로 chat/completions. 비용은 응답 usage.cost
- 전송 함수(transport)를 바꿔 끼울 수 있다(테스트는 가짜 전송, 네트워크 없음)
- 키 값은 로그·파일·예외 문구 어디에도 넣지 않는다
"""

from __future__ import annotations

import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from trendsit.core.config import get_secret

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
CLAUDE_KEY_NAMES = ("claude-api-key-aiclass", "claude-api-key")

# Claude Opus 5.5 단가(달러/토큰, claude-api 스킬 가격표 2026-11-03): 입력 $4, 출력 $20, 캐시 읽기 $0.20 /1M.
# 캐시 쓰기(5분)는 입력의 1.25배
OPUS_PRICE = {"input": 4.0e-6, "output": 20.0e-6, "cache_read": 0.20e-6, "cache_write": 5.0e-6}


class ClientError(Exception):
    """kind: retry(429·5xx·연결) / key(인증·잔액, 다음 키로) / fatal(그 밖, 다시 불러도 같음)."""

    def __init__(self, kind: str, message: str, retry_after: float | None = None, cost_usd: float = 0.0):
        super().__init__(message)
        self.kind, self.retry_after, self.cost_usd = kind, retry_after, cost_usd

    @property
    def retryable(self) -> bool:
        return self.kind == "retry"


@dataclass
class Reply:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    model: str = ""


def keychain_secret(service: str) -> str | None:
    """macOS 키체인 일반 암호. 값은 반환만 하고 출력하지 않는다."""
    try:
        out = subprocess.run(["security", "find-generic-password", "-s", service, "-w"],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


# ---------- Anthropic ----------
def _anthropic_transport() -> Callable[[str, dict[str, Any]], dict[str, Any]]:
    """SDK 호출 → 단순 dict. SDK 예외는 ClientError로 옮긴다(재시도는 바깥에서 하므로 SDK 재시도는 끔)."""
    import anthropic

    clients: dict[str, Any] = {}
    lock = threading.Lock()

    def send(api_key: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        with lock:
            client = clients.get(api_key)
            if client is None:
                client = clients[api_key] = anthropic.Anthropic(api_key=api_key, max_retries=0, timeout=180)
        try:
            msg = client.messages.create(**kwargs)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.PaymentRequiredError) as e:
            raise ClientError("key", f"HTTP {e.status_code} {type(e).__name__}") from None
        except (anthropic.RateLimitError, anthropic.InternalServerError, anthropic.APIConnectionError) as e:
            ra = None
            resp = getattr(e, "response", None)
            if resp is not None and resp.headers.get("retry-after"):
                try:
                    ra = float(resp.headers["retry-after"])
                except ValueError:
                    ra = None
            raise ClientError("retry", f"{type(e).__name__}", retry_after=ra) from None
        except anthropic.APIStatusError as e:
            text = str(getattr(e, "message", "") or "")
            if "credit balance" in text.lower() or "spend limit" in text.lower() or "SpendLimit" in type(e).__name__:
                raise ClientError("key", f"HTTP {e.status_code} 잔액·한도") from None
            if e.status_code >= 500:
                raise ClientError("retry", f"HTTP {e.status_code}") from None
            raise ClientError("fatal", f"HTTP {e.status_code}: {text[:200]}") from None
        u = msg.usage
        return {
            "text": "".join(b.text for b in msg.content if getattr(b, "type", "") == "text"),
            "stop_reason": msg.stop_reason, "model": msg.model,
            "usage": {"input_tokens": u.input_tokens or 0, "output_tokens": u.output_tokens or 0,
                      "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
                      "cache_creation_input_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0},
        }

    return send


def anthropic_cost(usage: dict[str, Any]) -> float:
    return (usage.get("input_tokens", 0) * OPUS_PRICE["input"]
            + usage.get("output_tokens", 0) * OPUS_PRICE["output"]
            + usage.get("cache_read_input_tokens", 0) * OPUS_PRICE["cache_read"]
            + usage.get("cache_creation_input_tokens", 0) * OPUS_PRICE["cache_write"])


class AnthropicClient:
    route = "anthropic"

    def __init__(self, model_id: str, key_names: tuple[str, ...] = CLAUDE_KEY_NAMES,
                 get_key: Callable[[str], str | None] = keychain_secret,
                 transport: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
                 log: Callable[[str], None] = print, effort: str = "low", max_tokens: int = 4000):
        self.model_id, self.key_names, self.get_key, self.log = model_id, key_names, get_key, log
        self.transport = transport
        self.effort, self.max_tokens = effort, max_tokens
        self.key_index = 0
        self._lock = threading.Lock()

    @property
    def key_name(self) -> str:
        return self.key_names[self.key_index]

    def _switch(self, failed_index: int, reason: str) -> None:
        with self._lock:
            if self.key_index != failed_index:
                return  # 다른 스레드가 이미 바꿨다
            if self.key_index + 1 >= len(self.key_names):
                raise ClientError("fatal", f"Claude 키 모두 실패({reason})")
            old = self.key_names[self.key_index]
            self.key_index += 1
            self.log(f"Claude 키 전환: {old} → {self.key_names[self.key_index]} ({reason})")

    def call(self, system: str, user: str, schema: dict[str, Any]) -> Reply:
        if self.transport is None:
            self.transport = _anthropic_transport()
        kwargs = {
            "model": self.model_id, "max_tokens": self.max_tokens,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user}],
            "output_config": {"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
        }
        while True:
            idx = self.key_index
            key = self.get_key(self.key_names[idx])
            try:
                if not key:
                    raise ClientError("key", "키체인 항목 없음")
                resp = self.transport(key, kwargs)
            except ClientError as e:
                if e.kind == "key":
                    self._switch(idx, str(e))
                    continue
                raise
            cost = anthropic_cost(resp.get("usage") or {})
            if resp.get("stop_reason") == "refusal":
                raise ClientError("fatal", "refusal", cost_usd=cost)
            if resp.get("stop_reason") == "max_tokens":
                raise ClientError("fatal", "max_tokens 도달", cost_usd=cost)
            u = resp.get("usage") or {}
            return Reply(text=resp.get("text") or "", cost_usd=cost, model=resp.get("model") or self.model_id,
                         tokens_in=u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                         + u.get("cache_creation_input_tokens", 0),
                         tokens_out=u.get("output_tokens", 0))


# ---------- OpenRouter ----------
def _openrouter_transport() -> Callable[[str, dict[str, Any]], tuple[int, dict[str, Any]]]:
    import httpx

    client = httpx.Client(timeout=180)

    def send(api_key: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            r = client.post(OPENROUTER_URL, json=body, headers={"Authorization": f"Bearer {api_key}"})
        except httpx.HTTPError as e:
            raise ClientError("retry", f"연결 실패: {type(e).__name__}") from None
        try:
            data = r.json()
        except ValueError:
            data = {"error": {"code": r.status_code, "message": r.text[:200]}}
        if r.headers.get("retry-after"):
            data["_retry_after"] = r.headers["retry-after"]
        return r.status_code, data

    return send


class OpenRouterClient:
    route = "openrouter"

    def __init__(self, model_id: str, temperature: float | None = 0.0, effort: str = "low", max_tokens: int = 4000,
                 api_key: Callable[[], str | None] = lambda: get_secret("OPENROUTER_API_KEY"),
                 transport: Callable[[str, dict[str, Any]], tuple[int, dict[str, Any]]] | None = None,
                 price: tuple[float, float] | None = None):
        self.model_id, self.temperature, self.effort, self.max_tokens = model_id, temperature, effort, max_tokens
        self.api_key, self.transport = api_key, transport
        self.price = price  # (입력, 출력) 달러/토큰. 응답에 usage.cost가 없을 때만 추정에 쓴다

    def body(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model_id, "max_tokens": self.max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "label", "strict": True, "schema": schema}},
            "reasoning": {"effort": self.effort}, "usage": {"include": True},
            "provider": {"require_parameters": True},
        }
        if self.temperature is not None:
            body["temperature"] = self.temperature
        return body

    def call(self, system: str, user: str, schema: dict[str, Any]) -> Reply:
        if self.transport is None:
            self.transport = _openrouter_transport()
        key = self.api_key()
        if not key:
            raise ClientError("fatal", "OPENROUTER_API_KEY 없음(환경 변수 또는 ~/.config/trendsit/.env)")
        status, data = self.transport(key, self.body(system, user, schema))
        usage = data.get("usage") or {}
        cost = float(usage.get("cost") or 0)
        if not cost and self.price and usage:
            cost = (int(usage.get("prompt_tokens") or 0) * self.price[0]
                    + int(usage.get("completion_tokens") or 0) * self.price[1])
        err = data.get("error")
        code = status
        if err and isinstance(err, dict) and isinstance(err.get("code"), int):
            code = err["code"] if status == 200 else status
        if status != 200 or err:
            msg = (err or {}).get("message", "") if isinstance(err, dict) else str(err)
            ra = data.get("_retry_after")
            kind = "retry" if code == 429 or 500 <= code <= 599 or code == 408 else "fatal"
            raise ClientError(kind, f"HTTP {code}: {str(msg)[:200]}", retry_after=float(ra) if ra else None,
                              cost_usd=cost)
        choice = (data.get("choices") or [{}])[0]
        text = (choice.get("message") or {}).get("content") or ""
        if choice.get("finish_reason") == "length":
            raise ClientError("fatal", "max_tokens 도달", cost_usd=cost)
        return Reply(text=text, tokens_in=int(usage.get("prompt_tokens") or 0),
                     tokens_out=int(usage.get("completion_tokens") or 0), cost_usd=cost,
                     model=data.get("model") or self.model_id)
