# AgentOS-Next — Product Identity and Architecture

## Product identity

**AgentOS-Next** is an agentic desktop operating environment: it coordinates AI reasoning, plans work, executes approved actions across the user's desktop and browser, observes outcomes, and maintains continuity until a task is complete.

**Product promise:** Think with any supported AI. Act through one controlled agent. Verify every important result.

## Responsibility model

- **Reasoning providers (the brain):** the architecture is provider-neutral, but the currently verified structured browser-UI adapter is ChatGPT only. Gemini, DeepSeek, and Z.ai are recognized by host detection but are blocked before prompt submission until their UI protocols are implemented and verified. Browser mode does not silently fall back to a provider API.
- **AgentOS-Next (the executive agent):** owns task state, planning protocol, permissions, execution, observation, verification, recovery, and continuity. A model proposes; AgentOS-Next validates and controls actions.
- **Execution capabilities:** embedded browser, browser companion/extension, files and workspace, PowerShell/terminal, desktop interaction, MCP, and skills. Each capability must have explicit policy and observable results.
- **User:** remains in control through permission settings, approval requests, and visible execution history.

## Core interaction cycle

1. Receive the user's goal and relevant conversation context.
2. Ask the selected reasoning provider to plan or decide the next step.
3. Parse a structured AgentOS instruction and validate its schema, scope, and permissions.
4. Execute one authorized action through the appropriate runtime.
5. Observe the actual result and verify it against the expected outcome.
6. Return the observation to the reasoning provider for the next decision.
7. Persist checkpoints and resume safely after interruptions or context limits.

A natural-language model response is not itself proof that an action happened. Completion claims must be grounded in execution observations.

## Design principles

- Provider-neutral: no single model vendor owns the product identity or task state.
- Local-first: keep application state, task history, and user data on the user's machine where practical.
- Least privilege: approvals and scoped permissions apply to real execution actions.
- Observable: show what the agent is doing, what changed, and what was verified.
- Recoverable: persist checkpoints, deduplicate only when safe, and support intentional repeated actions.
- Compatible: preserve MonaW's proven desktop, backend, storage, skills, MCP, and permission foundations while evolving them deliberately.

## Brand system

- Name: **AgentOS-Next** (exact spelling and capitalization).
- Short descriptor: **Autonomous Desktop Agent**.
- Tagline: **Think. Act. Verify.**
- Visual direction: precise, technical, calm, and capable; deep navy surfaces with cyan/sky-blue and indigo accents.
- Mark: an abstract connected system/agent symbol with a central execution core and linked nodes.
- Avoid inherited MonaW/mascot naming in user-facing product surfaces. Internal compatibility identifiers and existing data directories must not be renamed until migration and backward compatibility are explicitly implemented.

## Delivery sequence

1. Identity foundation: application metadata, visible naming, brand mark, startup and About surfaces, and product documentation.
2. Architecture discovery: map existing Electron, React, FastAPI, agent loop, browser extension, storage, permissions, and model-provider seams.
3. Embedded browser foundation: Electron-owned `WebContentsView` tabs, a dedicated persistent browser session, secure IPC boundaries, strict HTTP(S)-only navigation, and deny-by-default site permissions. The native CDP peer now connects the existing `mcp__chrome-devtools__*` BrowserTools pipeline to these views; the external Chrome companion remains a compatibility option.
4. Provider adapter: the first end-to-end structured browser-UI adapter is implemented for ChatGPT. Gemini, DeepSeek, and Z.ai remain explicitly unsupported until each has a tested composer, response, and conversation lifecycle adapter.
5. Execution runtime integration: the browser-hosted model adapter now returns validated tool calls to the original TurnLoop and ToolBatchRunner. Existing policy, approvals, cancellation, durable execution, observations, and verification remain authoritative.
6. Provider context continuity: ChatGPT context exhaustion is detected from explicit UI evidence. AgentOS-Next starts a verified fresh conversation, sends a deterministic compact handoff, preserves user instructions and historical tool records, and retries once only. Other providers are not rolled over.

## Existing context and recovery foundations

MonaW already provides important foundations that AgentOS-Next should extend rather than replace:

- Live context fitting compacts older completed rounds into a bounded continuation summary while preserving protected user instructions and recent context.
- Turn restoration rebuilds conversation history from persisted messages and compaction checkpoints.
- Durable runs persist task checkpoints and verified operation evidence; safe paused runs can be explicitly resumed without replaying their original user input or blindly repeating external effects.

The browser-hosted ChatGPT adapter now adds provider-side continuity on top of those foundations: it detects explicit context exhaustion, creates a fresh ChatGPT conversation through the visible UI, and sends a compact deterministic handoff. The handoff preserves the original request, all user clarifications, historical tool-call/result records, and recent context; oversized individual values are marked as truncated and the model is instructed to consult durable execution history before acting. The old provider conversation remains in the browser history. The adapter retries only once and never replays on a pending or ambiguous response. This is not yet a universal multi-provider continuity feature.

## Current implementation boundary

The desktop branch contains native Electron `WebContentsView` tabs and an authenticated CDP transport to the existing browser automation server. The transport maps Electron webContents IDs to the existing page registry and forwards CDP commands and events. The original `BrowserTools` pipeline remains responsible for URL policy, permission checks, action authorization, snapshots, and effect verification; Electron is only the transport and view host. The external Chrome companion remains available as a fallback. The optional browser-provider setting routes model requests through the selected visible ChatGPT tab; structured responses are strictly parsed and unknown tools or malformed envelopes are rejected. Tool calls then return to the original AgentOS runtime rather than executing in the provider page. Gemini, DeepSeek, and Z.ai are detected but blocked before submission. Image attachments are not supported by this transport yet. Manual desktop validation remains necessary; CI success does not prove a signed-in live provider session.

## Compatibility guardrails

- Keep existing MonaW backend modules, database schemas, runtime paths, environment variables, and user-data locations intact during the identity foundation.
- Do not rename internal MONAW identifiers in bulk. Introduce explicit compatibility/migration code before any data-path or protocol migration.
- Do not claim live multi-provider support: only the ChatGPT structured browser-UI protocol is currently verified. Do not claim successful live account operation until manually exercised in the running desktop app.
