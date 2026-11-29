from types import SimpleNamespace

import pytest

from app.skills.browser_use.provider_agent_loop import ProviderAgentLoop
from app.skills.browser_use.provider_response import ProviderEnvelope, ProviderToolCall


class FakeSession:
    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []

    async def request_envelope(self, task, tools, **kwargs):
        self.requests.append((task, tools, kwargs))
        return self.turns.pop(0)


class FakeRunner:
    def __init__(self, pause=None):
        self.history = []
        self.calls = []
        self.pause = pause

    async def execute(self, calls):
        self.calls.extend(calls)
        for call in calls:
            self.history.append({
                "tool_name": call["name"],
                "input": "{}",
                "output": '{"status":"ok","value":"verified"}',
                "status": "complete",
            })
        return SimpleNamespace(pause=self.pause)


class FakeRegistry:
    def get_all_tools(self, *, visible_only=False):
        assert visible_only is True
        return [{"name": "read_file", "parameters": {"type": "object"}}]


def _turn(envelope, status="response_complete", failure_code=""):
    return SimpleNamespace(
        observation=SimpleNamespace(status=status, failure_code=failure_code),
        envelope=envelope,
    )


@pytest.mark.asyncio
async def test_provider_loop_executes_tools_through_runner_then_returns_final_answer():
    session = FakeSession([
        _turn(ProviderEnvelope(
            kind="tool_calls",
            tool_calls=(ProviderToolCall("read-1", "read_file", {"path": "README.md"}),),
        )),
        _turn(ProviderEnvelope(kind="final", content="The README confirms the project setup.")),
    ])
    runner = FakeRunner()
    loop = ProviderAgentLoop(session=session, tool_runner=runner, registry=FakeRegistry())

    result = await loop.run("Summarize the project setup.", poll_interval=0.01)

    assert result.status == "completed"
    assert result.content == "The README confirms the project setup."
    assert result.rounds == 2
    assert result.tool_calls == 1
    assert runner.calls == [{
        "call_id": "provider-r1-read-1",
        "name": "read_file",
        "arguments": {"path": "README.md"},
    }]
    assert "TOOL RESULTS (JSON)" in session.requests[1][0]
    assert '"status":"complete"' in session.requests[1][0]
    assert session.requests[0][1] == FakeRegistry().get_all_tools(visible_only=True)


@pytest.mark.asyncio
async def test_provider_loop_does_not_execute_when_response_is_pending():
    session = FakeSession([_turn(None, status="response_pending")])
    runner = FakeRunner()
    loop = ProviderAgentLoop(session=session, tool_runner=runner, registry=FakeRegistry())

    result = await loop.run("Wait for the provider response.", response_timeout_seconds=0)

    assert result.status == "response_pending"
    assert result.reason_code == "response_pending"
    assert runner.calls == []


@pytest.mark.asyncio
async def test_provider_loop_stops_when_native_runner_pauses_for_approval():
    session = FakeSession([_turn(ProviderEnvelope(
        kind="tool_calls",
        tool_calls=(ProviderToolCall("write-1", "read_file", {"path": "README.md"}),),
    ))])
    runner = FakeRunner(pause=SimpleNamespace(status="paused", reason_code="approval_required"))
    loop = ProviderAgentLoop(session=session, tool_runner=runner, registry=FakeRegistry())

    result = await loop.run("Inspect the README.")

    assert result.status == "paused"
    assert result.reason_code == "approval_required"
    assert len(session.requests) == 1
    assert len(runner.calls) == 1


def test_provider_loop_factory_uses_native_policy_gated_browser_invoker():
    from app.skills.browser_use.provider_web_session import ProviderWebSession

    class NativeRunner:
        registry = FakeRegistry()

        async def invoke_provider_browser_tool(self, name, arguments):
            return f"{name}:{arguments}"

    runner = NativeRunner()
    loop = ProviderAgentLoop.from_tool_runner(runner)

    assert isinstance(loop.session, ProviderWebSession)
    assert loop.session._invoke == runner.invoke_provider_browser_tool
    assert loop.tool_runner is runner
    assert loop.registry is runner.registry


