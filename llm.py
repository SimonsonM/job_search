"""Shared local-LLM (Ollama, OpenAI-compatible) chat helper."""

import json
import logging
import urllib.error
import urllib.request

import config

logger = logging.getLogger(__name__)


def chat(messages: list[dict], timeout: int = 180) -> str:
    url = f"{config.OLLAMA_BASE_URL.rstrip('/')}/chat/completions"
    payload = {
        "model": config.OLLAMA_MODEL,
        "messages": messages,
        "stream": False,
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.load(response)
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Ollama request failed: {exc}") from exc

    if "error" in body:
        raise RuntimeError(
            f"Ollama error (is OLLAMA_MODEL={config.OLLAMA_MODEL!r} pulled?):"
            f" {body['error']}"
        )

    try:
        return body["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"Unexpected Ollama response: {body}") from exc