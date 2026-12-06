import logging
from dataclasses import dataclass

from pydantic import ValidationError

from .models import ChatGenerationResponse, ChatRequest, Document, Evidence
from .prompts import CHAT_SYSTEM_PROMPT, build_chat_prompt
from .providers import GenerationResult, LLMProvider, SUCCESSFUL_STOP_REASONS

logger = logging.getLogger(__name__)


class ChatOutputError(ValueError):
    """The provider returned malformed or unsupported chat output."""


@dataclass(frozen=True)
class ChatAnswer:
    text: str
    cited_chunk_ids: tuple[str, ...]


class ChatService:
    def __init__(self, provider: LLMProvider) -> None:
        self.provider = provider

    def answer(
        self,
        request: ChatRequest,
        resume: Document,
        job: Document,
        evidence: list[Evidence],
    ) -> ChatAnswer:
        result = self.provider.generate(
            CHAT_SYSTEM_PROMPT,
            build_chat_prompt(request, resume, job, evidence),
        )
        if result.content_block_types and any(
            block_types != ("text",) for block_types in result.content_block_types
        ):
            self._log_rejection(result, "unsupported_content")
            raise ChatOutputError("Chat output contained unsupported content blocks.")
        if (
            not result.text.strip()
            or result.stop_reason not in SUCCESSFUL_STOP_REASONS
        ):
            self._log_rejection(result, "incomplete")
            raise ChatOutputError("Chat output was incomplete or empty.")
        try:
            response = ChatGenerationResponse.model_validate_json(result.text)
        except ValidationError:
            self._log_rejection(result, "invalid_schema")
            raise ChatOutputError("Chat output did not match the response schema.") from None

        available_ids = {item.chunk_id for item in evidence}
        cited_ids = tuple(
            dict.fromkeys(
                chunk_id
                for claim in response.claims
                for chunk_id in claim.source_chunk_ids
            )
        )
        if any(chunk_id not in available_ids for chunk_id in cited_ids):
            self._log_rejection(result, "invalid_citations")
            raise ChatOutputError("Chat output referenced unavailable evidence.")
        if response.insufficient_evidence:
            return ChatAnswer(
                "The retrieved evidence does not support a reliable answer.",
                (),
            )
        return ChatAnswer(
            "\n".join(claim.text for claim in response.claims),
            cited_ids,
        )

    @staticmethod
    def _log_rejection(result: GenerationResult, outcome: str) -> None:
        logger.warning(
            "Chat generation rejected: request_id=%s model_id=%s outcome=%s "
            "input_tokens=%s output_tokens=%s latency_ms=%s",
            result.request_id,
            result.model_id,
            outcome,
            result.input_tokens,
            result.output_tokens,
            result.latency_ms,
        )
