import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from backend.core.config import settings

# Approximate USD per 1M tokens (input, output) for cost awareness telemetry
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "claude-3-5-haiku-latest": (0.80, 4.00),
    "claude-3-7-sonnet-latest": (3.00, 15.00),
    "simulator-v1": (0.0, 0.0),
}


def estimate_cost_usd(model: str, tokens_in: int, tokens_out: int) -> float:
    in_rate, out_rate = MODEL_PRICING_PER_1M.get(model, (0.50, 2.00))
    return round((tokens_in * in_rate + tokens_out * out_rate) / 1_000_000, 6)


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    model: str = ""
    provider: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0


class LLMClient:
    """
    Lightweight, first-principles LLM adapter supporting Gemini, OpenAI, Anthropic,
    and an explicit offline Simulator mode. Avoids heavy framework wrappers so
    tool schemas, retries, latency, and cost are directly observable.
    """

    def __init__(self, provider: str | None = None):
        self.provider = provider or settings.active_provider()

    def select_model(self, tier: str = "reasoning") -> str:
        if self.provider == "gemini":
            return settings.gemini_fast_model if tier == "fast" else settings.gemini_reasoning_model
        if self.provider == "openai":
            return settings.openai_fast_model if tier == "fast" else settings.openai_reasoning_model
        if self.provider == "anthropic":
            return settings.anthropic_fast_model if tier == "fast" else settings.anthropic_reasoning_model
        return "simulator-v1"

    def chat_with_tools(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tier: str = "reasoning",
        temperature: float = 0.2,
    ) -> LLMResponse:
        model = self.select_model(tier)
        t0 = time.perf_counter()

        if self.provider == "gemini":
            resp = self._call_gemini(model, system_prompt, messages, tools, temperature)
        elif self.provider == "openai":
            resp = self._call_openai(model, system_prompt, messages, tools, temperature)
        elif self.provider == "anthropic":
            resp = self._call_anthropic(model, system_prompt, messages, tools, temperature)
        else:
            raise RuntimeError("chat_with_tools called on simulator provider directly; use SimulatorDriver.")

        resp.latency_ms = int((time.perf_counter() - t0) * 1000)
        resp.provider = self.provider
        resp.model = model
        resp.cost_usd = estimate_cost_usd(model, resp.tokens_in, resp.tokens_out)
        return resp

    def _post_with_retry(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                with httpx.Client(timeout=60.0) as client:
                    r = client.post(url, headers=headers, json=payload)
                if r.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(0.8 * (2**attempt))
                    continue
                r.raise_for_status()
                return r.json()
            except Exception as exc:
                last_err = exc
                if attempt < 2:
                    time.sleep(0.8 * (2**attempt))
        raise RuntimeError(f"LLM API request failed after retries: {last_err}") from last_err

    def _call_gemini(
        self,
        model: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        temperature: float,
    ) -> LLMResponse:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={settings.gemini_api_key}"
        contents: list[dict[str, Any]] = []
        for m in messages:
            role = "user" if m["role"] in ("user", "tool") else "model"
            if m["role"] == "tool":
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": m["name"],
                                    "response": {"result": m["content"]},
                                }
                            }
                        ],
                    }
                )
            elif m.get("tool_calls"):
                parts = []
                if m.get("content"):
                    parts.append({"text": m["content"]})
                for tc in m["tool_calls"]:
                    parts.append({"functionCall": {"name": tc["name"], "args": tc["arguments"]}})
                contents.append({"role": "model", "parts": parts})
            else:
                contents.append({"role": role, "parts": [{"text": m["content"]}]})

        fn_decls = [
            {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["parameters"],
            }
            for t in tools
        ]

        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {"temperature": temperature},
        }
        if fn_decls:
            payload["tools"] = [{"functionDeclarations": fn_decls}]

        data = self._post_with_retry(url, {"Content-Type": "application/json"}, payload)
        cand = (data.get("candidates") or [{}])[0]
        parts = (cand.get("content") or {}).get("parts") or []
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for idx, p in enumerate(parts):
            if "text" in p:
                text_parts.append(p["text"])
            if "functionCall" in p:
                fc = p["functionCall"]
                tool_calls.append(
                    ToolCall(
                        id=f"gem-{idx}-{fc['name']}",
                        name=fc["name"],
                        arguments=fc.get("args") or {},
                    )
                )
        usage = data.get("usageMetadata") or {}
        return LLMResponse(
            text="\n".join(text_parts).strip(),
            tool_calls=tool_calls,
            tokens_in=int(usage.get("promptTokenCount", 0)),
            tokens_out=int(usage.get("candidatesTokenCount", 0)),
        )

    def _call_openai(
        self,
        model: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        temperature: float,
    ) -> LLMResponse:
        url = f"{settings.openai_base_url}/chat/completions"
        oai_msgs: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for m in messages:
            if m["role"] == "tool":
                oai_msgs.append(
                    {
                        "role": "tool",
                        "tool_call_id": m.get("tool_call_id", "call_0"),
                        "content": json.dumps(m["content"], default=str),
                    }
                )
            elif m.get("tool_calls"):
                oai_msgs.append(
                    {
                        "role": "assistant",
                        "content": m.get("content") or "",
                        "tool_calls": [
                            {
                                "id": tc["id"],
                                "type": "function",
                                "function": {"name": tc["name"], "arguments": json.dumps(tc["arguments"])},
                            }
                            for tc in m["tool_calls"]
                        ],
                    }
                )
            else:
                oai_msgs.append({"role": m["role"], "content": m["content"]})

        oai_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["parameters"],
                },
            }
            for t in tools
        ]

        payload: dict[str, Any] = {
            "model": model,
            "messages": oai_msgs,
            "temperature": temperature,
        }
        if oai_tools:
            payload["tools"] = oai_tools

        headers = {
            "Authorization": f"Bearer {settings.openai_api_key}",
            "Content-Type": "application/json",
        }
        data = self._post_with_retry(url, headers, payload)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        tool_calls: list[ToolCall] = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            tool_calls.append(ToolCall(id=tc.get("id", "call"), name=fn["name"], arguments=args))

        usage = data.get("usage") or {}
        return LLMResponse(
            text=(msg.get("content") or "").strip(),
            tool_calls=tool_calls,
            tokens_in=int(usage.get("prompt_tokens", 0)),
            tokens_out=int(usage.get("completion_tokens", 0)),
        )

    def _call_anthropic(
        self,
        model: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        temperature: float,
    ) -> LLMResponse:
        url = "https://api.anthropic.com/v1/messages"
        ant_msgs: list[dict[str, Any]] = []
        for m in messages:
            if m["role"] == "tool":
                ant_msgs.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": m.get("tool_call_id", "call_0"),
                                "content": json.dumps(m["content"], default=str),
                            }
                        ],
                    }
                )
            elif m.get("tool_calls"):
                blocks: list[dict[str, Any]] = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": m["content"]})
                for tc in m["tool_calls"]:
                    blocks.append(
                        {"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc["arguments"]}
                    )
                ant_msgs.append({"role": "assistant", "content": blocks})
            else:
                ant_msgs.append({"role": m["role"], "content": m["content"]})

        ant_tools = [
            {
                "name": t["name"],
                "description": t["description"],
                "input_schema": t["parameters"],
            }
            for t in tools
        ]
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": 2048,
            "system": system_prompt,
            "messages": ant_msgs,
            "temperature": temperature,
        }
        if ant_tools:
            payload["tools"] = ant_tools

        headers = {
            "x-api-key": settings.anthropic_api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        data = self._post_with_retry(url, headers, payload)
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for blk in data.get("content") or []:
            if blk.get("type") == "text":
                text_parts.append(blk.get("text", ""))
            elif blk.get("type") == "tool_use":
                tool_calls.append(
                    ToolCall(id=blk["id"], name=blk["name"], arguments=blk.get("input") or {})
                )
        usage = data.get("usage") or {}
        return LLMResponse(
            text="\n".join(text_parts).strip(),
            tool_calls=tool_calls,
            tokens_in=int(usage.get("input_tokens", 0)),
            tokens_out=int(usage.get("output_tokens", 0)),
        )
