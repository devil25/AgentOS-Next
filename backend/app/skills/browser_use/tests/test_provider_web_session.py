from types import SimpleNamespace

import pytest

from app.skills.browser_use.provider_web_session import (
    ProviderWebError,
    ProviderWebSession,
    _composer_uid,
    _new_chat_uid,
    _selected_page_id,
    _tool_text,
)


def test_selected_page_requires_unambiguous_active_tab():
    assert _selected_page_id("## Pages\n1: Google\n2: ChatGPT (https://chatgpt.com/) [selected]") == 2
    with pytest.raises(ProviderWebError):
        _selected_page_id("## Pages\n1: ChatGPT (https://chatgpt.com/)\n2: Gemini (https://gemini.google.com/)")


def test_composer_requires_one_visible_text_entry_control():
    snapshot = 'uid=1 button "New chat"\nuid=2 textbox "Message ChatGPT" multiline'
    assert _composer_uid(snapshot) == "2"
    with pytest.raises(ProviderWebError):
        _composer_uid('uid=1 textbox "Search"\nuid=2 textbox "Message"')



def test_new_chat_control_requires_one_exact_visible_button():
    assert _new_chat_uid('uid=1 button "New chat"\nuid=2 textbox "Message ChatGPT"') == "1"
    with pytest.raises(ProviderWebError):
        _new_chat_uid('uid=1 button "New chat"\nuid=2 button "New chat"')
    with pytest.raises(ProviderWebError):
        _new_chat_uid('uid=1 button "Start project"')


@pytest.mark.asyncio
async def test_submission_uses_only_visible_browser_tools_and_returns_pending_state():
    calls = []

    async def invoke(name, args):
        calls.append((name, args))
        if name == "list_pages":
            return "## Pages\n7: ChatGPT (https://chatgpt.com/) [selected]"
        if name == "take_snapshot":
            if sum(1 for call, _ in calls if call == "take_snapshot") == 1:
                return 'uid=2 textbox "Message ChatGPT" multiline'
            return 'uid=2 textbox "Message ChatGPT" multiline\nuid=9 paragraph "Working..."'
        return "ok"

    result = await ProviderWebSession(invoke).submit_message("Summarize this page")
    assert result.provider == "chatgpt"
    assert result.status == "submitted_awaiting_response"
    assert [name for name, _ in calls] == ["list_pages", "take_snapshot", "fill", "press_key", "take_snapshot"]
    assert all(name not in {"fetch", "http_request", "evaluate_script"} for name, _ in calls)


@pytest.mark.asyncio
async def test_start_new_conversation_clicks_exact_chatgpt_control_and_verifies_root_route():
    calls = []
    async def invoke(name, args):
        calls.append((name, args))
        if name == "list_pages":
            return "## Pages\n7: ChatGPT (https://chatgpt.com/c/old-thread) [selected]" if not any(n == "click" for n, _ in calls) else "## Pages\n7: ChatGPT (https://chatgpt.com/) [selected]"
        if name == "take_snapshot":
            return 'uid=1 button "New chat"\nuid=2 textbox "Message ChatGPT" multiline'
        if name == "click":
            assert args == {"pageId": 7, "uid": "1"}
            return "clicked"
        raise AssertionError(name)

    page = await ProviderWebSession(invoke).start_new_conversation()
    assert page.page_id == 7
    assert page.site.provider.value == "chatgpt"
    assert [name for name, _ in calls].count("click") == 1



@pytest.mark.asyncio
async def test_start_new_conversation_waits_for_delayed_navigation_before_handoff():
    calls = []
    page_reads = 0

    async def invoke(name, args):
        nonlocal page_reads
        calls.append((name, args))
        if name == "list_pages":
            page_reads += 1
            route = "/c/old-thread" if page_reads < 3 else "/"
            return f"## Pages\n7: ChatGPT (https://chatgpt.com{route}) [selected]"
        if name == "take_snapshot":
            return 'uid=2 textbox "Message ChatGPT" multiline'
        if name == "click":
            return "clicked"
        raise AssertionError(name)

    page = await ProviderWebSession(invoke).start_new_conversation()
    assert page.page_id == 7
    assert page.url == "https://chatgpt.com/"
    assert page_reads >= 3
    assert [name for name, _ in calls].count("click") == 1


