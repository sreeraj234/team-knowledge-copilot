import json
from unittest.mock import MagicMock

import pytest
from app.config import Settings
from app.llm import LLMResponse, generate
from google.genai import errors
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


def test_gemini_response(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(
            LLM_PROVIDER="gemini",
            GEMINI_API_KEY="fake-test-key",
            GEMINI_MODEL="test-model",
        ),
    )

    mock_client = MagicMock()

    mock_response = MagicMock()
    mock_response.text = "Manager approval is required."
    mock_response.usage_metadata.prompt_token_count = 25
    mock_response.usage_metadata.candidates_token_count = 12

    mock_client.models.generate_content.return_value = mock_response

    mock_client_factory = MagicMock(return_value=mock_client)

    monkeypatch.setattr(
        "app.llm.genai.Client",
        mock_client_factory,
    )

    response = generate("What is the deployment policy?")

    assert response.text == "Manager approval is required."
    assert response.input_tokens == 25
    assert response.output_tokens == 12
    assert response.latency_ms >= 0

    mock_client.models.generate_content.assert_called_once_with(
        model="test-model",
        contents="What is the deployment policy?",
        config=None,
    )

    mock_client.close.assert_called_once()

    # Verify retry configuration
    http_options = mock_client_factory.call_args.kwargs["http_options"]

    assert http_options.timeout == 30000
    assert http_options.retry_options.attempts == 4
    assert http_options.retry_options.initial_delay == 1.0
    assert http_options.retry_options.exp_base == 2.0
    assert http_options.retry_options.http_status_codes == [429]


def test_gemini_missing_api_key(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(
            LLM_PROVIDER="gemini",
            GEMINI_API_KEY="",
            GEMINI_MODEL="test-model",
        ),
    )

    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        generate("Hello")


def test_gemini_rate_limit_exhausted(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(
            LLM_PROVIDER="gemini",
            GEMINI_API_KEY="fake-test-key",
            GEMINI_MODEL="test-model",
        ),
    )

    mock_client = MagicMock()

    mock_client.models.generate_content.side_effect = errors.ClientError(
        429,
        {
            "error": {
                "code": 429,
                "message": "Quota exceeded",
                "status": "RESOURCE_EXHAUSTED",
            }
        },
    )

    monkeypatch.setattr(
        "app.llm.genai.Client",
        lambda **kwargs: mock_client,
    )

    with pytest.raises(RuntimeError, match="quota exceeded"):
        generate("Hello")

    mock_client.close.assert_called_once()


def test_local_response(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(
            LLM_PROVIDER="local",
            LOCAL_LLM_BASE_URL="http://localhost:11434",
            LOCAL_LLM_MODEL="test-model",
            LOCAL_LLM_TIMEOUT=120.0,
        ),
    )

    mock_response = MagicMock()
    mock_response.json.return_value = {
        "response": "Manager approval is required.",
        "prompt_eval_count": 25,
        "eval_count": 8,
    }

    mock_post = MagicMock(return_value=mock_response)

    monkeypatch.setattr(
        "app.llm.httpx.post",
        mock_post,
    )

    response = generate("What is the deployment policy?")

    assert isinstance(response, LLMResponse)
    assert response.text == "Manager approval is required."
    assert response.input_tokens == 25
    assert response.output_tokens == 8
    assert response.latency_ms >= 0

    mock_post.assert_called_once_with(
        "http://localhost:11434/api/generate",
        json={
            "model": "test-model",
            "prompt": "What is the deployment policy?",
            "stream": False,
        },
        timeout=120.0,
    )

    mock_response.raise_for_status.assert_called_once()


def test_local_connection_error(monkeypatch):
    import httpx

    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(LLM_PROVIDER="local"),
    )

    mock_post = MagicMock(side_effect=httpx.ConnectError("Connection refused"))

    monkeypatch.setattr("app.llm.httpx.post", mock_post)

    with pytest.raises(RuntimeError, match="Local LLM request failed"):
        generate("Hello")

    mock_post.assert_called_once()


def test_local_timeout(monkeypatch):
    import httpx

    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(LLM_PROVIDER="local"),
    )

    mock_post = MagicMock(side_effect=httpx.ReadTimeout("Request timed out"))

    monkeypatch.setattr("app.llm.httpx.post", mock_post)

    with pytest.raises(RuntimeError, match="Local LLM request timed out"):
        generate("Hello")

    mock_post.assert_called_once()


