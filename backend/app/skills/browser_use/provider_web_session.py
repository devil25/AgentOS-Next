"""Visible-UI transport primitives for browser-hosted model providers.

The invoker must be the application's normal browser-tool dispatch path so its
permission checks and one-use approvals remain in force. This module never
uses provider APIs, private endpoints, page JavaScript, or stored credentials.
"""
from __future__ import annotations

import asyncio
import difflib
import json
import re
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .provider_sites import (
    ProviderFailure,
    ProviderSite,
    can_create_conversation,
    classify_provider_failure,
    identify_provider,
    supports_structured_protocol,
)
from .provider_response import ProviderEnvelope
from .provider_response_snapshot import (
    ProviderResponseMarkers,
    ProviderSnapshotError,
    build_provider_envelope_prompt,
    extract_provider_envelope,
)

BrowserToolInvoker = Callable[[str, dict[str, Any]], Awaitable[Any]]

_PAGE_LINE = re.compile(r"^\s*(\d+):\s*(.*?)\s*(?:\[selected\])?\s*$")
_NODE_LINE = re.compile(r'^\s*uid=([^\s]+)\s+(?:(textbox|searchbox|combobox)\s+)?(?:"([^"]*)")?(.*)$')


class ProviderWebError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class ProviderPage:
    page_id: int
    url: str
    site: ProviderSite


@dataclass(frozen=True, slots=True)
class ProviderSubmission:
    provider: str
    page_id: int
    composer_uid: str
    status: str
    snapshot: str
    before_snapshot: str = ""


@dataclass(frozen=True, slots=True)
class ProviderResponseObservation:
    status: str
    provider: str
    page_id: int
    snapshot: str
    elapsed_seconds: float
    failure_code: str = ""


@dataclass(frozen=True, slots=True)
class ProviderEnvelopeTurn:
    markers: ProviderResponseMarkers
    submission: ProviderSubmission
    observation: ProviderResponseObservation
    envelope: ProviderEnvelope | None


_FAILED_TOOL_STATUSES = {
    "access_grant_required", "approval_required", "blocked", "cancelled",
    "canceled", "denied", "error", "failed", "pending", "rejected",
}


def _raise_for_tool_failure(payload: Any) -> None:
    if not isinstance(payload, dict):
        return
    status = str(payload.get("status") or "").strip().casefold()
    if payload.get("isError") or payload.get("is_error") or status in _FAILED_TOOL_STATUSES:
        code = str(payload.get("reason_code") or payload.get("error_code") or payload.get("code") or status or "browser_tool_error")
        detail = payload.get("error") or payload.get("message") or payload.get("result") or payload
        raise ProviderWebError(code, f"Browser tool did not complete ({status or 'error'}): {detail}")


def _tool_text(result: Any, *, _depth: int = 0) -> str:
    """Extract readable text from native or JSON-serialized MCP results.

    ToolBatchRunner returns serialized MCP envelopes. Treating that JSON as
    page text makes the provider parser miss the selected-tab marker even
    though the envelope contains a valid content item with the page listing.
    Unwrap only known MCP result fields; never infer a page from arbitrary JSON.
    """
    if _depth > 4:
        raise ProviderWebError("browser_tool_result_invalid", "Browser tool result nesting was too deep.")

    if isinstance(result, str):
        try:
            payload = json.loads(result)
        except (TypeError, json.JSONDecodeError):
            return result
        if isinstance(payload, (dict, list)):
            return _tool_text(payload, _depth=_depth + 1)
        return result

    lines = getattr(result, "lines", None)
    if isinstance(lines, list):
        return _tool_text("\n".join(str(line) for line in lines), _depth=_depth + 1)

    if isinstance(result, list):
        parts = [
            str(item.get("text") or "")
            for item in result
            if isinstance(item, dict) and item.get("type") == "text"
        ]
        return _tool_text("\n".join(part for part in parts if part), _depth=_depth + 1)

    if isinstance(result, dict):
        _raise_for_tool_failure(result)
        if result.get("isError") or result.get("is_error"):
            raise ProviderWebError(
                str(result.get("code") or result.get("error_code") or "browser_tool_error"),
                str(result.get("message") or result.get("error") or "Browser tool reported an error."),
            )

        content = result.get("content")
        if isinstance(content, list):
            parts = [
                str(item.get("text") or "")
                for item in content
                if isinstance(item, dict) and item.get("type", "text") == "text" and item.get("text") is not None
            ]
            if parts:
                return _tool_text("\n".join(parts), _depth=_depth + 1)

        structured = result.get("structured_content") or result.get("structuredContent")
        if structured is not None:
            extracted = _tool_text(structured, _depth=_depth + 1)
            if extracted:
                return extracted

        for key in ("text", "output", "snapshot"):
            value = result.get(key)
            if isinstance(value, str) and value:
                return _tool_text(value, _depth=_depth + 1)
        return ""

    return str(result or "")