def test_provider_loop_factory_rejects_unwired_runner():
    with pytest.raises(TypeError, match="ToolBatchRunner"):
        ProviderAgentLoop.from_tool_runner(object())


@pytest.mark.asyncio
async def test_browser_model_client_converts_envelope_into_native_llm_tool_calls(monkeypatch):
    from app.agent.llm_client import LLMResponse
    from app.skills.browser_use.provider_agent_loop import ProviderBrowserModelClient
    from app.skills.browser_use.provider_response import ProviderEnvelope, ProviderToolCall

    class Session:
        def __init__(self, invoke):
            self.invoke = invoke
            self.received = None

        async def request_envelope(self, task_text, tools, **kwargs):
            self.received = (task_text, tools, kwargs)
            return SimpleNamespace(
                observation=SimpleNamespace(status="response_complete", failure_code=""),
                envelope=ProviderEnvelope(
                    kind="tool_calls",
                    tool_calls=(ProviderToolCall("browser-call-1", "read_file", {"path": "README.md"}),),
                ),
            )

    monkeypatch.setattr(
        "app.skills.browser_use.provider_agent_loop.ProviderWebSession",
        Session,
    )
    runner = SimpleNamespace(invoke_provider_browser_tool=lambda name, args: "ok")
    client = ProviderBrowserModelClient(base_client=SimpleNamespace(provider="codex"), tool_runner=runner)
    response = await client.chat_with_tools(
        [{"role": "user", "content": "Read the README"}],
        [{"name": "read_file", "parameters": {"type": "object"}}],
        system_prompt="Use tools safely.",
    )

    assert isinstance(response, LLMResponse)
    assert response.finish_reason == "tool_calls"
    assert response.tool_calls[0].call_id == "browser-call-1"
    assert response.tool_calls[0].tool_name == "read_file"
    assert "Use tools safely." in client._session.received[0]
    assert client._session.received[1][0]["name"] == "read_file"


@pytest.mark.asyncio
async def test_browser_model_client_compacts_initial_history_before_provider_submission(monkeypatch):
    from app.skills.browser_use.provider_agent_loop import ProviderBrowserModelClient
    from app.skills.browser_use.provider_response import ProviderEnvelope

    class Session:
        def __init__(self, invoke):
            self.task_text = ""

        async def request_envelope(self, task_text, tools, **kwargs):
            self.task_text = task_text
            return SimpleNamespace(
                observation=SimpleNamespace(status="response_complete", failure_code=""),
                envelope=ProviderEnvelope(kind="final", content="Ready."),
            )

    monkeypatch.setattr("app.skills.browser_use.provider_agent_loop.ProviderWebSession", Session)
    client = ProviderBrowserModelClient(
        base_client=SimpleNamespace(provider="codex"),
        tool_runner=SimpleNamespace(invoke_provider_browser_tool=lambda name, args: "ok"),
    )
    messages = [{"role": "user", "content": "Original task must survive compaction."}]
    messages.extend(
        {"role": "tool", "tool_call_id": f"call-{index}", "content": "large tool result " * 1200}
        for index in range(8)
    )

    response = await client.chat_with_tools(messages, [], system_prompt="Keep the task safe.")

    assert response.content == "Ready."
    assert len(client._session.task_text) <= 10_000
    assert "Original task must survive compaction." in client._session.task_text
    assert "Keep the task safe." in client._session.task_text


