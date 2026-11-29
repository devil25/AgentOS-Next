"""Conservative identification and failure classification for browser-hosted AI providers.

This module deliberately does not submit prompts or execute tools. It is the
provider boundary used by browser automation; unsupported or ambiguous states
must remain explicit instead of being guessed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit


class ProviderId(StrEnum):
    CHATGPT = "chatgpt"
    GEMINI = "gemini"
    DEEPSEEK = "deepseek"
    ZAI = "zai"


class ProviderFailure(StrEnum):
    CONTEXT_EXHAUSTED = "context_exhausted"
    AUTH_REQUIRED = "auth_required"
    RATE_LIMITED = "rate_limited"
    CHALLENGE_REQUIRED = "challenge_required"
    NETWORK_ERROR = "network_error"
    PROVIDER_ERROR = "provider_error"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ProviderSite:
    provider: ProviderId
    hosts: tuple[str, ...]
    conversation_path_prefixes: tuple[str, ...]


PROVIDER_SITES: tuple[ProviderSite, ...] = (
    ProviderSite(ProviderId.CHATGPT, ("chatgpt.com", "chat.openai.com"), ("/", "/c/")),
    ProviderSite(ProviderId.GEMINI, ("gemini.google.com",), ("/app",)),
    ProviderSite(ProviderId.DEEPSEEK, ("deepseek.com",), ("/", "/chat")),
    ProviderSite(ProviderId.ZAI, ("z.ai", "chat.z.ai"), ("/", "/chat")),
)

# Match explicit context-window exhaustion language only. Generic "limit"
# messages are intentionally excluded because they often mean rate limits.
_CONTEXT_PATTERNS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r"context(?:\s+window|\s+length)?\s+(?:is\s+)?(?:full|exceeded|too\s+long)",
    r"maximum\s+context\s+length\s+(?:is\s+)?(?:exceeded|reached)",
    r"prompt\s+is\s+too\s+long",
    r"conversation\s+is\s+too\s+long",
    r"message\s+is\s+too\s+long",
    r"reduce\s+(?:the\s+)?(?:length|number)\s+of\s+(?:messages|tokens)",
    # ChatGPT also phrases context exhaustion as a maximum conversation
    # length, without using the word "context".
    r"(?:you(?:'|’)ve\s+)?reached\s+the\s+maximum\s+length\s+for\s+this\s+conversation",
    r"maximum\s+length\s+for\s+this\s+conversation\s+(?:has\s+been\s+)?reached",
    r"this\s+conversation\s+has\s+reached\s+(?:its\s+)?maximum\s+length",
    r"conversation\s+is\s+at\s+its\s+maximum\s+length",
))
_AUTH_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"sign\s*in\s+to\s+continue", r"session\s+expired", r"log\s*in\s+required",
    r"authentication\s+required",
))
_RATE_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"too\s+many\s+requests", r"rate\s+limit", r"try\s+again\s+later",
))
_CHALLENGE_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"verify\s+you\s+are\s+human", r"captcha", r"unusual\s+traffic",
    r"security\s+challenge",
))
_NETWORK_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"network\s+error", r"connection\s+lost", r"failed\s+to\s+fetch",
    r"websocket\s+disconnected", r"check\s+your\s+internet",
))


def identify_provider(url: str) -> ProviderSite | None:
    """Return a provider only for an exact known host or its subdomain."""
    try:
        parsed = urlsplit(str(url or ""))
        if parsed.scheme not in {"http", "https"}:
            return None
        host = (parsed.hostname or "").lower().rstrip(".")
    except (TypeError, ValueError):
        return None
    if not host:
        return None
    for site in PROVIDER_SITES:
        if any(host == domain or host.endswith("." + domain) for domain in site.hosts):
            return site
    return None


def classify_provider_failure(
    text: str,
    *,
    http_status: int | None = None,
    network_error: bool = False,
) -> ProviderFailure:
    """Classify visible provider state conservatively; context exhaustion wins only on explicit text."""
    visible = str(text or "")[:50_000]
    if any(pattern.search(visible) for pattern in _CONTEXT_PATTERNS):
        return ProviderFailure.CONTEXT_EXHAUSTED
    if http_status in {401, 403} or any(p.search(visible) for p in _AUTH_PATTERNS):
        return ProviderFailure.AUTH_REQUIRED
    if http_status == 429 or any(p.search(visible) for p in _RATE_PATTERNS):
        return ProviderFailure.RATE_LIMITED
    if any(p.search(visible) for p in _CHALLENGE_PATTERNS):
        return ProviderFailure.CHALLENGE_REQUIRED
    if network_error or any(p.search(visible) for p in _NETWORK_PATTERNS):
        return ProviderFailure.NETWORK_ERROR
    if http_status is not None and http_status >= 500:
        return ProviderFailure.PROVIDER_ERROR
    return ProviderFailure.UNKNOWN


def supports_structured_protocol(site: ProviderSite | None) -> bool:
    """Whether this provider has a verified composer/response-envelope adapter.

    Host recognition is intentionally broader than protocol support: knowing
    which website is open does not prove that its UI can safely run AgentOS turns.
    """
    return site is not None and site.provider is ProviderId.CHATGPT


def can_create_conversation(site: ProviderSite | None) -> bool:
    """Only ChatGPT has a verified, explicit New chat UI flow in this adapter."""
    return supports_structured_protocol(site) and site.provider is ProviderId.CHATGPT