def _selected_page_id(text: str) -> int:
    for line in text.splitlines():
        match = _PAGE_LINE.match(line)
        if match and "[selected]" in line:
            return int(match.group(1))
    matches = [_PAGE_LINE.match(line) for line in text.splitlines()]
    ids = [int(match.group(1)) for match in matches if match]
    if len(ids) == 1:
        return ids[0]
    raise ProviderWebError("page_selection_required", "Select exactly one provider tab before sending a message.")


def _page_url(text: str, page_id: int) -> str:
    for line in text.splitlines():
        match = _PAGE_LINE.match(line)
        if not match or int(match.group(1)) != page_id:
            continue
        value = match.group(2)
        parenthesized = re.search(r"\((https?://[^)]+)\)", value)
        bare = re.search(r"(https?://\S+)", value)
        return parenthesized.group(1) if parenthesized else bare.group(1) if bare else ""
    return ""


def _composer_uid(snapshot: str) -> str:
    candidates: list[tuple[str, str]] = []
    for line in snapshot.splitlines():
        match = _NODE_LINE.match(line)
        if not match:
            continue
        uid, role, name, tail = match.groups()
        searchable = " ".join(part for part in (name or "", tail or "") if part).casefold()
        if role and not re.search(r"password|search|filter|find", searchable):
            candidates.append((uid, searchable))
    if len(candidates) != 1:
        raise ProviderWebError(
            "composer_ambiguous",
            "Could not identify one unambiguous message composer. Inspect the page and choose the composer manually.",
        )
    return candidates[0][0]


_BUTTON_LINE = re.compile(r'^\s*uid=(\S+)\s+button\b\s*(?:"([^"]*)")?(.*)$', re.IGNORECASE)


def _new_chat_uid(snapshot: str) -> str:
    """Find one explicitly labelled ChatGPT new-conversation control."""
    matches = []
    for line in str(snapshot or "").splitlines():
        match = _BUTTON_LINE.match(line)
        if not match:
            continue
        uid, name, tail = match.groups()
        label = " ".join(part for part in (name or "", tail or "") if part).strip()
        if re.fullmatch(r"new\s+(?:chat|conversation)", label, re.IGNORECASE):
            matches.append(uid)
    if len(matches) != 1:
        raise ProviderWebError(
            "new_conversation_unavailable",
            "Could not identify exactly one visible New chat control. Start a new ChatGPT conversation manually.",
        )
    return matches[0]


_GENERATING_LINE = re.compile(
    r'^\s*uid=.*?\s+(?:button|status|progressbar|alert)\b.*'
    r'(?:stop\s+generating|stop\s+response|generating|working|thinking|searching\s+the\s+web|running\s+code)',
    re.IGNORECASE,
)
_INTERACTIVE_LINE = re.compile(r"^\s*uid=.*?\s+(?:textbox|searchbox|combobox|button|toolbar|menu|menuitem)\b", re.IGNORECASE)
_BUSY_LINE = re.compile(r'\bbusy(?:="true")?\b', re.IGNORECASE)


def _new_snapshot_text(previous: str, current: str) -> str:
    """Return only accessibility snapshot lines newly visible since the prior read.

    Provider conversations retain old errors in their transcript. Classifying the
    entire page can mistake a historical rate-limit/context message for a failure
    of the request just submitted. A line-level diff keeps failure detection tied
    to newly rendered UI while still recognizing changed/replaced lines.
    """
    before = str(previous or "").splitlines()
    after = str(current or "").splitlines()
    return "\n".join(
        line[2:] for line in difflib.ndiff(before, after) if line.startswith("+ ")
    )


def _response_fingerprint(snapshot: str) -> str:
    """Ignore composer and button churn; retain visible non-interactive page content."""
    lines = []
    for line in str(snapshot or "").splitlines():
        if _INTERACTIVE_LINE.search(line) or line.strip().startswith("## Latest page snapshot"):
            continue
        lines.append(line.strip())
    return "\n".join(lines).strip()


def _response_is_generating(snapshot: str) -> bool:
    return bool(_GENERATING_LINE.search(snapshot or "") or _BUSY_LINE.search(snapshot or ""))


