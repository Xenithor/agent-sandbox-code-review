import json
import os
import time
from contextvars import ContextVar
from pathlib import Path

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import litellm
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

litellm.drop_params = True

USAGE: ContextVar = ContextVar("usage", default=None)


def usage_snapshot():
    """返回当前累计的 usage 列表；未启用追踪时为 None。"""
    return USAGE.get()


def _record_usage(resp, model):
    bucket = USAGE.get()
    if bucket is None:
        return
    u = getattr(resp, "usage", None)
    if u is None:
        return
    hidden = getattr(resp, "_hidden_params", None) or {}
    bucket.append({
        "model": model,
        "prompt_tokens": getattr(u, "prompt_tokens", 0) or 0,
        "completion_tokens": getattr(u, "completion_tokens", 0) or 0,
        "total_tokens": getattr(u, "total_tokens", 0) or 0,
        "cost": hidden.get("response_cost"),
        "latency_ms": hidden.get("_response_ms"),
    })

ROLE_MODEL = {
    "reviewer": os.getenv("MODEL_REVIEWER", "qwen3.8-flash"),
    "verifier": os.getenv("MODEL_VERIFIER", "qwen3.8-flash"),
    "summarizer": os.getenv("MODEL_SUMMARIZER", "qwen3.8-flash"),
    "judge": os.getenv("MODEL_JUDGE", "qwen3.8-flash"),
}

FALLBACK_MODEL = os.getenv("MODEL_FALLBACK", "qwen-plus")

PROVIDERS = {
    "deepseek": {
        "prefix": "deepseek/",
        "api_key": os.getenv("DEEPSEEK_API_KEY"),
        "api_base": os.getenv("DEEPSEEK_BASE_URL"),
    },
    "zhipu": {
        "prefix": "openai/",
        "api_key": os.getenv("ZHIPU_API_KEY"),
        "api_base": os.getenv("ZHIPU_BASE_URL", "https://open.bigmodel.cn/api/paas/v4"),
    },
    "openrouter": {
        "prefix": "openai/",
        "api_key": os.getenv("OPENROUTER_API_KEY"),
        "api_base": os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
    },
    "dashscope": {
        "prefix": "openai/",
        "api_key": os.getenv("DASHSCOPE_API_KEY"),
        "api_base": os.getenv("DASHSCOPE_BASE_URL"),
    },
}

NO_TEMPERATURE = ("reasoner",)
NO_TOOLS = ()


def _provider_for(model):
    if model.startswith("deepseek"):
        return "deepseek"
    if model.startswith("glm"):
        return "zhipu"
    if "/" in model:
        return "openrouter"
    return "dashscope"


def _call(model, messages, tools=None, temperature=0.0, force_tool=True):
    provider = PROVIDERS[_provider_for(model)]
    kwargs = {
        "model": provider["prefix"] + model,
        "messages": messages,
        "api_key": provider["api_key"],
        "api_base": provider["api_base"],
        "timeout": 120,
    }
    if not any(tag in model for tag in NO_TEMPERATURE):
        kwargs["temperature"] = temperature
    if tools:
        kwargs["tools"] = tools
        if force_tool:
            kwargs["tool_choice"] = {"type": "function", "function": {"name": tools[0]["function"]["name"]}}
        else:
            kwargs["tool_choice"] = "auto"
    resp = litellm.completion(**kwargs)
    _record_usage(resp, model)
    return resp


MODEL_RETRIES = 3


def _call_with_retry(model, messages, tools, temperature, force_tool,
                     retries=MODEL_RETRIES):
    """同一模型先重试，限流和 SSL EOF 这类瞬时错误通常重试即可恢复。"""
    last = None
    for attempt in range(retries + 1):
        try:
            return _call(model, messages, tools, temperature, force_tool)
        except Exception as exc:
            last = exc
            if attempt < retries:
                wait = 2 ** attempt
                print(f"[重试 {attempt + 1}/{retries}] {model} "
                      f"{type(exc).__name__}: {str(exc)[:60]}，{wait}s 后再试")
                time.sleep(wait)
    raise last


def _call_with_fallback(model, messages, tools=None, temperature=0.0, force_tool=True):
    try:
        return _call_with_retry(model, messages, tools, temperature, force_tool), model
    except Exception as exc:
        if model == FALLBACK_MODEL:
            raise
        print(f"[降级] {model} 连续 {MODEL_RETRIES + 1} 次失败"
              f"（{type(exc).__name__}: {str(exc)[:80]}）→ {FALLBACK_MODEL}")
        return _call(FALLBACK_MODEL, messages, tools, temperature, force_tool), FALLBACK_MODEL


def complete(role, messages, temperature=0.0):
    resp, _ = _call_with_fallback(ROLE_MODEL[role], messages, temperature=temperature)
    return resp.choices[0].message.content


def _tool_schema(schema):
    return [{
        "type": "function",
        "function": {
            "name": "emit",
            "description": "按给定结构输出结果",
            "parameters": schema.model_json_schema(),
        },
    }]


def _parse_json(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    return json.loads(text)


def structured(role, messages, schema, max_retries=2):
    model = ROLE_MODEL[role]
    tools = _tool_schema(schema)
    supports_tools = not any(tag in model for tag in NO_TOOLS)

    if not supports_tools:
        messages = messages + [{
            "role": "user",
            "content": "只输出符合以下 JSON Schema 的 JSON 对象，不要解释：\n"
                       + json.dumps(schema.model_json_schema(), ensure_ascii=False),
        }]

    last_error = None
    for attempt in range(max_retries + 1):
        temperature = 0.0 if attempt == 0 else 0.5
        try:
            resp, used = _call_with_fallback(model, messages, tools if supports_tools else None, temperature)
            message = resp.choices[0].message
            if supports_tools and message.tool_calls:
                call = message.tool_calls[0]
                if call.function.name != "emit":
                    raise ValueError(f"模型返回了 {call.function.name} 而非 emit")
                raw = call.function.arguments
            else:
                raw = message.content
            return schema.model_validate(_parse_json(raw)), used
        except Exception as exc:
            last_error = exc
            print(f"[重试 {attempt + 1}/{max_retries}] {type(exc).__name__}: {exc}")

    raise RuntimeError(f"结构化输出在 {max_retries + 1} 次尝试后仍失败：{last_error}")
