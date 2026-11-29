import pytest
from pydantic import ValidationError
from types import SimpleNamespace

from app.schemas import ChatRequest
from app.api.routes.chat import _apply_provider_route


def test_chat_request_defaults_to_configured_provider_route():
    request = ChatRequest(message="hello")
    assert request.provider_route == "configured"


def test_chat_request_accepts_verified_chatgpt_website_route():
    request = ChatRequest(message="hello", provider_route="chatgpt")
    assert request.provider_route == "chatgpt"


@pytest.mark.parametrize("route", ["deepseek", "gemini", "zai", "unknown", ""])
def test_chat_request_rejects_unverified_website_routes(route):
    with pytest.raises(ValidationError):
        ChatRequest(message="hello", provider_route=route)



def test_chatgpt_route_enables_browser_transport_on_request_runtime_only():
    runtime_settings = SimpleNamespace(llm=SimpleNamespace(browser_provider_enabled=False))
    saved_settings = SimpleNamespace(llm=SimpleNamespace(browser_provider_enabled=False))

    result = _apply_provider_route(runtime_settings, "chatgpt")

    assert result.llm.browser_provider_enabled is True
    assert saved_settings.llm.browser_provider_enabled is False


def test_configured_route_preserves_existing_runtime_choice():
    runtime_settings = SimpleNamespace(llm=SimpleNamespace(browser_provider_enabled=True))

    result = _apply_provider_route(runtime_settings, "configured")

    assert result.llm.browser_provider_enabled is True
