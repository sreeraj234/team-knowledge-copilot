import json
from dataclasses import dataclass
from time import perf_counter

import httpx
from google import genai
from google.genai import errors, types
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

    if provider == "gemini":
        return _generate_gemini(prompt, json_schema)

    if provider == "local":
        return _generate_local(prompt, json_schema)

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


def _generate_gemini(
    prompt: str,
    json_schema: dict | None = None,
) -> LLMResponse:

    settings = get_settings()

    if not settings.gemini_api_key:
        raise ValueError("GEMINI_API_KEY is not configured.")

    if not settings.gemini_model:
        raise ValueError("GEMINI_MODEL is not configured.")

    config = None

    if json_schema is not None:
        config = {
            "response_mime_type": "application/json",
            "response_json_schema": json_schema,
        }

    retry_options = types.HttpRetryOptions(
        attempts=4,
        initial_delay=1.0,
        max_delay=8.0,
        exp_base=2.0,
        jitter=0.5,
        http_status_codes=[429],
    )

    client = genai.Client(
        api_key=settings.gemini_api_key,
        http_options=types.HttpOptions(
            retry_options=retry_options,
            timeout=30000,
        ),
    )

    try:
        start = perf_counter()

        response = client.models.generate_content(
            model=settings.gemini_model,
            contents=prompt,
            config=config,
        )

        latency_ms = (perf_counter() - start) * 1000

    except errors.APIError as exc:
        if exc.code == 429:
            raise RuntimeError(
                "Gemini rate limit or quota exceeded after retries."
            ) from exc

        raise

    finally:
        client.close()

    text = response.text

    if not text or not text.strip():
        raise ValueError("Gemini returned no text.")

    if json_schema is not None:
        validate(
            instance=json.loads(text),
            schema=json_schema,
        )

    usage = response.usage_metadata

    return LLMResponse(
        text=text,
        input_tokens=usage.prompt_token_count if usage else None,
        output_tokens=usage.candidates_token_count if usage else None,
        latency_ms=latency_ms,
    )


def _generate_local(
    prompt: str,
    json_schema: dict | None = None,
) -> LLMResponse:

    settings = get_settings()

    url = f"{settings.local_llm_base_url.rstrip('/')}/api/generate"

    payload = {
        "model": settings.local_llm_model,
        "prompt": prompt,
        "stream": False,
    }

    if json_schema is not None:
        payload["format"] = json_schema

    start = perf_counter()

    try:
        response = httpx.post(
            url,
            json=payload,
            timeout=settings.local_llm_timeout,
        )

        response.raise_for_status()

    except httpx.TimeoutException as exc:
        raise RuntimeError("Local LLM request timed out.") from exc

    except httpx.HTTPError as exc:
        raise RuntimeError("Local LLM request failed.") from exc

    latency_ms = (perf_counter() - start) * 1000

    data = response.json()
    text = data["response"]

    if json_schema is not None:
        validate(
            instance=json.loads(text),
            schema=json_schema,
        )

    return LLMResponse(
        text=text,
        input_tokens=data.get("prompt_eval_count"),
        output_tokens=data.get("eval_count"),
        latency_ms=latency_ms,
    )
