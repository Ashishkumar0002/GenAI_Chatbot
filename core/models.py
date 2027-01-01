"""One streaming interface for Ollama and OpenAI-compatible APIs."""
import json
from collections.abc import Iterator

import httpx
import openai
from security.provider_urls import approved_url, provider_client


def list_ollama_models(url: str) -> list[str]:
    base = approved_url(url, "Ollama")
    with provider_client(base, "Ollama", 5) as http:
        reply = http.get(f"{base}/api/tags")
        reply.raise_for_status()
        return [m["name"] for m in reply.json()["models"]]


def stream_chat(cfg: dict, messages: list[dict]) -> Iterator[str]:
    """Yield the answer piece by piece. cfg["provider"] picks the backend."""
    base = approved_url(cfg["url"], cfg["provider"])
    if cfg["provider"] == "Ollama":
        body = {"model": cfg["model"], "messages": messages, "stream": True,
                "options": {"temperature": cfg["temperature"],
                            "num_predict": cfg["max_tokens"], "num_ctx": cfg.get("context_tokens", 8192)}}
        url = f"{base}/api/chat"
        # Ollama streams one JSON object per line.
        with provider_client(base, "Ollama", 120) as http, http.stream("POST", url, json=body) as reply:
            reply.raise_for_status()
            for line in reply.iter_lines():
                data = json.loads(line or "{}")
                if "error" in data:
                    raise RuntimeError("Ollama error")
                yield data.get("message", {}).get("content", "")
        return

    with provider_client(base, cfg["provider"], 60) as http:
        client = openai.OpenAI(base_url=base, api_key=cfg["key"] or "none",
                               timeout=60, max_retries=1, http_client=http)
        args = {"model": cfg["model"], "messages": messages, "stream": True}
        # Never retry a rejected request without the configured output cap.
        stream = client.chat.completions.create(
            **args, temperature=cfg["temperature"], max_tokens=cfg["max_tokens"])
        for chunk in stream:
            if chunk.choices:
                yield chunk.choices[0].delta.content or ""


def friendly_error(error: Exception) -> str:
    """Never show raw errors: they can contain keys or internal details."""
    if isinstance(error, ValueError):
        return "Provider URL is not allowed or returned a redirect."
    status = getattr(getattr(error, "response", None), "status_code", None)
    known = {400: "Provider rejected the request or token limit. Choose a compatible model or lower the limit.", 401: "Invalid API key.", 403: "Access denied. Check your API key.",
             404: "Model or API URL not found.",
             429: "Rate limit or quota exceeded. Try again later."}
    if status in known:
        return known[status]
    if isinstance(error, (httpx.TimeoutException, openai.APITimeoutError)):
        return "The request timed out."
    if isinstance(error, (httpx.ConnectError, openai.APIConnectionError)):
        return "Cannot connect. Check the URL, your internet, or run `ollama serve`."
    return "The model request failed. Check the model name and settings."
