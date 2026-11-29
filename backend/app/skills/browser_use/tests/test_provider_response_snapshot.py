import pytest

from app.skills.browser_use.provider_response_snapshot import (
    ProviderResponseMarkers,
    ProviderSnapshotError,
    build_provider_envelope_prompt,
    extract_provider_envelope,
)


TOOLS = [{"name": "read_file", "parameters": {"type": "object"}}]
MARKERS = ProviderResponseMarkers("AGENTOS_RESPONSE_BEGIN_testnonce", "AGENTOS_RESPONSE_END_testnonce")


def _line(uid, role, name):
    return f'uid={uid} {role} "{name}"'


def test_extracts_one_marked_final_envelope_from_accessibility_snapshot():
    snapshot = "\n".join([
        "## Latest page snapshot",
        _line("1", "heading", "Conversation"),
        _line("2", "paragraph", MARKERS.begin),
        _line("3", "", '{"type":"final","content":"Done."}'),
        _line("4", "paragraph", MARKERS.end),
        _line("5", "textbox", "Message"),
    ])

    result = extract_provider_envelope(snapshot, MARKERS, TOOLS)

    assert result.kind == "final"
    assert result.content == "Done."


def test_extracts_tool_calls_and_validates_current_tool_catalog():
    snapshot = "\n".join([
        _line("1", "paragraph", MARKERS.begin),
        _line("2", "", '{"type":"tool_calls","tool_calls":['),
        _line("3", "", '{"id":"c1","name":"read_file","arguments":{"path":"README.md"}}]}'),
        _line("4", "paragraph", MARKERS.end),
    ])

    result = extract_provider_envelope(snapshot, MARKERS, TOOLS)

    assert result.kind == "tool_calls"
    assert result.tool_calls[0].name == "read_file"
    assert result.tool_calls[0].arguments == {"path": "README.md"}


@pytest.mark.parametrize("snapshot", [
    "",
    _line("1", "paragraph", MARKERS.begin),
    "\n".join([_line("1", "paragraph", MARKERS.begin), _line("2", "paragraph", MARKERS.end)]),
    "\n".join([_line("1", "paragraph", MARKERS.end), _line("2", "paragraph", MARKERS.begin)]),
    "\n".join([
        _line("1", "paragraph", MARKERS.begin),
        _line("2", "paragraph", MARKERS.begin),
        _line("3", "", '{"type":"final","content":"x"}'),
        _line("4", "paragraph", MARKERS.end),
    ]),
])
def test_rejects_missing_duplicated_or_reordered_markers(snapshot):
    with pytest.raises(ProviderSnapshotError):
        extract_provider_envelope(snapshot, MARKERS, TOOLS)


def test_rejects_prose_or_markdown_inside_marked_region():
    snapshot = "\n".join([
        _line("1", "paragraph", MARKERS.begin),
        _line("2", "", 'Here is the answer: {"type":"final","content":"x"}'),
        _line("3", "paragraph", MARKERS.end),
    ])

    with pytest.raises(ProviderSnapshotError, match="valid AgentOS envelope"):
        extract_provider_envelope(snapshot, MARKERS, TOOLS)


def test_marker_factory_generates_unique_request_scoped_markers():
    first = ProviderResponseMarkers.create()
    second = ProviderResponseMarkers.create()

    assert first.begin != second.begin
    assert first.end != second.end
    assert first.begin.startswith("AGENTOS_RESPONSE_BEGIN_")
    assert first.end.startswith("AGENTOS_RESPONSE_END_")



def test_build_provider_prompt_contains_current_tool_catalog_and_unique_markers():
    markers = ProviderResponseMarkers.create()
    prompt = build_provider_envelope_prompt(
        "Continue from the last tool result.",
        [{"name": "read_file", "description": "Read", "parameters": {"type": "object"}}],
        markers,
    )

    assert markers.begin in prompt
    assert markers.end in prompt
    assert '"name":"read_file"' in prompt
    assert "Continue from the last tool result." in prompt
    assert "Do not add prose" in prompt



def test_ignores_interactive_controls_even_when_their_labels_match_response_markers():
    snapshot = "\n".join([
        _line("1", "button", MARKERS.begin),
        _line("2", "", '{"type":"final","content":"not a page response"}'),
        _line("3", "button", MARKERS.end),
    ])

    with pytest.raises(ProviderSnapshotError, match="missing or ambiguous"):
        extract_provider_envelope(snapshot, MARKERS, TOOLS)


def test_parses_native_snapshot_static_text_and_trailing_ax_attributes():
    # This is the exact line shape emitted by extension/snapshot.py:
    # StaticText omits its role; named nodes may append AX attributes.
    snapshot = "\n".join([
        "## Latest page snapshot",
        f'uid=11 paragraph "{MARKERS.begin}"',
        'uid=12 "{\\"type\\":\\"final\\",' ,
        'uid=13 "content":\\"Native AX snapshot parsed.\\"}"',
        f'uid=14 paragraph "{MARKERS.end}" busy',
        'uid=15 textbox "Message" multiline',
    ])

    result = extract_provider_envelope(snapshot, MARKERS, TOOLS)

    assert result.kind == "final"
    assert result.content == "Native AX snapshot parsed."


def test_native_snapshot_parser_does_not_treat_interactive_markers_as_response():
    snapshot = "\n".join([
        f'uid=21 button "{MARKERS.begin}" focusable',
        'uid=22 "{\\"type\\":\\"final\\",\\"content\\":\\"fake\\"}"',
        f'uid=23 button "{MARKERS.end}" disabled',
    ])

    with pytest.raises(ProviderSnapshotError, match="missing or ambiguous"):
        extract_provider_envelope(snapshot, MARKERS, TOOLS)



def test_provider_prompt_compacts_tool_annotations_but_preserves_schema_contract():
    markers = ProviderResponseMarkers.create()
    prompt = build_provider_envelope_prompt(
        "Read the requested file.",
        [{
            "name": "read_file",
            "description": "Verbose description " * 2000,
            "parameters": {
                "type": "object",
                "description": "Verbose schema description " * 2000,
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Verbose field description " * 2000,
                        "minLength": 1,
                    }
                },
                "required": ["path"],
            },
        }],
        markers,
    )

    assert len(prompt) <= 15_000
    assert len(prompt.encode("utf-8")) <= 48 * 1024
    assert '"name":"read_file"' in prompt
    assert '"required":["path"]' in prompt
    assert '"path":{"type":"string","minLength":1}' in prompt
    assert '"minLength":1' in prompt
    assert "Verbose description " * 20 not in prompt
    assert "Verbose schema description" not in prompt


def test_provider_prompt_rejects_oversized_task_before_returning_prompt():
    markers = ProviderResponseMarkers.create()

    with pytest.raises(ProviderSnapshotError, match="provider_prompt_too_large"):
        build_provider_envelope_prompt(
            "Important original task " + ("x" * 16_000),
            TOOLS,
            markers,
        )