@pytest.mark.asyncio
async def test_browser_model_client_returns_final_answer_and_streams_it(monkeypatch):
    from app.skills.browser_use.provider_agent_loop import ProviderBrowserModelClient
    from app.skills.browser_use.provider_response import ProviderEnvelope

    class Session:
        def __init__(self, invoke):
            pass

        async def request_envelope(self, task_text, tools, **kwargs):
            return SimpleNamespace(
                observation=SimpleNamespace(status="response_complete", failure_code=""),
                envelope=ProviderEnvelope(kind="final", content="Task complete."),
            )

    monkeypatch.setattr("app.skills.browser_use.provider_agent_loop.ProviderWebSession", Session)
    client = ProviderBrowserModelClient(
        base_client=SimpleNamespace(provider="codex"),
        tool_runner=SimpleNamespace(invoke_provider_browser_tool=lambda name, args: "ok"),
    )
    streamed = []

    async def stream(text):
        streamed.append(text)

    response = await client.chat_with_tools(
        [{"role": "user", "content": "Finish"}], [], stream_callback=stream,
    )

    assert response.content == "Task complete."
    assert response.finish_reason == "stop"
    assert streamed == ["Task complete."]


@pytest.mark.asyncio
async def test_browser_model_client_enforces_tool_budget_across_turns(monkeypatch):
    from app.skills.browser_use.provider_agent_loop import ProviderBrowserModelClient
    from app.skills.browser_use.provider_response import ProviderEnvelope, ProviderToolCall
    from app.skills.browser_use.provider_web_session import ProviderWebError

    class Session:
        def __init__(self, invoke):
            self.responses = [
                ProviderEnvelope(kind="tool_calls", tool_calls=(
                    ProviderToolCall("call-1", "read_file", {"path": "a.txt"}),
                    ProviderToolCall("call-2", "read_file", {"path": "b.txt"}),
                )),
                ProviderEnvelope(kind="tool_calls", tool_calls=(
                    ProviderToolCall("call-3", "read_file", {"path": "c.txt"}),
                )),
            ]

        async def request_envelope(self, task_text, tools, **kwargs):
            return SimpleNamespace(
                observation=SimpleNamespace(status="response_complete", failure_code=""),
                envelope=self.responses.pop(0),
            )

    monkeypatch.setattr("app.skills.browser_use.provider_agent_loop.ProviderWebSession", Session)
    client = ProviderBrowserModelClient(
        base_client=SimpleNamespace(provider="codex"),
        tool_runner=SimpleNamespace(invoke_provider_browser_tool=lambda name, args: "ok"),
        max_tool_calls=2,
    )
    tools = [{"name": "read_file", "parameters": {"type": "object"}}]
    first = await client.chat_with_tools([{"role": "user", "content": "Inspect files"}], tools)
    assert len(first.tool_calls) == 2
    with pytest.raises(ProviderWebError) as error:
        await client.chat_with_tools([{"role": "user", "content": "Continue"}], tools)
    assert error.value.code == "provider_agent_tool_call_limit"
    assert client._tool_calls_issued == 2


@pytest.mark.asyncio
async def test_browser_model_client_zero_tool_budget_allows_final_but_rejects_tools(monkeypatch):
    from app.skills.browser_use.provider_agent_loop import ProviderBrowserModelClient
    from app.skills.browser_use.provider_response import ProviderEnvelope, ProviderToolCall
    from app.skills.browser_use.provider_web_session import ProviderWebError

    class Session:
        def __init__(self, invoke):
            self.responses = [
                ProviderEnvelope(kind="final", content="No tools needed."),
                ProviderEnvelope(kind="tool_calls", tool_calls=(
                    ProviderToolCall("call-1", "read_file", {"path": "a.txt"}),
                )),
            ]

        async def request_envelope(self, task_text, tools, **kwargs):
            return SimpleNamespace(
                observation=SimpleNamespace(status="response_complete", failure_code=""),
                envelope=self.responses.pop(0),
            )

    monkeypatch.setattr("app.skills.browser_use.provider_agent_loop.ProviderWebSession", Session)
    client = ProviderBrowserModelClient(
        base_client=SimpleNamespace(provider="codex"),
        tool_runner=SimpleNamespace(invoke_provider_browser_tool=lambda name, args: "ok"),
        max_tool_calls=0,
    )
    final = await client.chat_with_tools([{"role": "user", "content": "Answer"}], [])
    assert final.content == "No tools needed."
    with pytest.raises(ProviderWebError) as error:
        await client.chat_with_tools([{"role": "user", "content": "Use a tool"}], [])
    assert error.value.code == "provider_agent_tool_call_limit"
    assert client._tool_calls_issued == 0


