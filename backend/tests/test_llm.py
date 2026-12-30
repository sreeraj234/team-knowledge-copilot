import json

import pytest
from app.config import Settings
from app.llm import LLMResponse, generate
from jsonschema import ValidationError


def test_stub_response(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(LLM_PROVIDER="stub"),
    )

    response = generate("Hello")

    assert isinstance(response, LLMResponse)
    assert response.text == "This is a deterministic stub response."
    assert response.input_tokens == 0
    assert response.output_tokens == 0
    assert response.latency_ms == 0.0


def test_stub_is_deterministic(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(LLM_PROVIDER="stub"),
    )

    response_1 = generate("What is the deployment policy?")
    response_2 = generate("What is the deployment policy?")

    assert response_1 == response_2


def test_stub_structured_output(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(LLM_PROVIDER="stub"),
    )

    schema = {
        "type": "object",
        "properties": {
            "answer": {"type": "string"},
            "citations": {
                "type": "array",
                "items": {"type": "string"},
            },
        },
        "required": ["answer", "citations"],
    }

    response = generate("Hello", json_schema=schema)
    payload = json.loads(response.text)

    assert isinstance(payload["answer"], str)
    assert payload["citations"] == []


def test_stub_rejects_incompatible_schema(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(LLM_PROVIDER="stub"),
    )

    schema = {
        "type": "object",
        "properties": {
            "answer": {"type": "integer"},
        },
        "required": ["answer"],
    }

    with pytest.raises(ValidationError):
        generate("Hello", json_schema=schema)
