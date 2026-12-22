from .base import LLMProvider


class GeminiProvider(LLMProvider):
    def complete(self, messages: list[dict[str, str]]) -> str:
        raise NotImplementedError("GeminiProvider is a P1 feature")