@pytest.mark.asyncio
async def test_browser_model_client_refuses_images_instead_of_dropping_them():
    from app.skills.browser_use.provider_agent_loop import ProviderBrowserModelClient
    from app.skills.browser_use.provider_web_session import ProviderWebError

    client = ProviderBrowserModelClient(
        base_client=SimpleNamespace(provider="codex"),
        tool_runner=SimpleNamespace(invoke_provider_browser_tool=lambda name, args: "ok"),
    )
    with pytest.raises(ProviderWebError) as error:
        await client.chat_with_tools([{"role": "user", "content": "inspect", "images": [{"path": "x.png"}]}], [])
    assert error.value.code == "browser_provider_attachments_unsupported"


def test_compact_rollover_context_bounds_oversized_history_and_keeps_original_task():
    from app.skills.browser_use.provider_agent_loop import _compact_rollover_context

    messages = [
        {"role": "user", "content": "Original task: reconcile the payments; never submit duplicates."},
    ]
    messages.extend(
        {
            "role": "tool",
            "tool_call_id": f"payment-{index}",
            "status": "complete",
            "content": "payment receipt " + ("x" * 1800),
        }
        for index in range(2000)
    )

    compact = _compact_rollover_context("Never submit duplicate payments.", messages, "auto")

    assert len(compact) <= 48_000
    assert "Original task: reconcile the payments; never submit duplicates." in compact
    assert "Never submit duplicate payments." in compact
    assert "Older tool records exceeded the handoff size limit" in compact
    assert "payment-199" in compact


def test_compact_rollover_context_preserves_original_request_and_all_tool_results():
    from app.skills.browser_use.provider_agent_loop import _compact_rollover_context

    messages = [
        {"role": "user", "content": "Original task: publish the report."},
        {
            "role": "assistant",
            "tool_calls": [{
                "id": "publish-legacy-7",
                "type": "function",
                "function": {"name": "publish_report", "arguments": '{"report":"final"}'},
            }],
        },
        {"role": "assistant", "content": "I will inspect the files."},
        {"role": "tool", "tool_call_id": "write-1", "content": "status=complete; report_id=R-42"},
        {"role": "tool", "tool_call_id": "notify-2", "content": "status=complete; notification_id=N-9"},
        {"role": "assistant", "content": "Continue with verification."},
    ] + [{"role": "assistant", "content": f"Later note {index}"} for index in range(12)]

    compact = _compact_rollover_context("Follow safety policy.", messages, "auto")

    assert "Original task: publish the report." in compact
    assert '"tool_call_id":"write-1"' in compact
    assert '"tool_call_id":"notify-2"' in compact
    assert '"id":"publish-legacy-7"' in compact
    assert '"name":"publish_report"' in compact
    assert "report_id=R-42" in compact
    assert "notification_id=N-9" in compact
    assert "Follow safety policy." in compact


def test_compact_rollover_context_preserves_older_user_clarifications_in_order():
    from app.skills.browser_use.provider_agent_loop import _compact_rollover_context

    messages = [
        {"role": "user", "content": "Original task: prepare the deployment."},
        {"role": "assistant", "content": "I will inspect the project."},
        {"role": "user", "content": "Clarification one: do not change production."},
        {"role": "assistant", "content": "Understood."},
        {"role": "user", "content": "Clarification two: target staging only."},
    ] + [
        {"role": "assistant", "content": f"Intermediate reasoning note {index}"}
        for index in range(12)
    ]

    compact = _compact_rollover_context("Never deploy to production.", messages, "auto")

    first = compact.index("Original task: prepare the deployment.")
    clarification_one = compact.index("Clarification one: do not change production.")
    clarification_two = compact.index("Clarification two: target staging only.")
    recent = compact.index("Intermediate reasoning note 11")
    assert first < clarification_one < clarification_two < recent
    assert "Never deploy to production." in compact



