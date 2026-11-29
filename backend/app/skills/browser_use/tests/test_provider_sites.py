from app.skills.browser_use.provider_sites import (
    ProviderFailure,
    can_create_conversation,
    classify_provider_failure,
    identify_provider,
    supports_structured_protocol,
)


def test_identifies_supported_provider_hosts_and_rejects_lookalikes():
    assert identify_provider("https://chatgpt.com/c/abc").provider.value == "chatgpt"
    assert identify_provider("https://gemini.google.com/app").provider.value == "gemini"
    assert identify_provider("https://chat.deepseek.com/").provider.value == "deepseek"
    assert identify_provider("https://chat.z.ai/").provider.value == "zai"
    assert identify_provider("https://chatgpt.com.attacker.invalid/") is None
    assert identify_provider("file:///tmp/page.html") is None


def test_context_exhaustion_requires_explicit_context_signal():
    assert classify_provider_failure("Maximum context length exceeded") == ProviderFailure.CONTEXT_EXHAUSTED
    assert classify_provider_failure("Please reduce the length of messages") == ProviderFailure.CONTEXT_EXHAUSTED
    assert classify_provider_failure("Too many requests; try again later") == ProviderFailure.RATE_LIMITED
    assert classify_provider_failure("Something went wrong") == ProviderFailure.UNKNOWN


def test_chatgpt_maximum_conversation_length_variants_trigger_safe_handoff():
    messages = (
        "You've reached the maximum length for this conversation, but you can keep talking by starting a new chat.",
        "You’ve reached the maximum length for this conversation.",
        "Maximum length for this conversation has been reached.",
        "This conversation has reached its maximum length.",
        "Conversation is at its maximum length.",
    )
    for message in messages:
        assert classify_provider_failure(message) == ProviderFailure.CONTEXT_EXHAUSTED


def test_generic_message_limits_do_not_trigger_context_handoff():
    assert classify_provider_failure("You have reached your daily message limit.") == ProviderFailure.UNKNOWN
    assert classify_provider_failure("Too many requests; try again later") == ProviderFailure.RATE_LIMITED


def test_failure_categories_do_not_trigger_context_handoff():
    assert classify_provider_failure("Sign in to continue") == ProviderFailure.AUTH_REQUIRED
    assert classify_provider_failure("Verify you are human") == ProviderFailure.CHALLENGE_REQUIRED
    assert classify_provider_failure("", network_error=True) == ProviderFailure.NETWORK_ERROR
    assert classify_provider_failure("", http_status=503) == ProviderFailure.PROVIDER_ERROR
    assert classify_provider_failure("", http_status=429) == ProviderFailure.RATE_LIMITED


def test_conversation_creation_is_advertised_only_for_verified_chatgpt_ui_flow():
    assert can_create_conversation(identify_provider("https://chatgpt.com/")) is True
    assert can_create_conversation(identify_provider("https://gemini.google.com/app")) is False
    assert can_create_conversation(None) is False

def test_provider_recognition_is_not_mistaken_for_structured_protocol_support():
    assert supports_structured_protocol(identify_provider("https://chatgpt.com/")) is True
    assert supports_structured_protocol(identify_provider("https://gemini.google.com/app")) is False
    assert supports_structured_protocol(identify_provider("https://chat.deepseek.com/")) is False
    assert supports_structured_protocol(identify_provider("https://chat.z.ai/")) is False
    assert supports_structured_protocol(None) is False

