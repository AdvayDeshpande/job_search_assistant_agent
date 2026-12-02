"""
Thin wrapper around the RouteLLM (OpenAI-compatible) API.

Everything LLM-related goes through this one module, so switching provider
later only means changing the three values in `.env`.

Lesson learned while building this: even when you ask for JSON
(`response_format={"type": "json_object"}`), some models behind the router
wrap the answer in ```json ... ``` fences. So we never trust the raw text:
`parse_json()` strips fences and extracts the outermost {...} object.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()


class LLMError(RuntimeError):
    """Raised when the LLM call fails or returns something we can't parse."""


@lru_cache(maxsize=1)
def get_client() -> OpenAI:
    """Create the API client once and reuse it (lru_cache makes this a singleton)."""
    try:
        return OpenAI(api_key=os.environ["LLM_API_KEY"], base_url=os.environ["LLM_BASE_URL"])
    except KeyError as missing:
        raise LLMError(f"Missing {missing} in .env") from None


def model_name() -> str:
    return os.environ.get("LLM_MODEL", "route-llm")


def parse_json(text: str) -> dict:
    """Turn an LLM reply into a dict, tolerating ```json fences and chatter around it."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Fallback: grab everything between the first "{" and the last "}".
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                pass
    raise LLMError(f"Could not parse JSON from model reply:\n{text[:500]}")


def chat_json(system: str, user: str, retries: int = 1) -> tuple[dict, str]:
    """
    Send a system + user prompt, return (parsed_json, model_that_answered).

    temperature=0 makes answers as repeatable as possible, which matters when
    you want to compare analyses across jobs. One retry covers the occasional
    malformed reply.
    """
    last_error: Exception | None = None
    for _ in range(retries + 1):
        try:
            response = get_client().chat.completions.create(
                model=model_name(),
                temperature=0,
                response_format={"type": "json_object"},
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            )
            return parse_json(response.choices[0].message.content or ""), response.model
        except LLMError as exc:
            last_error = exc
        except Exception as exc:  # network / auth / rate-limit errors from the SDK
            raise LLMError(f"LLM request failed: {exc}") from exc
    raise LLMError(str(last_error))