def test_local_structured_output(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(LLM_PROVIDER="local"),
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

    payload = {
        "answer": "Manager approval is required.",
        "citations": ["DOC-001"],
    }

    mock_response = MagicMock()
    mock_response.json.return_value = {
        "response": json.dumps(payload),
        "prompt_eval_count": 40,
        "eval_count": 20,
    }

    mock_post = MagicMock(return_value=mock_response)
    monkeypatch.setattr("app.llm.httpx.post", mock_post)

    response = generate("Hello", json_schema=schema)

    assert json.loads(response.text) == payload
    assert mock_post.call_args.kwargs["json"]["format"] == schema


def test_local_rejects_invalid_schema_response(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(LLM_PROVIDER="local"),
    )

    schema = {
        "type": "object",
        "properties": {
            "answer": {"type": "string"},
        },
        "required": ["answer"],
    }

    mock_response = MagicMock()
    mock_response.json.return_value = {
        "response": '{"answer": 123}',
    }

    mock_post = MagicMock(return_value=mock_response)
    monkeypatch.setattr("app.llm.httpx.post", mock_post)

    with pytest.raises(ValidationError):
        generate("Hello", json_schema=schema)


def test_gemini_structured_output(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(
            LLM_PROVIDER="gemini",
            GEMINI_API_KEY="fake-test-key",
            GEMINI_MODEL="test-model",
        ),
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

    payload = {
        "answer": "Manager approval is required.",
        "citations": ["DOC-001"],
    }

    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.text = json.dumps(payload)
    mock_response.usage_metadata.prompt_token_count = 40
    mock_response.usage_metadata.candidates_token_count = 20

    mock_client.models.generate_content.return_value = mock_response

    monkeypatch.setattr(
        "app.llm.genai.Client",
        lambda **kwargs: mock_client,
    )

    response = generate("Hello", json_schema=schema)

    assert json.loads(response.text) == payload
    assert response.input_tokens == 40
    assert response.output_tokens == 20

    config = mock_client.models.generate_content.call_args.kwargs["config"]

    if not isinstance(config, dict):
        config = config.model_dump()

    assert config["response_mime_type"] == "application/json"
    assert config["response_json_schema"] == schema

    mock_client.close.assert_called_once()


def test_gemini_rejects_invalid_schema_response(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(
            LLM_PROVIDER="gemini",
            GEMINI_API_KEY="fake-test-key",
            GEMINI_MODEL="test-model",
        ),
    )

    schema = {
        "type": "object",
        "properties": {
            "answer": {"type": "string"},
        },
        "required": ["answer"],
    }

    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.text = '{"answer": 123}'
    mock_response.usage_metadata.prompt_token_count = 10
    mock_response.usage_metadata.candidates_token_count = 5

    mock_client.models.generate_content.return_value = mock_response

    monkeypatch.setattr(
        "app.llm.genai.Client",
        lambda **kwargs: mock_client,
    )

    with pytest.raises(ValidationError):
        generate("Hello", json_schema=schema)

    mock_client.close.assert_called_once()


def test_gemini_missing_token_metadata(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(
            LLM_PROVIDER="gemini",
            GEMINI_API_KEY="fake-test-key",
            GEMINI_MODEL="test-model",
        ),
    )

    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.text = "Hello"
    mock_response.usage_metadata = None

    mock_client.models.generate_content.return_value = mock_response

    monkeypatch.setattr(
        "app.llm.genai.Client",
        lambda **kwargs: mock_client,
    )

    response = generate("Hello")

    assert response.text == "Hello"
    assert response.input_tokens is None
    assert response.output_tokens is None

    mock_client.close.assert_called_once()


def test_local_missing_token_metadata(monkeypatch):
    monkeypatch.setattr(
        "app.llm.get_settings",
        lambda: Settings(LLM_PROVIDER="local"),
    )

    mock_response = MagicMock()
    mock_response.json.return_value = {
        "response": "Hello",
    }

    mock_post = MagicMock(return_value=mock_response)
    monkeypatch.setattr("app.llm.httpx.post", mock_post)

    response = generate("Hello")

    assert response.text == "Hello"
    assert response.input_tokens is None
    assert response.output_tokens is None