@pytest.mark.asyncio
async def test_unsupported_host_is_not_sent_to():
    calls = []

    async def invoke(name, args):
        calls.append(name)
        if name == "list_pages":
            return "## Pages\n1: Fake (https://chatgpt.com.attacker.invalid/)"
        return 'uid=1 textbox "Message"'

    with pytest.raises(ProviderWebError) as error:
        await ProviderWebSession(invoke).submit_message("hello")
    assert error.value.code == "unsupported_provider"
    assert calls == ["list_pages", "take_snapshot"]

@pytest.mark.asyncio
async def test_selected_tab_url_is_used_when_other_tabs_are_open():
    async def invoke(name, args):
        if name == "list_pages":
            return "## Pages\n1: Google (https://www.google.com/)\n2: Gemini (https://gemini.google.com/app) [selected]"
        if name == "take_snapshot":
            return 'uid=3 textbox "Ask Gemini"'
        raise AssertionError(name)

    page, _ = await ProviderWebSession(invoke).inspect()
    assert page.page_id == 2
    assert page.url == "https://gemini.google.com/app"
    assert page.site.provider.value == "gemini"


@pytest.mark.asyncio
async def test_wait_for_response_returns_complete_after_new_stable_idle_content():
    snapshots = [
        'uid=2 textbox "Message ChatGPT" multiline',
        'uid=2 textbox "Message ChatGPT" multiline\nuid=7 paragraph "What is the answer?"',
        'uid=2 textbox "Message ChatGPT" multiline\nuid=7 paragraph "What is the answer?"',
        'uid=2 textbox "Message ChatGPT" multiline\nuid=7 paragraph "What is the answer?"\nuid=8 status "Working..."',
        'uid=2 textbox "Message ChatGPT" multiline\nuid=7 paragraph "What is the answer?"\nuid=9 paragraph "The answer is 42."',
        'uid=2 textbox "Message ChatGPT" multiline\nuid=7 paragraph "What is the answer?"\nuid=9 paragraph "The answer is 42."',
    ]
    calls = []

    async def invoke(name, args):
        calls.append((name, args))
        if name == "list_pages":
            return "## Pages\n7: ChatGPT (https://chatgpt.com/) [selected]"
        if name == "take_snapshot":
            return snapshots.pop(0)
        return "ok"

    session = ProviderWebSession(invoke)
    submission = await session.submit_message("What is the answer?")
    result = await session.wait_for_response(submission, timeout_seconds=1, poll_interval=0.01)

    assert result.status == "response_complete"
    assert "The answer is 42." in result.snapshot
    assert [name for name, _ in calls].count("press_key") == 1


@pytest.mark.asyncio
async def test_historical_provider_failure_text_does_not_poison_a_new_response():
    historical = 'uid=7 paragraph "Conversation is too long. Start a new chat."'
    snapshots = [
        historical + '\nuid=2 textbox "Message ChatGPT" multiline',
        historical + '\nuid=2 textbox "Message ChatGPT" multiline\nuid=8 paragraph "What is the answer?"',
        historical + '\nuid=2 textbox "Message ChatGPT" multiline\nuid=8 paragraph "What is the answer?"\nuid=9 paragraph "The answer is 42."',
        historical + '\nuid=2 textbox "Message ChatGPT" multiline\nuid=8 paragraph "What is the answer?"\nuid=9 paragraph "The answer is 42."',
    ]

    async def invoke(name, args):
        if name == "list_pages":
            return "## Pages\n7: ChatGPT (https://chatgpt.com/) [selected]"
        if name == "take_snapshot":
            return snapshots.pop(0)
        return "ok"

    session = ProviderWebSession(invoke)
    submission = await session.submit_message("What is the answer?")
    result = await session.wait_for_response(submission, timeout_seconds=1, poll_interval=0.01)

    assert result.status == "response_complete"
    assert "The answer is 42." in result.snapshot


