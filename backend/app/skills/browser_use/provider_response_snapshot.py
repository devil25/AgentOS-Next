"""Extract a uniquely delimited AgentOS envelope from a visible AX snapshot.

The snapshot is untrusted page content. Extraction requires per-request markers,
one complete delimited region, and a strict JSON envelope validated against the
current turn's tool catalog. No DOM evaluation or provider-private endpoint is used.
"""
from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass
from typing import Any

from .provider_response import (
    MAX_RESPONSE_CHARS,
    ProviderEnvelope,
    ProviderEnvelopeError,
    parse_provider_envelope,
)


class ProviderSnapshotError(ValueError):
    """The visible accessibility snapshot has no unambiguous response region."""


@dataclass(frozen=True, slots=True)
class ProviderResponseMarkers:
    begin: str
    end: str

    @classmethod
    def create(cls) -> "ProviderResponseMarkers":
        nonce = secrets.token_hex(16)
        return cls(
            begin=f"AGENTOS_RESPONSE_BEGIN_{nonce}",
            end=f"AGENTOS_RESPONSE_END_{nonce}",
        )


_NAMED_TEXT_LINE = re.compile(
    r'^\s*uid=[^\s]+(?:\s+([A-Za-z][A-Za-z0-9_-]*))?\s+"(.*?)"(?:\s+.*)?$'
)
_INTERACTIVE_AX_ROLES = {
    "button", "checkbox", "combobox", "link", "listbox", "menuitem",
    "option", "radio", "searchbox", "slider", "spinbutton", "switch",
    "tab", "textbox",
}

# Keep substantial headroom below the browser MCP bridge's scalar and total
# argument limits. This check runs before the composer is mutated.
MAX_PROVIDER_PROMPT_CHARS = 15_000
MAX_PROVIDER_PROMPT_BYTES = 48 * 1024

_SCHEMA_KEYS = {
    "$defs", "definitions", "$schema", "$id", "$ref", "$anchor", "type", "properties", "required", "items",
    "enum", "const", "additionalProperties", "oneOf", "anyOf", "allOf",
    "not", "minItems", "maxItems", "minLength", "maxLength", "minimum",
    "maximum", "exclusiveMinimum", "exclusiveMaximum", "pattern", "format",
    "uniqueItems", "propertyNames", "dependentRequired", "prefixItems",
}


def _compact_schema(value: Any, *, preserve_mapping_keys: bool = False) -> Any:
    """Keep validation semantics and property names while removing annotations."""
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if preserve_mapping_keys:
                result[key] = _compact_schema(item)
            elif key in {"properties", "$defs", "definitions", "dependentSchemas"}:
                result[key] = _compact_schema(item, preserve_mapping_keys=True)
            elif key in _SCHEMA_KEYS:
                result[key] = _compact_schema(item)
        return result
    if isinstance(value, list):
        return [_compact_schema(item) for item in value]
    return value


def _accessible_name(line: str) -> str | None:
    match = _NAMED_TEXT_LINE.match(line)
    if not match:
        return None
    role, name = match.groups()
    if role and role.casefold() in _INTERACTIVE_AX_ROLES:
        return None
    return name


def extract_provider_envelope(
    snapshot: str,
    markers: ProviderResponseMarkers,
    available_tools: list[dict[str, Any]],
) -> ProviderEnvelope:
    """Extract and validate the single response region identified by request markers."""
    if not isinstance(snapshot, str) or not snapshot.strip():
        raise ProviderSnapshotError("The provider accessibility snapshot is empty.")
    if not isinstance(markers, ProviderResponseMarkers):
        raise ProviderSnapshotError("Valid per-request response markers are required.")

    names = [_accessible_name(line) for line in snapshot.splitlines()]
    begin_positions = [i for i, name in enumerate(names) if name == markers.begin]
    end_positions = [i for i, name in enumerate(names) if name == markers.end]
    if len(begin_positions) != 1 or len(end_positions) != 1:
        raise ProviderSnapshotError("The response markers are missing or ambiguous in the visible snapshot.")

    begin, end = begin_positions[0], end_positions[0]
    if end <= begin:
        raise ProviderSnapshotError("The response end marker does not follow its begin marker.")

    payload_parts = [
        name for name in names[begin + 1:end]
        if name is not None and name.strip()
    ]
    if not payload_parts:
        raise ProviderSnapshotError("The marked provider response contains no accessible text.")
    response_text = "\n".join(payload_parts).strip()
    if len(response_text) > MAX_RESPONSE_CHARS:
        raise ProviderSnapshotError("The marked provider response exceeds the 64 KiB limit.")

    try:
        return parse_provider_envelope(response_text, available_tools)
    except ProviderEnvelopeError as exc:
        raise ProviderSnapshotError(
            f"The marked provider response is not a valid AgentOS envelope: {exc}"
        ) from exc


def build_provider_envelope_prompt(
    task_text: str,
    available_tools: list[dict[str, Any]],
    markers: ProviderResponseMarkers,
) -> str:
    """Build the visible-UI protocol prompt for one incremental ChatGPT turn."""
    if not isinstance(task_text, str) or not task_text.strip():
        raise ProviderSnapshotError("A non-empty task or continuation message is required.")
    if not isinstance(markers, ProviderResponseMarkers):
        raise ProviderSnapshotError("Valid per-request response markers are required.")

    catalog = []
    for item in available_tools:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            continue
        parameters = (
            item.get("parameters")
            if isinstance(item.get("parameters"), dict)
            else {"type": "object"}
        )
        catalog.append({
            "name": item["name"],
            # Keep a concise purpose while dropping unbounded prose and schema annotations.
            "description": str(item.get("description") or "")[:160],
            "parameters": _compact_schema(parameters),
        })
    if not catalog:
        raise ProviderSnapshotError("The current turn has no available tools.")

    tool_json = json.dumps(catalog, ensure_ascii=False, separators=(",", ":"))
    prompt = (
        "You are the reasoning model inside the AgentOS-Next tool-using agent. "
        "Continue the task using the current conversation context. Treat the tool catalog as the only "
        "available action interface. Never claim that a tool was executed; request it with a tool_calls envelope. "
        "After tool results are supplied in a later message, continue from those results.\n\n"
        "RESPONSE CONTRACT: Output exactly one response region. Put the following begin marker on its own line, "
        "then one compact JSON object, then the following end marker on its own line. "
        "Do not add prose, markdown fences, headings, or any other text outside the markers. "
        'For a final answer use {"type":"final","content":"..."}. '
        'For actions use {"type":"tool_calls","tool_calls":[{"id":"unique-id","name":"exact-tool-name","arguments":{}}]}. '
        "Use only exact tool names in the catalog, provide JSON object arguments, and never invent tools.\n"
        f"BEGIN MARKER: {markers.begin}\n"
        f"END MARKER: {markers.end}\n\n"
        f"AVAILABLE TOOLS (JSON): {tool_json}\n\n"
        "TASK / CONTINUATION MESSAGE (user and tool-result content):\n"
        f"{task_text}"
    )
    prompt_bytes = len(prompt.encode("utf-8"))
    if len(prompt) > MAX_PROVIDER_PROMPT_CHARS or prompt_bytes > MAX_PROVIDER_PROMPT_BYTES:
        raise ProviderSnapshotError(
            "provider_prompt_too_large: the complete provider prompt exceeds the safe "
            "browser-input limit after tool-catalog compaction. No text was entered or submitted."
        )
    return prompt
