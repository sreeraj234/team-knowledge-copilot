import json
from dataclasses import dataclass

from jsonschema import validate

from app.config import get_settings


@dataclass(frozen=True)
class LLMResponse:
    text: str
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: float


def generate(
    prompt: str,
    json_schema: dict | None = None,
) -> LLMResponse:

    provider = get_settings().llm_provider

    if provider == "stub":
        return _generate_stub(prompt, json_schema)

    raise NotImplementedError(f"Provider '{provider}' is not implemented yet.")


def _generate_stub(
    prompt: str,
    json_schema: dict | None = None,
) -> LLMResponse:

    text = "This is a deterministic stub response."

    if json_schema is not None:
        payload = {
            "answer": text,
            "citations": [],
        }

        validate(instance=payload, schema=json_schema)

        text = json.dumps(payload)

    return LLMResponse(
        text=text,
        input_tokens=0,
        output_tokens=0,
        latency_ms=0.0,
    )
