import pytest

from app.skills.browser_use.provider_response import (
    ProviderEnvelopeError,
    parse_provider_envelope,
)


TOOLS = [
    {"name": "read_file", "description": "Read a file", "parameters": {"type": "object"}},
    {"name": "browser_navigate", "description": "Navigate", "parameters": {"type": "object"}},
]


def test_parse_exact_final_envelope():
    result = parse_provider_envelope(
        '{"type":"final","content":"Task completed."}',
        TOOLS,
    )
    assert result.kind == "final"
    assert result.content == "Task completed."
    assert result.tool_calls == ()


def test_parse_tool_calls_and_validate_catalog_names():
    result = parse_provider_envelope(
        '{"type":"tool_calls","tool_calls":[{"id":"call-1","name":"read_file","arguments":{"path":"README.md"}}]}',
        TOOLS,
    )
    assert result.kind == "tool_calls"
    assert result.tool_calls[0].call_id == "call-1"
    assert result.tool_calls[0].name == "read_file"
    assert result.tool_calls[0].arguments == {"path": "README.md"}


@pytest.mark.parametrize("response", [
    "I will read the file now.",
    '```json\n{"type":"final","content":"done"}\n```',
    '{"type":"tool_calls","tool_calls":[{"id":"x","name":"shell","arguments":{}}]}',
    '{"type":"tool_calls","tool_calls":[{"id":"x","name":"read_file","arguments":"not an object"}]}',
    '{"type":"tool_calls","tool_calls":[{"id":"x","name":"read_file","arguments":{}},{"id":"x","name":"read_file","arguments":{}}]}',
    '{"type":"final","content":"done","tool_calls":[]}',
    '{"type":"final","type":"tool_calls","tool_calls":[]}',
    '{"type":"tool_calls","tool_calls":[]}',
])
def test_reject_ambiguous_or_invalid_envelopes(response):
    with pytest.raises(ProviderEnvelopeError):
        parse_provider_envelope(response, TOOLS)


def test_reject_non_object_and_empty_responses():
    for response in ("", "[]", "null", "  "):
        with pytest.raises(ProviderEnvelopeError):
            parse_provider_envelope(response, TOOLS)


def test_reject_oversized_response():
    with pytest.raises(ProviderEnvelopeError, match="64 KiB"):
        parse_provider_envelope(" " + ("x" * 64_000), TOOLS)