@pytest.mark.asyncio
async def test_provider_loop_rejects_batch_that_exceeds_task_tool_call_budget():
    session = FakeSession([
        _turn(ProviderEnvelope(
            kind="tool_calls",
            tool_calls=(
                ProviderToolCall("read-1", "read_file", {"path": "README.md"}),
                ProviderToolCall("read-2", "read_file", {"path": "pyproject.toml"}),
            ),
        )),
    ])
    runner = FakeRunner()
    loop = ProviderAgentLoop(session=session, tool_runner=runner, registry=FakeRegistry())

    result = await loop.run("Inspect the project.", max_tool_calls=1)

    assert result.status == "tool_call_limit"
    assert result.reason_code == "provider_agent_tool_call_limit"
    assert result.tool_calls == 0
    assert runner.calls == []


@pytest.mark.asyncio
async def test_provider_loop_enforces_tool_call_budget_across_rounds():
    session = FakeSession([
        _turn(ProviderEnvelope(
            kind="tool_calls",
            tool_calls=(
                ProviderToolCall("read-1", "read_file", {"path": "README.md"}),
                ProviderToolCall("read-2", "read_file", {"path": "pyproject.toml"}),
            ),
        )),
        _turn(ProviderEnvelope(
            kind="tool_calls",
            tool_calls=(ProviderToolCall("read-3", "read_file", {"path": "LICENSE"}),),
        )),
    ])
    runner = FakeRunner()
    loop = ProviderAgentLoop(session=session, tool_runner=runner, registry=FakeRegistry())

    result = await loop.run("Inspect the project.", max_tool_calls=2)

    assert result.status == "tool_call_limit"
    assert result.tool_calls == 2
    assert len(runner.calls) == 2
    assert len(session.requests) == 2


@pytest.mark.asyncio
async def test_provider_loop_zero_tool_budget_still_allows_final_answer():
    session = FakeSession([
        _turn(ProviderEnvelope(kind="final", content="No tools were needed.")),
    ])
    runner = FakeRunner()
    loop = ProviderAgentLoop(session=session, tool_runner=runner, registry=FakeRegistry())

    result = await loop.run("Answer from existing context.", max_tool_calls=0)

    assert result.status == "completed"
    assert result.content == "No tools were needed."
    assert result.tool_calls == 0
    assert runner.calls == []


@pytest.mark.asyncio
async def test_provider_loop_zero_tool_budget_blocks_first_tool_batch():
    session = FakeSession([
        _turn(ProviderEnvelope(
            kind="tool_calls",
            tool_calls=(ProviderToolCall("read-1", "read_file", {"path": "README.md"}),),
        )),
    ])
    runner = FakeRunner()
    loop = ProviderAgentLoop(session=session, tool_runner=runner, registry=FakeRegistry())

    result = await loop.run("Do not use tools.", max_tool_calls=0)

    assert result.status == "tool_call_limit"
    assert result.reason_code == "provider_agent_tool_call_limit"
    assert result.tool_calls == 0
    assert runner.calls == []


