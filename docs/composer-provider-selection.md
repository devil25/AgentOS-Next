# Composer Provider Selection

## Product requirement

Provider selection belongs in the message composer. A user chooses the execution route immediately before sending a task; Settings must not be the only place to choose a route.

The embedded-browser route must keep authentication and provider interaction inside AgentOS-Next's embedded browser. It must not silently fall back to an external browser or require an API key.

## Current verified implementation boundary

- The backend has a structured browser-provider route for ChatGPT.
- The browser-provider setting currently lives in the global LLM settings object as `llm.browser_provider_enabled`.
- ChatGPT website requests use the embedded browser session and AgentOS tool execution remains subject to the existing permission and approval system.
- Gemini, DeepSeek, and Z.ai may be recognized as sites, but their structured AgentOS tool protocol is not verified in this branch. They must remain unavailable for agent-task submission until a provider-specific adapter passes protocol and safety tests.
- The separate ChatGPT-account OAuth/API route is not the desired embedded-website route and must not be used as a substitute for it.
- Image attachments are not supported by the current website-provider route.

## Required implementation

1. Add a composer-level route selector adjacent to the model/permission controls:
   - ChatGPT website (embedded browser)
   - Configured API/model connection
   - Additional website providers only when their protocol adapter is verified.
2. Persist the selected route per user preference, while allowing a per-message override if the product architecture supports it without racing global settings.
3. Ensure the selected route is included in the task/run request and resolved server-side; never infer a provider from the currently visible browser URL alone.
4. For website mode, validate that the selected provider is signed in and the structured protocol is available before accepting a task. Show a clear actionable error if not.
5. Keep all tool execution behind the existing AgentOS policy, approval, durable-budget, and audit paths. Provider-originated tool calls must never dispatch directly.
6. Add tests for route selection, persistence, request routing, signed-out states, unsupported providers, and tool dispatch.
7. Make the embedded browser the only authentication surface for website providers. If the OAuth/API account connection is retained, label it as a separate optional connection and do not force it for website mode.

## Acceptance criteria

- A user can choose ChatGPT website from the composer and send a text-only task without configuring an API key.
- The task is handled through the signed-in embedded ChatGPT tab, with structured tool calls returned to AgentOS and executed through its policy-controlled tool runner.
- Selecting an unsupported website provider is blocked before any prompt is submitted, with a clear explanation.
- Changing provider selection does not silently mutate or corrupt the saved API model selection.
- Existing API and Ollama/local model routes continue to work unchanged.
- No changes are made to `main`; this work remains isolated on a feature branch until user testing and explicit approval.
