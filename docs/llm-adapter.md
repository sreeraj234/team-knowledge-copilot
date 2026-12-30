# LLM Provider Adapter

## Overview

The LLM adapter provides a provider-independent interface
for text generation and structured JSON output.

Implemented in `backend/app/llm.py`, the adapter supports:

- Stub: deterministic responses for offline development and CI.
- Gemini: cloud-based inference through the Google GenAI SDK.
- Local: local inference through the Ollama REST API.

The calling application does not need to know which provider
is being used.

## Interface

```python
from app.llm import generate

response = generate("What is the deployment policy?")
```

The response contains:

| Field | Description |
| --- | --- |
| text | Generated response |
| input_tokens | Input token count, or None if unavailable |
| output_tokens | Output token count, or None if unavailable |
| latency_ms | End-to-end generation latency in milliseconds |

## Configuration

Provider selection is controlled through environment variables.

| Variable | Description |
| --- | --- |
| LLM_PROVIDER | stub, gemini, or local |
| GEMINI_API_KEY | Gemini API credentials |
| GEMINI_MODEL | Gemini model identifier |
| LOCAL_LLM_BASE_URL | Ollama server address |
| LOCAL_LLM_MODEL | Local model identifier |
| LOCAL_LLM_TIMEOUT | Local HTTP timeout in seconds |

See `.env.example` for the configuration template.

Store credentials in `.env`, which must not be committed.

## Stub Provider

The stub is the default provider and requires no external
services or API credentials.

```dotenv
LLM_PROVIDER=stub
```

It returns deterministic text, zero token counts, and zero
latency. For structured output, it returns a predefined
answer-and-citations object and validates it against the
supplied JSON schema.

It does not generate arbitrary schema-specific responses.

## Gemini Provider

Configure the following variables in `.env`:

```dotenv
LLM_PROVIDER=gemini
GEMINI_API_KEY=your-api-key
GEMINI_MODEL=your-model-name
```

The Gemini provider supports structured output, token usage
reporting, latency tracking, and bounded HTTP 429 retries.

Exhausted rate-limit or quota retries result in a clear error.
The SDK client is closed after use.

### Data Privacy

Gemini's free tier must only be used with synthetic or
public data in this project.

Do not send confidential organizational documents, personal
information, credentials, or sensitive retrieved content to
this provider.

This restriction is an application usage policy and is not
automatically enforced by the adapter.

Use an appropriately configured local provider for sensitive
development workloads.

## Local Provider (Ollama)

Install and start Ollama on the host machine.

Download a model if one is not already available:

```bash
ollama pull mistral
```

For Ollama running on the same machine as the backend:

```dotenv
LLM_PROVIDER=local
LOCAL_LLM_BASE_URL=http://localhost:11434
LOCAL_LLM_MODEL=mistral:latest
LOCAL_LLM_TIMEOUT=120
```

For a Docker Desktop development container communicating
with Ollama on the host:

```dotenv
LLM_PROVIDER=local
LOCAL_LLM_BASE_URL=http://host.docker.internal:11434
LOCAL_LLM_MODEL=mistral:latest
LOCAL_LLM_TIMEOUT=120
```

Check connectivity from the development container:

```bash
curl http://host.docker.internal:11434/api/tags
```

The local provider handles connection failures, HTTP errors,
and request timeouts. It reports token usage when available.

## Structured Output

A caller can optionally provide a JSON schema:

```python
from app.llm import generate
import json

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

response = generate(
    "Return an answer and citations.",
    json_schema=schema,
)

payload = json.loads(response.text)
```

Structured responses are validated using jsonschema.
Malformed JSON or schema-invalid responses raise an error.

Schema validation checks response structure, not factual
accuracy or citation correctness.

## Testing

Run the offline adapter unit tests:

```bash
pytest backend/tests/test_llm.py -v
```

Run the complete backend regression suite:

```bash
pytest backend -q
```

The unit tests mock external provider calls and do not
require Gemini credentials or a running Ollama server.

For live smoke tests from the repository root:

```bash
LLM_PROVIDER=gemini PYTHONPATH=backend python -c "from app.llm import generate; print(generate('Hello World'))"

LLM_PROVIDER=local PYTHONPATH=backend python -c "from app.llm import generate; print(generate('Hello World'))"
```

Live tests require the corresponding provider configuration.

## Limitations

- Model quality and latency vary between providers.
- Token counts are not directly comparable across tokenizers.
- Local inference performance depends on hardware and model size.
- The stub does not perform actual inference.
- Provider failures are surfaced to the caller; there is no
  automatic fallback to another provider.
- The adapter does not perform retrieval, authorization,
  grounding verification, or citation verification.
- Gemini retry configuration and exhausted-quota handling
  are unit tested; actual rate limits were not deliberately
  triggered during live smoke testing.
