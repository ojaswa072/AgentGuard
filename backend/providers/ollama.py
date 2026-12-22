import httpx

from db.config import Settings, get_settings

from .base import LLMProvider, ProviderError


class OllamaProvider(LLMProvider):
    def __init__(
        self,
        settings: Settings | None = None,
        transport: httpx.BaseTransport | None = None,
        *,
        json_mode: bool = False,
    ) -> None:
        settings = settings or get_settings()
        self._base_url = settings.ollama_base_url.rstrip("/")
        self._model = settings.ollama_model
        self._json_mode = json_mode
        self._client = httpx.Client(
            timeout=settings.ollama_timeout_seconds,
            transport=transport,
        )

    def complete(self, messages: list[dict[str, str]]) -> str:
        payload: dict[str, object] = {
            "model": self._model,
            "messages": messages,
            "stream": False,
        }
        if self._json_mode:
            payload["format"] = "json"
        try:
            response = self._client.post(
                f"{self._base_url}/api/chat",
                json=payload,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError(f"Ollama request failed: {exc}") from exc

        try:
            content = response.json()["message"]["content"]
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError("Ollama returned an invalid chat response") from exc

        if not isinstance(content, str):
            raise ProviderError("Ollama returned a non-text chat response")
        return content

    def close(self) -> None:
        self._client.close()
