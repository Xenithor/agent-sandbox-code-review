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