class ProviderWebSession:
    """Minimal UI-only session; every mutating call is delegated to the approved tool invoker."""

    def __init__(self, invoke: BrowserToolInvoker) -> None:
        self._invoke = invoke

    async def inspect(self) -> tuple[ProviderPage, str]:
        pages_text = _tool_text(await self._invoke("list_pages", {}))
        page_id = _selected_page_id(pages_text)
        snapshot = _tool_text(await self._invoke("take_snapshot", {"pageId": page_id}))
        url = _page_url(pages_text, page_id)
        site = identify_provider(url)
        if site is None:
            raise ProviderWebError("unsupported_provider", "The selected tab is not on a supported AI provider website.")
        return ProviderPage(page_id, url, site), snapshot

    async def start_new_conversation(self, *, expected_provider: str = "chatgpt") -> ProviderPage:
        """Start a fresh conversation only through an unambiguous visible provider control."""
        page, snapshot = await self.inspect()
        if page.site.provider.value != expected_provider or expected_provider != "chatgpt":
            raise ProviderWebError(
                "conversation_rollover_unsupported",
                f"Automatic conversation rollover is not enabled for {page.site.provider.value}.",
            )
        button_uid = _new_chat_uid(snapshot)
        _tool_text(await self._invoke("click", {"pageId": page.page_id, "uid": button_uid}))

        # Electron/Chromium navigation is asynchronous. Do not treat the
        # first post-click page listing as final: wait briefly for ChatGPT to
        # reach its verified fresh-chat route and expose a usable composer.
        from urllib.parse import urlsplit
        deadline = time.monotonic() + 8.0
        last_url = page.url
        while time.monotonic() < deadline:
            pages_text = _tool_text(await self._invoke("list_pages", {}))
            selected_id = _selected_page_id(pages_text)
            if selected_id != page.page_id:
                raise ProviderWebError(
                    "conversation_rollover_unverified",
                    "The selected provider tab changed while starting a new conversation.",
                )
            url = _page_url(pages_text, page.page_id)
            last_url = url or last_url
            site = identify_provider(url)
            if site is None or site.provider.value != "chatgpt":
                raise ProviderWebError(
                    "conversation_rollover_unverified",
                    "The ChatGPT tab changed provider while starting a new conversation.",
                )
            # A /c/<id> route is still the old conversation. Never send a
            # handoff until the root route and its composer are both visible.
            if urlsplit(url).path.rstrip("/") == "":
                fresh_snapshot = _tool_text(
                    await self._invoke("take_snapshot", {"pageId": page.page_id})
                )
                try:
                    _composer_uid(fresh_snapshot)
                except ProviderWebError as exc:
                    if exc.code != "composer_ambiguous":
                        raise
                else:
                    return ProviderPage(page.page_id, url, site)
            await asyncio.sleep(0.2)

        raise ProviderWebError(
            "conversation_rollover_unverified",
            f"ChatGPT did not expose a verified fresh conversation within 8 seconds (last URL: {last_url}). No handoff was sent.",
        )

    async def submit_message(self, message: str, *, expected_provider: str | None = None) -> ProviderSubmission:
        if not isinstance(message, str) or not message.strip():
            raise ProviderWebError("empty_message", "A non-empty message is required.")
        page, snapshot = await self.inspect()
        if expected_provider and page.site.provider.value != expected_provider:
            raise ProviderWebError(
                "unsupported_provider_protocol",
                f"The structured AgentOS response protocol is not enabled for {page.site.provider.value}.",
            )
        composer_uid = _composer_uid(snapshot)
        # These calls must pass through the normal tool policy/approval pipeline.
        _tool_text(await self._invoke("fill", {"pageId": page.page_id, "uid": composer_uid, "value": message}))
        _tool_text(await self._invoke("press_key", {"pageId": page.page_id, "key": "Enter"}))
        updated = _tool_text(await self._invoke("take_snapshot", {"pageId": page.page_id}))
        failure = classify_provider_failure(_new_snapshot_text(snapshot, updated))
        if failure is not ProviderFailure.UNKNOWN:
            raise ProviderWebError(failure.value, f"Provider page reported {failure.value}; no automatic retry was attempted.")
        return ProviderSubmission(
            provider=page.site.provider.value,
            page_id=page.page_id,
            composer_uid=composer_uid,
            status="submitted_awaiting_response",
            snapshot=updated,
            before_snapshot=snapshot,
        )

    async def wait_for_response(
        self,
        submission: ProviderSubmission,
        *,
        timeout_seconds: float = 120.0,
        poll_interval: float = 1.0,
        stable_polls: int = 2,
    ) -> ProviderResponseObservation:
        """Observe a visible response without replaying the submitted prompt.

        Completion requires content beyond the immediate post-submit snapshot,
        no visible generation/busy indicator, and consecutive stable polls.
        This is a conservative UI heuristic, not a provider completion API.
        """
        if submission.status != "submitted_awaiting_response":
            raise ProviderWebError("invalid_submission", "Only a submitted provider request can be observed.")
        timeout = max(0.0, min(float(timeout_seconds), 900.0))
        interval = max(0.01, min(float(poll_interval), 10.0))
        required_stable = max(2, min(int(stable_polls), 10))
        started = time.monotonic()
        # The immediate post-submit snapshot already contains the user's newly
        # posted message. Comparing against the pre-submit snapshot would let
        # that message alone satisfy the content-change condition.
        baseline = _response_fingerprint(submission.snapshot)
        previous = ""
        stable = 0
        latest = submission.snapshot
        previous_snapshot = submission.snapshot

        while True:
            pages_text = _tool_text(await self._invoke("list_pages", {}))
            url = _page_url(pages_text, submission.page_id)
            site = identify_provider(url)
            if site is None or site.provider.value != submission.provider:
                raise ProviderWebError("provider_tab_changed", "The submitted provider tab changed or is no longer available.")
            latest = _tool_text(await self._invoke("take_snapshot", {"pageId": submission.page_id}))
            failure = classify_provider_failure(_new_snapshot_text(previous_snapshot, latest))
            elapsed = time.monotonic() - started
            if failure is not ProviderFailure.UNKNOWN:
                return ProviderResponseObservation(failure.value, submission.provider, submission.page_id, latest, elapsed, failure.value)

            fingerprint = _response_fingerprint(latest)
            changed = bool(fingerprint and fingerprint != baseline)
            generating = _response_is_generating(latest)
            if changed and not generating and fingerprint == previous:
                stable += 1
            elif changed and not generating:
                stable = 1
            else:
                stable = 0
            if stable >= required_stable:
                return ProviderResponseObservation(
                    "response_complete", submission.provider, submission.page_id, latest, elapsed,
                )
            if elapsed >= timeout:
                return ProviderResponseObservation(
                    "response_pending", submission.provider, submission.page_id, latest, elapsed,
                )
            previous = fingerprint
            previous_snapshot = latest
            await asyncio.sleep(interval)


    async def request_envelope(
        self,
        task_text: str,
        available_tools: list[dict[str, Any]],
        *,
        timeout_seconds: float = 120.0,
        poll_interval: float = 1.0,
        stable_polls: int = 2,
        rollover_task_text: str | None = None,
    ) -> ProviderEnvelopeTurn:
        """Run one structured agent turn through a recognized provider's visible UI.

        The marked response contract is provider-neutral. Each provider gets one
        submission/observation attempt. Only ChatGPT has a verified visible
        fresh-chat flow, so only ChatGPT may roll over once after an explicit
        context-exhaustion rejection. Pending or ambiguous responses are never
        replayed. Tool execution remains the caller's job and must use the
        normal ToolBatchRunner policy/approval path.
        """
        pages_text = _tool_text(await self._invoke("list_pages", {}))
        page_id = _selected_page_id(pages_text)
        site = identify_provider(_page_url(pages_text, page_id))
        if site is None:
            raise ProviderWebError("unsupported_provider", "The selected tab is not on a supported AI provider website.")
        provider = site.provider.value
        if not supports_structured_protocol(site):
            raise ProviderWebError(
                "unsupported_provider_protocol",
                f"{provider} is recognized, but its structured AgentOS browser protocol is not verified yet. "
                "No prompt was sent; keep the selected tab on ChatGPT for AgentOS tool execution.",
            )
        rollover_supported = can_create_conversation(site)
        max_attempts = 2 if rollover_supported else 1

        for attempt in range(max_attempts):
            markers = ProviderResponseMarkers.create()
            request_text = (
                rollover_task_text
                if attempt == 1 and isinstance(rollover_task_text, str) and rollover_task_text.strip()
                else task_text
            )
            prompt = build_provider_envelope_prompt(request_text, available_tools, markers)
            try:
                submission = await self.submit_message(prompt, expected_provider=provider)
            except ProviderWebError as exc:
                if (
                    exc.code == ProviderFailure.CONTEXT_EXHAUSTED.value
                    and attempt == 0
                    and rollover_supported
                ):
                    await self.start_new_conversation(expected_provider=provider)
                    continue
                raise

            observation = await self.wait_for_response(
                submission,
                timeout_seconds=timeout_seconds,
                poll_interval=poll_interval,
                stable_polls=stable_polls,
            )
            if (
                observation.status == ProviderFailure.CONTEXT_EXHAUSTED.value
                and attempt == 0
                and rollover_supported
            ):
                await self.start_new_conversation(expected_provider=provider)
                continue
            if observation.status != "response_complete":
                return ProviderEnvelopeTurn(markers, submission, observation, None)
            try:
                envelope = extract_provider_envelope(observation.snapshot, markers, available_tools)
            except ProviderSnapshotError as exc:
                raise ProviderWebError("invalid_provider_response", str(exc)) from exc
            return ProviderEnvelopeTurn(markers, submission, observation, envelope)

        raise ProviderWebError(
            "context_exhausted",
            "ChatGPT rejected the handoff after one fresh-chat rollover. No further retry was attempted.",
        )
