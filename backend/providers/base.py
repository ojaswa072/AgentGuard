from abc import ABC, abstractmethod


class ProviderError(RuntimeError):
    """Raised when an LLM provider cannot complete a request."""


class LLMProvider(ABC):
    @abstractmethod
    def complete(self, messages: list[dict[str, str]]) -> str:
        """Return a completion for a chat-formatted message sequence."""
        raise NotImplementedError
