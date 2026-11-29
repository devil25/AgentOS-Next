"""Strict response envelope for browser-hosted model conversations.

The visible provider page is untrusted input. This parser accepts only a single
JSON object with an explicit final/tool_calls discriminator. It never infers
tool calls from prose, markdown, or guessed selectors.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


MAX_RESPONSE_CHARS = 64_000
MAX_TOOL_CALLS = 16
_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


class ProviderEnvelopeError(ValueError):
    """The visible provider response is not a valid AgentOS response envelope."""


@dataclass(frozen=True, slots=True)
class ProviderToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ProviderEnvelope:
    kind: str
    content: str = ""
    tool_calls: tuple[ProviderToolCall, ...] = ()


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ProviderEnvelopeError(f"Duplicate JSON key: {key!r}.")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ProviderEnvelopeError(f"Non-standard JSON constant is not allowed: {value}.")


def parse_provider_envelope(
    response_text: str,
    available_tools: list[dict[str, Any]],
) -> ProviderEnvelope:
    """Parse an exact JSON envelope and validate every tool against this turn's catalog.

    Deliberately rejects prose, markdown fences, unknown keys, duplicate keys,
    unknown tools, duplicate call IDs, and non-object arguments.
    """
    if not isinstance(response_text, str) or not response_text.strip():
        raise ProviderEnvelopeError("Provider response is empty.")
    if len(response_text) > MAX_RESPONSE_CHARS:
        raise ProviderEnvelopeError("Provider response exceeds the 64 KiB envelope limit.")

    try:
        payload = json.loads(
            response_text,
            object_pairs_hook=_object_without_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except ProviderEnvelopeError:
        raise
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        raise ProviderEnvelopeError("Provider response must be one exact JSON object; prose and markdown are not accepted.") from exc

    if not isinstance(payload, dict):
        raise ProviderEnvelopeError("Provider response envelope must be a JSON object.")
    kind = payload.get("type")

    if kind == "final":
        if set(payload) != {"type", "content"} or not isinstance(payload.get("content"), str):
            raise ProviderEnvelopeError("A final envelope must contain only string fields 'type' and 'content'.")
        content = payload["content"].strip()
        if not content:
            raise ProviderEnvelopeError("A final envelope cannot contain empty content.")
        return ProviderEnvelope(kind="final", content=content)

    if kind != "tool_calls":
        raise ProviderEnvelopeError("Envelope type must be exactly 'final' or 'tool_calls'.")
    if set(payload) != {"type", "tool_calls"} or not isinstance(payload.get("tool_calls"), list):
        raise ProviderEnvelopeError("A tool_calls envelope must contain only a 'tool_calls' array.")
    calls = payload["tool_calls"]
    if not calls or len(calls) > MAX_TOOL_CALLS:
        raise ProviderEnvelopeError(f"A tool_calls envelope must contain between 1 and {MAX_TOOL_CALLS} calls.")

    allowed_names = {
        str(item.get("name"))
        for item in available_tools
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }
    parsed: list[ProviderToolCall] = []
    seen_ids: set[str] = set()
    for index, call in enumerate(calls):
        if not isinstance(call, dict) or set(call) != {"id", "name", "arguments"}:
            raise ProviderEnvelopeError(f"Tool call {index + 1} must contain exactly id, name, and arguments.")
        call_id, name, arguments = call["id"], call["name"], call["arguments"]
        if not isinstance(call_id, str) or not _ID_PATTERN.fullmatch(call_id):
            raise ProviderEnvelopeError(f"Tool call {index + 1} has an invalid id.")
        if call_id in seen_ids:
            raise ProviderEnvelopeError(f"Duplicate tool call id: {call_id!r}.")
        if not isinstance(name, str) or name not in allowed_names:
            raise ProviderEnvelopeError(f"Tool call {index + 1} names a tool not available in this turn.")
        if not isinstance(arguments, dict):
            raise ProviderEnvelopeError(f"Tool call {index + 1} arguments must be a JSON object.")
        seen_ids.add(call_id)
        parsed.append(ProviderToolCall(call_id=call_id, name=name, arguments=arguments))

    return ProviderEnvelope(kind="tool_calls", tool_calls=tuple(parsed))
