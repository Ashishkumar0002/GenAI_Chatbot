"""Tavily search. To change provider, replace search() with the same output."""
import httpx

from security.validation import valid_url


def search(query: str, key: str, count: int = 5) -> list[dict]:
    reply = httpx.post("https://api.tavily.com/search", timeout=20,
                       headers={"Authorization": f"Bearer {key}"},
                       json={"query": query[:400], "max_results": count})
    reply.raise_for_status()
    return [{"title": r.get("title", "Source").replace("[", "(").replace("]", ")"),
             "url": r["url"], "content": r.get("content", "")[:1500]}
            for r in reply.json()["results"] if valid_url(r.get("url", ""))]