@pytest.mark.asyncio
async def test_wait_for_response_preserves_pending_state_on_timeout_without_replaying():
    calls = []

    async def invoke(name, args):
        calls.append((name, args))
        if name == "list_pages":
            return "## Pages\n7: ChatGPT (https://chatgpt.com/) [selected]"
        if name == "take_snapshot":
            return 'uid=2 textbox "Message ChatGPT" multiline'
        return "ok"

    session = ProviderWebSession(invoke)
    submission = await session.submit_message("Do not resend me")
    result = await session.wait_for_response(submission, timeout_seconds=0)

    assert result.status == "response_pending"
    assert [name for name, _ in calls].count("press_key") == 1


@pytest.mark.asyncio
async def test_wait_for_response_surfaces_context_exhaustion_without_retry():
    calls = []

    async def invoke(name, args):
        calls.append((name, args))
        if name == "list_pages":
            return "## Pages\n7: ChatGPT (https://chatgpt.com/) [selected]"
        if name == "take_snapshot":
            count = sum(1 for call, _ in calls if call == "take_snapshot")
            if count <= 2:
                return 'uid=2 textbox "Message ChatGPT" multiline\nuid=8 status "Working..."'
            return 'uid=4 alert "Conversation is too long. Start a new chat."'
        return "ok"

    session = ProviderWebSession(invoke)
    submission = await session.submit_message("Long task")
    result = await session.wait_for_response(submission, timeout_seconds=1, poll_interval=0.01)

    assert result.status == "context_exhausted"
    assert result.failure_code == "context_exhausted"
    assert [name for name, _ in calls].count("press_key") == 1



@pytest.mark.asyncio
async def test_request_envelope_runs_one_marked_chatgpt_turn_without_replaying():
    import re

    calls = []
    prompt_text = ""
    response_snapshot = ""

    async def invoke(name, args):
        nonlocal prompt_text, response_snapshot
        calls.append((name, args))
        if name == "list_pages":
            return "## Pages\n7: ChatGPT (https://chatgpt.com/) [selected]"
        if name == "take_snapshot":
            if not prompt_text:
                return 'uid=2 textbox "Message ChatGPT" multiline'
            return response_snapshot
        if name == "fill":
            prompt_text = args["value"]
            match = re.search(
                r"BEGIN MARKER: (AGENTOS_RESPONSE_BEGIN_[A-Za-z0-9_-]+)\n"
                r"END MARKER: (AGENTOS_RESPONSE_END_[A-Za-z0-9_-]+)",
                prompt_text,
            )
            assert match
            begin, end = match.groups()
            response_snapshot = "\n".join([
                'uid=2 textbox "Message ChatGPT" multiline',
                f'uid=3 paragraph "{begin}"',
                'uid=4 "{"type":"final","content":"Browser task completed."}',
                f'uid=5 paragraph "{end}"',
            ])
            return "ok"
        if name == "press_key":
            return "ok"
        raise AssertionError(name)

    session = ProviderWebSession(invoke)
    turn = await session.request_envelope(
        "Inspect the current task and report completion.",
        [{"name": "read_file", "description": "Read a file", "parameters": {"type": "object"}}],
        timeout_seconds=1,
        poll_interval=0.01,
    )

    assert turn.observation.status == "response_complete"
    assert turn.envelope is not None
    assert turn.envelope.kind == "final"
    assert turn.envelope.content == "Browser task completed."
    assert [name for name, _ in calls].count("press_key") == 1
    assert [name for name, _ in calls].count("fill") == 1