@pytest.mark.asyncio
async def test_browser_model_client_tool_budget_survives_durable_run_resume(monkeypatch):
    from app.skills.browser_use.provider_agent_loop import ProviderBrowserModelClient
    from app.skills.browser_use.provider_response import ProviderEnvelope, ProviderToolCall
    from app.skills.browser_use.provider_web_session import ProviderWebError

    class Session:
        responses = []

        def __init__(self, invoke):
            pass

        async def request_envelope(self, task_text, tools, **kwargs):
            return SimpleNamespace(
                observation=SimpleNamespace(status="response_complete", failure_code=""),
                envelope=self.responses.pop(0),
            )

    class Journal:
        def __init__(self):
            self.count = 1

        def reserve_tool_call_budget(self, run_id, **kwargs):
            assert run_id == "durable-run-1"
            assert kwargs["exclude_tool_prefix"] == "mcp__chrome-devtools__"
            used = self.count
            allowed = used + kwargs["requested_calls"] <= kwargs["max_tool_calls"]
            if allowed:
                self.count += kwargs["requested_calls"]
            return {"allowed": allowed, "used": used + (kwargs["requested_calls"] if allowed else 0)}

    journal = Journal()
    durable_run = SimpleNamespace(run_id="durable-run-1", journal=journal, owner_instance_id="owner-a", attempt=1)
    lifecycle = SimpleNamespace(durable_run=durable_run)
    runner = SimpleNamespace(
        lifecycle=lifecycle,
        invoke_provider_browser_tool=lambda name, args: "ok",
    )
    monkeypatch.setattr("app.skills.browser_use.provider_agent_loop.ProviderWebSession", Session)

    # The first client represents an earlier attempt. One model tool operation
    # is already committed in the durable journal before the process resumes.
    Session.responses = [
        ProviderEnvelope(kind="tool_calls", tool_calls=(
            ProviderToolCall("resume-call-1", "read_file", {"path": "a.txt"}),
        )),
    ]
    resumed_client = ProviderBrowserModelClient(
        base_client=SimpleNamespace(provider="codex"),
        tool_runner=runner,
        max_tool_calls=1,
    )
    with pytest.raises(ProviderWebError) as error:
        await resumed_client.chat_with_tools([{"role": "user", "content": "Continue"}], [])
    assert error.value.code == "provider_agent_tool_call_limit"
    assert resumed_client._tool_calls_issued == 0


@pytest.mark.asyncio
async def test_browser_model_client_uses_real_journal_budget_after_resume(tmp_path, monkeypatch):
    from app.agent.database import Database
    from app.agent.durable.journal import Journal
    from app.skills.browser_use.provider_agent_loop import ProviderBrowserModelClient
    from app.skills.browser_use.provider_response import ProviderEnvelope, ProviderToolCall
    from app.skills.browser_use.provider_web_session import ProviderWebError
    from app.agent.tool_observations import DEVTOOLS_PREFIX

    class Session:
        def __init__(self, invoke):
            pass

        async def request_envelope(self, task_text, tools, **kwargs):
            return SimpleNamespace(
                observation=SimpleNamespace(status="response_complete", failure_code=""),
                envelope=ProviderEnvelope(kind="tool_calls", tool_calls=(
                    ProviderToolCall("after-restart", "read_file", {"path": "next.txt"}),
                )),
            )

    db = Database(tmp_path / "agent.db")
    db.init_db()
    db.create_conversation("resume-chat", "Resume", workspace_dir="C:/work")
    journal = Journal(db)
    created = journal.create_run(
        run_id="resume-budget-run",
        conversation_id="resume-chat",
        execution_source="desktop",
        owner_instance_id="owner-a",
        turn_id="resume-turn",
        workspace_dir="C:/work",
    )
    common = {
        "run_id": "resume-budget-run",
        "owner_instance_id": "owner-a",
        "attempt": int(created["attempt"]),
        "operation_kind": "browser_action",
        "effect_class": "read_only",
    }
    journal.prepare_operation(
        **common, operation_id="persisted-task-tool",
        tool_name="browser_action",
    )
    journal.prepare_operation(
        **common, operation_id="persisted-browser-transport",
        tool_name=f"{DEVTOOLS_PREFIX}click",
    )
    monkeypatch.setattr(
        "app.skills.browser_use.provider_agent_loop.ProviderWebSession", Session
    )

    # A newly constructed client models a resumed process: its in-memory
    # counter is empty, so only the durable journal can preserve the budget.
    runner = SimpleNamespace(
        lifecycle=SimpleNamespace(
            durable_run=SimpleNamespace(run_id="resume-budget-run", journal=journal, owner_instance_id="owner-a", attempt=int(created["attempt"]))
        ),
        invoke_provider_browser_tool=lambda name, args: "ok",
    )
    resumed_client = ProviderBrowserModelClient(
        base_client=SimpleNamespace(provider="codex"),
        tool_runner=runner,
        max_tool_calls=1,
    )
    with pytest.raises(ProviderWebError) as error:
        await resumed_client.chat_with_tools(
            [{"role": "user", "content": "Continue the task"}], []
        )

    assert error.value.code == "provider_agent_tool_call_limit"
    assert resumed_client._tool_calls_issued == 0
    assert journal.count_operations("resume-budget-run") == 2
    assert journal.count_operations(
        "resume-budget-run", exclude_tool_prefix=DEVTOOLS_PREFIX
    ) == 1
    db.close()


