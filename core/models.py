"""One streaming interface for Ollama and OpenAI-compatible APIs."""
import json
from collections.abc import Iterator

import httpx
import openai


def list_ollama_models(url: str) -> list[str]:
    reply = httpx.get(f"{url.rstrip('/')}/api/tags", timeout=5)
    reply.raise_for_status()
    return [m["name"] for m in reply.json()["models"]]


def stream_chat(cfg: dict, messages: list[dict]) -> Iterator[str]:
    """Yield the answer piece by piece. cfg["provider"] picks the backend."""
    if cfg["provider"] == "Ollama":
        body = {"model": cfg["model"], "messages": messages, "stream": True,
                "options": {"temperature": cfg["temperature"],
                            "num_predict": cfg["max_tokens"]}}
        url = f"{cfg['url'].rstrip('/')}/api/chat"
        # Ollama streams one JSON object per line.
        with httpx.stream("POST", url, json=body, timeout=120) as reply:
            reply.raise_for_status()
            for line in reply.iter_lines():
                data = json.loads(line or "{}")
                if "error" in data:
                    raise RuntimeError("Ollama error")
                yield data.get("message", {}).get("content", "")
        return

    client = openai.OpenAI(base_url=cfg["url"], api_key=cfg["key"] or "none",
                           timeout=60, max_retries=1)
    args = {"model": cfg["model"], "messages": messages, "stream": True}
    try:
        stream = client.chat.completions.create(
            **args, temperature=cfg["temperature"], max_tokens=cfg["max_tokens"])
    except openai.BadRequestError:
        # Some models reject these settings, so retry with provider defaults.
        stream = client.chat.completions.create(**args)
    for chunk in stream:
        if chunk.choices:
            yield chunk.choices[0].delta.content or ""


def friendly_error(error: Exception) -> str:
    """Never show raw errors: they can contain keys or internal details."""
    status = getattr(getattr(error, "response", None), "status_code", None)
    known = {401: "Invalid API key.", 403: "Access denied. Check your API key.",
             404: "Model or API URL not found.",
             429: "Rate limit or quota exceeded. Try again later."}
    if status in known:
        return known[status]
    if isinstance(error, (httpx.TimeoutException, openai.APITimeoutError)):
        return "The request timed out."
    if isinstance(error, (httpx.ConnectError, openai.APIConnectionError)):
        return "Cannot connect. Check the URL, your internet, or run `ollama serve`."
    return "The model request failed. Check the model name and settings."