@pytest.mark.parametrize(
    "provider_url",
    [
        "https://chatgpt.com/",
    ],
)
@pytest.mark.asyncio
async def test_structured_request_runs_through_verified_chatgpt_ui(provider_url):
    import re

    calls = []
    submitted = False
    snapshot_reads = 0
    response_snapshot = ""

    async def invoke(name, args):
        nonlocal submitted, snapshot_reads, response_snapshot
        calls.append((name, args))
        if name == "list_pages":
            return f"## Pages\n7: Provider ({provider_url}) [selected]"
        if name == "take_snapshot":
            snapshot_reads += 1
            if snapshot_reads <= 2:
                return 'uid=2 textbox "Message" multiline'
            return response_snapshot
        if name == "fill":
            match = re.search(
                r"BEGIN MARKER: (AGENTOS_RESPONSE_BEGIN_[A-Za-z0-9_-]+)\n"
                r"END MARKER: (AGENTOS_RESPONSE_END_[A-Za-z0-9_-]+)",
                args["value"],
            )
            assert match
            begin, end = match.groups()
            response_snapshot = "\n".join([
                'uid=2 textbox "Message" multiline',
                f'uid=3 paragraph "{begin}"',
                'uid=4 paragraph "{\"type\":\"final\",\"content\":\"Provider UI completed.\"}"',
                f'uid=5 paragraph "{end}"',
            ])
            return "filled"
        if name == "press_key":
            submitted = True
            return "submitted"
        raise AssertionError(name)

    turn = await ProviderWebSession(invoke).request_envelope(
        "Continue the task",
        [{"name": "read_file", "parameters": {"type": "object"}}],
        timeout_seconds=1,
        poll_interval=0.01,
    )

    assert turn.observation.status == "response_complete"
    assert turn.envelope is not None
    assert turn.envelope.kind == "final"
    assert turn.envelope.content == "Provider UI completed."
    assert [name for name, _ in calls].count("press_key") == 1
    assert [name for name, _ in calls].count("fill") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider_url",
    [
        "https://gemini.google.com/app",
        "https://chat.deepseek.com/",
        "https://chat.z.ai/",
    ],
)
@pytest.mark.asyncio
async def test_unverified_provider_protocol_is_blocked_before_prompt_submission(provider_url):
    calls = []

    async def invoke(name, args):
        calls.append((name, args))
        if name == "list_pages":
            return f"## Pages\\n2: Provider ({provider_url}) [selected]"
        raise AssertionError(f"Unexpected browser action for unverified provider: {name}")

    with pytest.raises(ProviderWebError) as error:
        await ProviderWebSession(invoke).request_envelope(
            "Continue",
            [{"name": "read_file", "parameters": {"type": "object"}}],
        )

    assert error.value.code == "unsupported_provider_protocol"
    assert [name for name, _ in calls] == ["list_pages"]