@pytest.mark.asyncio
async def test_browser_model_client_durable_budget_counts_only_non_devtools_operations(monkeypatch):
    from app.skills.browser_use.provider_agent_loop import ProviderBrowserModelClient
    from app.skills.browser_use.provider_response import ProviderEnvelope, ProviderToolCall

    class Session:
        def __init__(self, invoke):
            pass

        async def request_envelope(self, task_text, tools, **kwargs):
            return SimpleNamespace(
                observation=SimpleNamespace(status="response_complete", failure_code=""),
                envelope=ProviderEnvelope(kind="tool_calls", tool_calls=(
                    ProviderToolCall("call-1", "read_file", {"path": "a.txt"}),
                )),
            )

    class Journal:
        def reserve_tool_call_budget(self, run_id, **kwargs):
            assert kwargs["exclude_tool_prefix"] == "mcp__chrome-devtools__"
            return {"allowed": True, "used": kwargs["requested_calls"]}

    runner = SimpleNamespace(
        lifecycle=SimpleNamespace(durable_run=SimpleNamespace(run_id="durable-run-2", journal=Journal(), owner_instance_id="owner-a", attempt=1)),
        invoke_provider_browser_tool=lambda name, args: "ok",
    )
    monkeypatch.setattr("app.skills.browser_use.provider_agent_loop.ProviderWebSession", Session)
    client = ProviderBrowserModelClient(
        base_client=SimpleNamespace(provider="codex"),
        tool_runner=runner,
        max_tool_calls=1,
    )
    response = await client.chat_with_tools([{"role": "user", "content": "Read"}], [])
    assert response.finish_reason == "tool_calls"
    assert client._tool_calls_issued == 1


