from types import SimpleNamespace

import pytest

from src import models
from src.schemas import VerifyOutput

MESSAGES = [{"role": "user", "content": "test"}]


def response(message):
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def tool_message(name, arguments):
    call = SimpleNamespace(function=SimpleNamespace(name=name, arguments=arguments))
    return SimpleNamespace(tool_calls=[call], content=None)


def test_structured_parses_emit_tool_call(monkeypatch):
    payload = '{"decisions": [{"index": 0, "verdict": "confirmed", "reason": "ok"}]}'
    monkeypatch.setattr(
        models, "_call_with_fallback",
        lambda *args, **kwargs: (response(tool_message("emit", payload)), "fake"),
    )
    out, used = models.structured("verifier", MESSAGES, VerifyOutput)
    assert used == "fake"
    assert out.decisions[0].verdict == "confirmed"


def test_structured_parses_plain_json_content(monkeypatch):
    message = SimpleNamespace(tool_calls=None, content='{"decisions": []}')
    monkeypatch.setattr(
        models, "_call_with_fallback",
        lambda *args, **kwargs: (response(message), "fake"),
    )
    out, _ = models.structured("verifier", MESSAGES, VerifyOutput)
    assert out.decisions == []


def test_structured_rejects_other_tool_names(monkeypatch):
    attempts = []

    def fake_call(*args, **kwargs):
        attempts.append(1)
        call = tool_message("read_file", '{"path": "eval/expectations.json"}')
        return response(call), "fake"

    monkeypatch.setattr(models, "_call_with_fallback", fake_call)
    with pytest.raises(RuntimeError):
        models.structured("verifier", MESSAGES, VerifyOutput)
    assert len(attempts) == 3


def test_retry_recovers_without_fallback(monkeypatch):
    calls = []

    def flaky(model, *args, **kwargs):
        calls.append(model)
        if len(calls) < models.MODEL_RETRIES + 1:
            raise ConnectionError("SSL EOF")
        return response(SimpleNamespace(tool_calls=None, content="ok"))

    monkeypatch.setattr(models, "_call", flaky)
    resp, used = models._call_with_fallback("deepseek-chat", MESSAGES)
    assert used == "deepseek-chat"
    assert len(calls) == models.MODEL_RETRIES + 1


def test_falls_back_after_retries_exhausted(monkeypatch):
    calls = []

    def always_fail(model, *args, **kwargs):
        calls.append(model)
        if model == models.FALLBACK_MODEL:
            return response(SimpleNamespace(tool_calls=None, content="fallback"))
        raise ConnectionError("SSL EOF")

    monkeypatch.setattr(models, "_call", always_fail)
    resp, used = models._call_with_fallback("deepseek-chat", MESSAGES)
    assert used == models.FALLBACK_MODEL
    assert calls.count("deepseek-chat") == models.MODEL_RETRIES + 1


def test_fallback_model_failure_raises(monkeypatch):
    monkeypatch.setattr(models, "_call", lambda *a, **k: (_ for _ in ()).throw(ConnectionError("down")))
    with pytest.raises(ConnectionError):
        models._call_with_fallback(models.FALLBACK_MODEL, MESSAGES)