@pytest.mark.asyncio
async def test_request_envelope_rolls_over_once_after_explicit_context_exhaustion():
    import re

    calls = []
    snapshots = [
        'uid=1 button "New chat"\nuid=2 textbox "Message ChatGPT" multiline',
        'uid=9 alert "Conversation is too long. Start a new chat."',
        'uid=1 button "New chat"\nuid=2 textbox "Message ChatGPT" multiline',
        'uid=2 textbox "Message ChatGPT" multiline',
        'uid=2 textbox "Message ChatGPT" multiline',
    ]
    response_snapshot = ""
    clicked = False

    async def invoke(name, args):
        nonlocal response_snapshot, clicked
        calls.append((name, args))
        if name == "list_pages":
            route = "/" if clicked else "/c/old-thread"
            return f"## Pages\n7: ChatGPT (https://chatgpt.com{route}) [selected]"
        if name == "take_snapshot":
            if snapshots:
                return snapshots.pop(0)
            if sum(1 for n, _ in calls if n == "take_snapshot") == 6:
                return 'uid=2 textbox "Message ChatGPT" multiline\nuid=8 status "Working..."'
            return response_snapshot
        if name == "fill":
            if sum(1 for n, _ in calls if n == "fill") == 1:
                return "filled"
            prompt = args["value"]
            match = re.search(
                r"BEGIN MARKER: (AGENTOS_RESPONSE_BEGIN_[A-Za-z0-9_-]+)\n"
                r"END MARKER: (AGENTOS_RESPONSE_END_[A-Za-z0-9_-]+)",
                prompt,
            )
            assert match
            begin, end = match.groups()
            response_snapshot = "\n".join([
                'uid=2 textbox "Message ChatGPT" multiline',
                f'uid=3 paragraph "{begin}"',
                'uid=4 "{\"type\":\"final\",',
                'uid=5 "content\":\"Continued safely.\"}"',
                f'uid=6 paragraph "{end}"',
            ])
            return "filled"
        if name == "press_key":
            return "submitted"
        if name == "click":
            assert args == {"pageId": 7, "uid": "1"}
            clicked = True
            return "clicked"
        raise AssertionError(name)

    turn = await ProviderWebSession(invoke).request_envelope(
        "Continue the original task with its current saved state.",
        [{"name": "read_file", "parameters": {"type": "object"}}],
        timeout_seconds=1,
        poll_interval=0.01,
    )

    assert turn.observation.status == "response_complete"
    assert turn.envelope is not None
    assert turn.envelope.content == "Continued safely."
    assert [name for name, _ in calls].count("click") == 1
    assert [name for name, _ in calls].count("fill") == 2
    assert [name for name, _ in calls].count("press_key") == 2


@pytest.mark.asyncio
async def test_request_envelope_uses_compact_handoff_only_after_explicit_context_exhaustion():
    import re

    calls = []
    submitted_prompts = []
    clicked = False
    response_snapshot = ""

    async def invoke(name, args):
        nonlocal clicked, response_snapshot
        calls.append((name, args))
        if name == "list_pages":
            route = "/" if clicked else "/c/old-thread"
            return f"## Pages\n7: ChatGPT (https://chatgpt.com{route}) [selected]"
        if name == "take_snapshot":
            count = sum(1 for item, _ in calls if item == "take_snapshot")
            if count in {1, 3, 4}:
                return 'uid=1 button "New chat"\nuid=2 textbox "Message ChatGPT" multiline'
            if count == 2:
                return 'uid=9 alert "Conversation is too long. Start a new chat."'
            return response_snapshot
        if name == "fill":
            submitted_prompts.append(args["value"])
            match = re.search(
                r"BEGIN MARKER: (AGENTOS_RESPONSE_BEGIN_[A-Za-z0-9_-]+)\n"
                r"END MARKER: (AGENTOS_RESPONSE_END_[A-Za-z0-9_-]+)",
                args["value"],
            )
            assert match
            begin, end = match.groups()
            response_snapshot = "\n".join([
                'uid=2 textbox "Message ChatGPT" multiline',
                f'uid=3 paragraph "{begin}"',
                'uid=4 "{\"type\":\"final\",\"content\":\"Resumed from compact handoff.\"}',
                f'uid=5 paragraph "{end}"',
            ])
            return "filled"
        if name == "press_key":
            return "submitted"
        if name == "click":
            clicked = True
            return "clicked"
        raise AssertionError(name)

    turn = await ProviderWebSession(invoke).request_envelope(
        "FULL ORIGINAL TASK " + "x" * 12000,
        [{"name": "read_file", "parameters": {"type": "object"}}],
        rollover_task_text="COMPACT HANDOFF: preserve task and completed tool outcomes",
        timeout_seconds=1,
        poll_interval=0.01,
    )

    assert turn.envelope is not None
    assert turn.envelope.content == "Resumed from compact handoff."
    assert len(submitted_prompts) == 2
    assert "FULL ORIGINAL TASK" in submitted_prompts[0]
    assert "COMPACT HANDOFF" in submitted_prompts[1]
    assert [name for name, _ in calls].count("click") == 1



