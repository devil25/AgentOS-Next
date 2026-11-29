import asyncio
import json
from types import SimpleNamespace

import pytest

from app.agent.harness.tool_protocol import ToolCallResult
from app.agent.harness.tool_runner import ToolBatchRunner
from app.agent.tool_observations import DEVTOOLS_PREFIX


def _runner(*, allowed=True, name="take_snapshot"):
    runner = object.__new__(ToolBatchRunner)
    prepared = SimpleNamespace(
        rejection=None,
        policy_decision=SimpleNamespace(allowed=allowed, risk="low"),
        tool_name=f"{DEVTOOLS_PREFIX}{name}",
        arguments={"pageId": 7},
        call_id="provider-browser-test",
        active_key="provider-browser-test:0",
        action_id="action-test",
        obs_tool_started_at=0.0,
    )
    calls = {"prepared": [], "started": 0, "invoked": 0, "finished": 0}
    runner._prepare = lambda call, steps: (calls["prepared"].append(call) or prepared)
    runner._start = lambda item: calls.__setitem__("started", calls["started"] + 1)

    async def invoke(item):
        calls["invoked"] += 1
        return ToolCallResult.from_output(
            call_id=item.call_id, name=item.tool_name, output='{"status":"ok","snapshot":"ready"}',
        )

    runner._invoke_prepared_tool = invoke
    runner.recovery = SimpleNamespace(
        policy_blocked=lambda **kwargs: SimpleNamespace(output='{"status":"blocked","reason_code":"policy_denied"}'),
    )
    runner.ledger = SimpleNamespace(
        record_output=lambda *args: None,
        get=lambda key: SimpleNamespace(duration_ms=1),
        finish=lambda key: calls.__setitem__("finished", calls["finished"] + 1),
    )
    runner.emit = lambda event: None
    runner.observer = SimpleNamespace(tool_finished=lambda *args, **kwargs: None)
    runner.history = []
    return runner, calls


def test_provider_browser_dispatch_runs_allowlisted_action_through_policy_path():
    runner, calls = _runner(allowed=True)

    output = asyncio.run(runner.invoke_provider_browser_tool("take_snapshot", {"pageId": 7}))

    assert json.loads(output) == {"status": "ok", "snapshot": "ready"}
    assert calls["prepared"][0]["name"] == f"{DEVTOOLS_PREFIX}take_snapshot"
    assert calls["prepared"][0]["arguments"] == {"pageId": 7}
    assert calls["started"] == calls["invoked"] == calls["finished"] == 1
    assert runner.history[0]["tool_name"] == f"{DEVTOOLS_PREFIX}take_snapshot"


def test_provider_browser_dispatch_does_not_execute_policy_blocked_action():
    runner, calls = _runner(allowed=False)

    output = asyncio.run(runner.invoke_provider_browser_tool("take_snapshot", {"pageId": 7}))

    assert json.loads(output)["status"] == "blocked"
    assert calls["started"] == calls["invoked"] == calls["finished"] == 0
    assert runner.history == []


def test_provider_browser_dispatch_allows_click_through_policy_path():
    runner, calls = _runner(allowed=True, name="click")

    output = asyncio.run(runner.invoke_provider_browser_tool("click", {"pageId": 7, "uid": "9"}))

    assert json.loads(output)["status"] == "ok"
    assert calls["prepared"][0]["name"] == f"{DEVTOOLS_PREFIX}click"
    assert calls["started"] == calls["invoked"] == calls["finished"] == 1


def test_provider_browser_dispatch_rejects_non_transport_tools():
    runner, calls = _runner(allowed=True)

    with pytest.raises(ValueError, match="does not permit"):
        asyncio.run(runner.invoke_provider_browser_tool("evaluate_script", {"pageId": 7, "code": "alert(1)"}))

    assert calls["prepared"] == []
    assert calls["invoked"] == 0
