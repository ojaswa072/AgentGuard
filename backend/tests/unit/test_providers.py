import json

import httpx
import pytest

from db.config import Settings
from providers import GeminiProvider, OllamaProvider, ProviderError


@pytest.fixture
def settings() -> Settings:
    return Settings(
        database_url="postgresql+asyncpg://user:pass@localhost:5432/agentguard",
        ollama_base_url="http://ollama.test/",
        ollama_model="test-model",
        ollama_timeout_seconds=7.5,
    )


def test_ollama_provider_posts_chat_request_and_returns_content(
    settings: Settings,
) -> None:
    messages = [{"role": "user", "content": "hello"}]

    def handle_request(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://ollama.test/api/chat"
        assert json.loads(request.content) == {
            "model": "test-model",
            "messages": messages,
            "stream": False,
        }
        assert request.extensions["timeout"]["read"] == 7.5
        return httpx.Response(200, json={"message": {"content": "hi"}})

    provider = OllamaProvider(settings, transport=httpx.MockTransport(handle_request))
    try:
        assert provider.complete(messages) == "hi"
    finally:
        provider.close()


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, text="server error"),
        httpx.ReadTimeout("request timed out"),
    ],
)
def test_ollama_provider_wraps_http_errors(
    settings: Settings,
    response: httpx.Response | httpx.ReadTimeout,
) -> None:
    def handle_request(_: httpx.Request) -> httpx.Response:
        if isinstance(response, httpx.ReadTimeout):
            raise response
        return response

    provider = OllamaProvider(settings, transport=httpx.MockTransport(handle_request))
    try:
        with pytest.raises(ProviderError):
            provider.complete([{"role": "user", "content": "hello"}])
    finally:
        provider.close()


def test_ollama_provider_rejects_malformed_response(settings: Settings) -> None:
    provider = OllamaProvider(
        settings,
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"message": {}})
        ),
    )
    try:
        with pytest.raises(ProviderError, match="invalid chat response"):
            provider.complete([{"role": "user", "content": "hello"}])
    finally:
        provider.close()


def test_ollama_provider_sends_format_json_when_json_mode_enabled(
    settings: Settings,
) -> None:
    messages = [{"role": "user", "content": "return json"}]

    def handle_request(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == {
            "model": "test-model",
            "messages": messages,
            "stream": False,
            "format": "json",
        }
        return httpx.Response(200, json={"message": {"content": '{"ok": true}'}})

    provider = OllamaProvider(
        settings,
        transport=httpx.MockTransport(handle_request),
        json_mode=True,
    )
    try:
        assert provider.complete(messages) == '{"ok": true}'
    finally:
        provider.close()


def test_gemini_provider_is_a_p1_stub() -> None:
    with pytest.raises(
        NotImplementedError, match="GeminiProvider is a P1 feature"
    ):
        GeminiProvider().complete([{"role": "user", "content": "hello"}])