def test_tool_text_raises_for_serialized_rejected_tool_outcomes():
    from app.skills.browser_use.provider_web_session import _tool_text

    with pytest.raises(ProviderWebError) as error:
        _tool_text('{"status":"blocked","reason_code":"policy_denied","error":"Action was denied."}')

    assert error.value.code == "policy_denied"
    assert "Action was denied." in str(error.value)


@pytest.mark.parametrize(
    "wrapped",
    [
        {"content": [{"type": "text", "text": '{"status":"blocked","reason_code":"approval_denied","error":"User denied the action."}'}]},
        SimpleNamespace(lines=['{"status":"rejected","reason_code":"approval_required","message":"Approval is required."}']),
        {"text": '{"status":"failed","error_code":"browser_action_failed","error":"Click did not complete."}'},
    ],
)
def test_tool_text_rejects_failure_envelopes_inside_transport_wrappers(wrapped):
    from app.skills.browser_use.provider_web_session import _tool_text

    with pytest.raises(ProviderWebError):
        _tool_text(wrapped)


@pytest.mark.asyncio
async def test_submission_stops_when_composer_fill_is_rejected():
    calls = []

    async def invoke(name, args):
        calls.append((name, args))
        if name == "list_pages":
            return "## Pages\n7: ChatGPT (https://chatgpt.com/) [selected]"
        if name == "take_snapshot":
            return 'uid=2 textbox "Message ChatGPT" multiline'
        if name == "fill":
            return '{"status":"blocked","reason_code":"approval_denied","error":"The user denied this action."}'
        raise AssertionError(f"Unexpected browser action after rejected fill: {name}")

    with pytest.raises(ProviderWebError) as error:
        await ProviderWebSession(invoke).submit_message("Do not submit this")

    assert error.value.code == "approval_denied"
    assert [name for name, _ in calls] == ["list_pages", "take_snapshot", "fill"]



def test_tool_text_unwraps_serialized_mcp_page_listing_envelope():
    import json

    page_listing = (
        "## Pages\\n"
        "1: Greeting exchange (https://chatgpt.com/c/6b0c83fc-0b24-83ea-9f1e-d364756ace28) [selected]"
    )
    envelope = {
        "ok": True,
        "status": "ok",
        "server": "chrome-devtools",
        "tool": "list_pages",
        "is_error": False,
        "structured_content": None,
        "content": [{"type": "text", "text": page_listing}],
    }

    text = _tool_text(json.dumps(envelope))

    assert text == page_listing
    assert _selected_page_id(text) == 1


def test_tool_text_preserves_errors_inside_serialized_mcp_envelopes():
    import json

    envelope = {
        "ok": False,
        "status": "error",
        "is_error": True,
        "content": [{"type": "text", "text": "Browser session disconnected"}],
    }

    with pytest.raises(ProviderWebError):
        _tool_text(json.dumps(envelope))


@pytest.mark.asyncio
async def test_provider_session_selects_tab_from_serialized_mcp_result():
    import json

    calls = []

    async def invoke(name, args):
        calls.append((name, args))
        if name == "list_pages":
            return json.dumps({
                "ok": True,
                "status": "ok",
                "server": "chrome-devtools",
                "tool": "list_pages",
                "is_error": False,
                "structured_content": None,
                "content": [{
                    "type": "text",
                    "text": "## Pages\\n1: Greeting exchange "
                    "(https://chatgpt.com/c/6b0c83fc-0b24-83ea-9f1e-d364756ace28) [selected]",
                }],
            })
        if name == "take_snapshot":
            return 'uid=2 textbox "Message ChatGPT" multiline'
        return "ok"

    page, _ = await ProviderWebSession(invoke).inspect()

    assert page.page_id == 1
    assert page.url == "https://chatgpt.com/c/6b0c83fc-0b24-83ea-9f1e-d364756ace28"
    assert page.site.provider.value == "chatgpt"
    assert calls == [("list_pages", {}), ("take_snapshot", {"pageId": 1})]
