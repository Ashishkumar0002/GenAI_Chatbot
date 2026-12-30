"""Operator-approved model locations; remote connections pin a checked public IP."""
import ipaddress
import socket
from urllib.parse import urlsplit

import httpx
import config


def _parts(url):
    if not isinstance(url, str) or any(ord(c) < 33 for c in url) or "\\" in url:
        raise ValueError("Invalid provider URL")
    p = urlsplit(url)
    if (p.scheme not in ("http", "https") or not p.hostname or p.username is not None
            or p.password is not None or p.query or p.fragment or "%" in p.netloc
            or "%" in p.path or any(x in (".", "..") for x in p.path.split("/"))):
        raise ValueError("Invalid provider URL")
    _ = p.port
    return p


def approved_url(url, provider):
    key = {"Ollama": "OLLAMA_BASE_URL", "OpenAI-compatible": "OPENAI_BASE_URL"}[provider]
    allowed = config.get(key).rstrip("/")
    if url.rstrip("/") != allowed:
        raise ValueError("Provider URL is not operator-approved")
    p = _parts(allowed)
    if p.scheme != "https" and not _local(p, provider):
        raise ValueError("Remote providers require HTTPS")
    _resolve(p, provider)
    return allowed


def _local(p, provider):
    if config.get("GENAI_MODE") != "local" or provider != "Ollama":
        return False
    return p.hostname in ("localhost", "127.0.0.1", "::1")


def _resolve(p, provider):
    # Explicit localhost is mapped to a literal, not trusted DNS.
    if _local(p, provider):
        return "127.0.0.1" if p.hostname == "localhost" else p.hostname
    if p.hostname == "localhost" or "." not in p.hostname:
        raise ValueError("Private/internal providers are blocked")
    addresses = {item[4][0] for item in socket.getaddrinfo(
        p.hostname, p.port or 443, type=socket.SOCK_STREAM)}
    if not addresses or any(not ipaddress.ip_address(ip).is_global
                            or ipaddress.ip_address(ip).is_multicast
                            or getattr(ipaddress.ip_address(ip), 'is_site_local', False)
                            or getattr(ipaddress.ip_address(ip), 'ipv4_mapped', None) is not None
                            for ip in addresses):
        raise ValueError("Private/internal providers are blocked")
    return sorted(addresses)[0]


class ApprovedTransport(httpx.BaseTransport):
    def __init__(self, url, provider):
        self.base = approved_url(url, provider)
        self.provider = provider
        # Only one approved host per transport; no cross-host connection reuse.
        self.transport = httpx.HTTPTransport(trust_env=False, retries=0)

    def handle_request(self, request):
        p = _parts(self.base)
        routes = ("/api/tags", "/api/chat") if self.provider == "Ollama" else ("/chat/completions",)
        if str(request.url) not in {self.base + path for path in routes}:
            raise ValueError("Unexpected provider request")
        ip = _resolve(p, self.provider)
        headers = request.headers.copy()
        headers["Host"] = p.netloc
        # Connect to the exact vetted IP; TLS still authenticates the approved
        # hostname via SNI. HTTPX/httpcore forward this request extension.
        pinned = httpx.Request(request.method, request.url.copy_with(host=ip),
            headers=headers, stream=request.stream,
            extensions={**request.extensions, "sni_hostname": p.hostname})
        response = self.transport.handle_request(pinned)
        if 300 <= response.status_code < 400:
            response.close()
            raise ValueError("Provider redirects are not allowed")
        return response

    def close(self):
        self.transport.close()


def provider_client(url, provider, timeout):
    return httpx.Client(transport=ApprovedTransport(url, provider), timeout=timeout,
                        follow_redirects=False, trust_env=False)