@pytest.mark.asyncio
async def test_browser_model_client_reserves_budget_before_turnloop_dispatch_survives_restart(tmp_path, monkeypatch):
    from app.agent.database import Database
    from app.agent.durable.journal import Journal
    from app.skills.browser_use.provider_agent_loop import ProviderBrowserModelClient
    from app.skills.browser_use.provider_response import ProviderEnvelope, ProviderToolCall
    from app.skills.browser_use.provider_web_session import ProviderWebError

    class Session:
        responses = []

        def __init__(self, invoke):
            pass

        async def request_envelope(self, task_text, tools, **kwargs):
            return SimpleNamespace(
                observation=SimpleNamespace(status="response_complete", failure_code=""),
                envelope=self.responses.pop(0),
            )

    db = Database(tmp_path / "budget-reservation.db")
    db.init_db()
    db.create_conversation("reservation-chat", "Reservation", workspace_dir="C:/work")
    journal = Journal(db)
    run = journal.create_run(
        run_id="reservation-run",
        conversation_id="reservation-chat",
        execution_source="desktop",
        owner_instance_id="owner-a",
        turn_id="reservation-turn",
        workspace_dir="C:/work",
    )
    monkeypatch.setattr("app.skills.browser_use.provider_agent_loop.ProviderWebSession", Session)

    runner = SimpleNamespace(
        lifecycle=SimpleNamespace(durable_run=SimpleNamespace(
            run_id="reservation-run", journal=journal, owner_instance_id="owner-a",
            attempt=int(run["attempt"]),
        )),
        invoke_provider_browser_tool=lambda name, args: "ok",
    )
    first_client = ProviderBrowserModelClient(
        base_client=SimpleNamespace(provider="codex"), tool_runner=runner, max_tool_calls=1,
    )
    Session.responses = [ProviderEnvelope(kind="tool_calls", tool_calls=(
        ProviderToolCall("never-dispatched", "read_file", {"path": "report.txt"}),
    ))]

    # Simulate a crash immediately after the model response: TurnLoop never
    # receives the call, and no run_operations row exists.
    first_response = await first_client.chat_with_tools(
        [{"role": "user", "content": "Read the report"}], [],
    )
    assert first_response.finish_reason == "tool_calls"
    assert journal.count_operations("reservation-run", exclude_tool_prefix="mcp__chrome-devtools__") == 0
    reserved = db.fetchone(
        "SELECT COALESCE(SUM(requested_calls), 0) AS n FROM run_tool_budget_reservations WHERE run_id = ?",
        ("reservation-run",),
    )
    assert int(reserved["n"]) == 1

    # A fresh adapter has no local counter, but the durable reservation blocks
    # another batch before it can be returned to TurnLoop.
    resumed_client = ProviderBrowserModelClient(
        base_client=SimpleNamespace(provider="codex"), tool_runner=runner, max_tool_calls=1,
    )
    Session.responses = [ProviderEnvelope(kind="tool_calls", tool_calls=(
        ProviderToolCall("retry-after-crash", "read_file", {"path": "report.txt"}),
    ))]
    with pytest.raises(ProviderWebError) as error:
        await resumed_client.chat_with_tools(
            [{"role": "user", "content": "Continue reading"}], [],
        )
    assert error.value.code == "provider_agent_tool_call_limit"
    assert resumed_client._tool_calls_issued == 0
    db.close()


@pytest.mark.asyncio
async def test_journal_tool_budget_reservation_is_idempotent_and_atomic(tmp_path):
    from app.agent.database import Database
    from app.agent.durable.journal import Journal

    db = Database(tmp_path / "budget-atomic.db")
    db.init_db()
    db.create_conversation("budget-chat", "Budget", workspace_dir="C:/work")
    journal = Journal(db)
    run = journal.create_run(
        run_id="budget-run", conversation_id="budget-chat", execution_source="desktop",
        owner_instance_id="owner-a", turn_id="budget-turn", workspace_dir="C:/work",
    )
    journal.prepare_operation(
        run_id="budget-run",
        operation_id="preexisting-task-operation",
        owner_instance_id="owner-a",
        attempt=int(run["attempt"]),
        operation_kind="browser_action",
        effect_class="read_only",
        tool_name="browser_action",
    )
    args = {
        "reservation_id": "provider-budget-batch-one",
        "owner_instance_id": "owner-a",
        "attempt": int(run["attempt"]),
        "requested_calls": 2,
        "max_tool_calls": 3,
        "exclude_tool_prefix": "mcp__chrome-devtools__",
    }
    first = journal.reserve_tool_call_budget("budget-run", **args)
    duplicate = journal.reserve_tool_call_budget("budget-run", **args)
    rejected = journal.reserve_tool_call_budget(
        "budget-run", **{**args, "reservation_id": "provider-budget-batch-two", "requested_calls": 2},
    )
    assert first == {"allowed": True, "used": 3, "reserved": 2}
    assert duplicate == first
    assert rejected == {"allowed": False, "used": 3, "reserved": 0}
    db.close()


def test_browser_model_client_exposes_browser_provider_metadata():
    from app.skills.browser_use.provider_agent_loop import ProviderBrowserModelClient

    runner = SimpleNamespace(invoke_provider_browser_tool=lambda name, args: "ok")
    client = ProviderBrowserModelClient(
        base_client=SimpleNamespace(provider="openai"),
        tool_runner=runner,
    )

    assert client.provider == "codex"
    assert client.model_name == "chatgpt-browser-ui"
    assert client.supports_vision is False

