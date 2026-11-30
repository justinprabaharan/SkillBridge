from dataclasses import dataclass


@dataclass(frozen=True)
class GenerationResult:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLMProvider:
    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
        raise NotImplementedError


class MockProvider(LLMProvider):
    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
        return GenerationResult(
            "This is a local development response. Configure Bedrock or Anthropic "
            "for evidence-grounded generation."
        )


def build_provider(provider_name: str) -> LLMProvider:
    if provider_name == "mock":
        return MockProvider()
    raise RuntimeError(
        f"LLM provider '{provider_name}' is not implemented or configured. "
        "Use LLM_PROVIDER=mock for local development."
    )
