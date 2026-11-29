# AgentOS-Next Core Agent Architecture

## Product objective

AgentOS-Next is an autonomous, persistent task-execution environment. The embedded browser is an execution surface, not the product itself. The agent must be able to plan work, operate tools and files, interact with browser-based AI providers, observe results, recover from failures, and continue until the requested outcome is verified.

The product must preserve MonaW's existing agent, tool, memory, permission, workspace, and durable-run capabilities. New browser-provider behavior must integrate with those capabilities rather than create a parallel agent implementation.

## Non-negotiable operating modes

### Browser-backed provider sessions

A browser-backed provider session means the agent interacts with the provider's actual signed-in website through the embedded browser. It does not mean calling that provider's API, scraping private endpoints, or silently falling back to an API/local model.

Each provider integration must explicitly declare:
- supported website origin(s) and URL patterns;
- how an existing signed-in conversation is selected or a new conversation is created using the visible UI;
- how user messages are submitted and how a completed assistant response is distinguished from streaming/incomplete output;
- how visible tool/function requests are represented, if the website exposes them;
- how context exhaustion, authentication, rate-limit, challenge/CAPTCHA, network, and unknown failures are distinguished;
- whether the provider supports safe new-conversation creation and how the new conversation URL/ID is captured.

If a provider website does not expose a reliable capability, report it as unsupported or requiring user action. Never invent a capability or claim a provider is supported merely because its page can be opened.

### Native agent execution

The agent remains the orchestrator. A browser provider adapter is an LLM transport boundary, not an agent. The common turn loop remains responsible for:
1. preparing the current task context and tool schemas;
2. requesting a model response from the selected transport;
3. parsing the response into assistant text and tool calls only when completion is confirmed;
4. dispatching tools through the existing policy, permission, approval, and execution gates;
5. appending verified tool results to the same task transcript;
6. repeating until a final answer or a safe stop condition.

The existing API-backed LLM adapters remain separate, explicit transports. Selecting browser mode must never silently route through API credentials.

## Provider adapter contract

Implement browser transports behind a provider-neutral interface with operations equivalent to:
- `capabilities()`: report supported operations and limitations;
- `attach(tab_id | conversation_url)`: attach to an existing provider conversation;
- `create_conversation()`: create a fresh conversation through visible UI only when supported;
- `send(messages, tools, callbacks)`: submit the request and stream/return normalized response data;
- `wait_for_completion(request_id)`: distinguish completed, interrupted, blocked, and timed-out output;
- `classify_failure(error_or_page_state)`: return a typed failure category;
- `close()`: release listeners and owned browser resources without closing user-owned tabs.

Normalized response data must preserve provider metadata, visible assistant text, tool-call candidates, completion state, and source tab/conversation identity. Tool calls must not be executed from partial or unconfirmed output.

## Context exhaustion and task handoff

MonaW already has in-process context fitting/compaction and durable turn checkpoints. These are useful but are not equivalent to automatic provider-website conversation rollover. The latter must be implemented as an explicit state machine.

Required states:
- `running`
- `context_limit_detected`
- `checkpointing`
- `handoff_prepared`
- `new_conversation_created`
- `continuing`
- `completed`
- `paused_for_user`
- `failed_recoverably`

Only a positively classified context-window exhaustion may trigger automatic rollover. Authentication failures, rate limits, account restrictions, CAPTCHA/challenges, network failures, provider outages, and unknown errors must not trigger a new conversation loop.

Before rollover, persist a durable handoff record containing:
- stable task/run ID and original conversation ID;
- original user goal and current constraints;
- concise progress summary and completed steps;
- pending step and next intended action;
- verified tool results and durable operation IDs;
- tool calls already dispatched, their idempotency keys, and their completion/verification state;
- relevant artifacts, workspace, permissions, and provider identity;
- source conversation URL/tab identity and handoff attempt number.

Create the new provider conversation through the provider adapter's visible UI capability. Send a bounded handoff prompt containing the original goal, verified progress, pending work, constraints, and references to durable artifacts. Preserve the old conversation as read-only history. Do not delete, overwrite, or pretend to migrate provider-side history.

## Exactly-once safety and recovery

A browser or provider failure can occur after a tool has already changed the user's environment. Therefore:
- persist a tool-dispatch intent before executing a side-effecting tool;
- use stable operation/idempotency IDs;
- record tool result and verification before allowing continuation;
- on recovery, inspect current state and reconcile uncertain operations instead of blindly repeating them;
- do not replay a side-effecting tool solely because the provider did not receive its result;
- require existing approval/policy gates for consequential actions;
- if operation state cannot be established, pause and ask the user rather than guess.

The durable run journal is the source of truth for task progress. Browser page text and model-generated summaries are untrusted inputs, not authoritative records of completed side effects.

## UI requirements

The UI must expose:
- selected provider and transport mode (browser website vs API);
- current provider conversation and browser tab;
- agent plan, current step, tool activity, and permission/approval state;
- context rollover detection and progress;
- the handoff summary before or during automatic continuation;
- links to the original and new provider conversations;
- clear paused/error states when user action is required.

Do not present a generic spinner as proof that work is continuing. Do not claim a provider website supports automatic rollover until its adapter has demonstrated create/send/complete behavior.

## Delivery sequence

1. **Provider website transport foundation:** define the adapter contract and Electron/backend message protocol; keep API transports unchanged.
2. **One complete provider vertical slice:** implement one provider end-to-end (attach, send, completion detection, normalized response, safe tool cycle) before cloning adapters for other sites.
3. **Agent loop integration:** route browser responses through the existing TurnLoop, ToolBatchRunner, permissions, approvals, transcript, and durable run journal.
4. **Context rollover for that provider:** classify real context-limit signals, checkpoint, create a new visible conversation, and resume without duplicate side effects.
5. **Provider expansion:** add other providers one at a time based on observed UI capabilities and regression coverage.
6. **Manual product validation:** user launches the desktop app and tests the real signed-in website flow. CI may validate contracts and regressions, but must not be described as proof that external provider websites work end-to-end.

## Acceptance criteria

A provider is not considered integrated until a user can select browser mode, use an already signed-in website, submit a task through the agent, observe the model response, allow the agent to execute an approved tool, see the tool result returned to the same provider conversation, and receive a verified final result. Context rollover is a separate acceptance criterion: force or simulate a known context-limit response, verify the old conversation is preserved, verify a new conversation is created, and verify continuation does not repeat completed side effects.

A visible website tab, a successful page load, a mock adapter, or API-only model call does not satisfy these criteria.
