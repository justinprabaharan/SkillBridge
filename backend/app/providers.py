from dataclasses import dataclass
import logging
from time import perf_counter_ns
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    ConnectionClosedError,
    CredentialRetrievalError,
    EndpointConnectionError,
    NoCredentialsError,
    PartialCredentialsError,
    ReadTimeoutError,
    SSOTokenLoadError,
    TokenRetrievalError,
    UnauthorizedSSOTokenError,
)

from .config import Settings


logger = logging.getLogger(__name__)
SUCCESSFUL_STOP_REASONS = frozenset({"end_turn", "stop_sequence"})
NOVA_LITE_MODEL_ID = "amazon.nova-lite-v1:0"
NOVA_LITE_MAX_OUTPUT_TOKENS = 10_000


@dataclass(frozen=True)
class GenerationResult:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    stop_reason: str | None = None
    content_block_types: tuple[tuple[str, ...], ...] = ()
    latency_ms: int | None = None
    http_status_code: int | None = None
    request_id: str | None = None
    model_id: str | None = None


class LLMProvider:
    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
        raise NotImplementedError


class MockProvider(LLMProvider):
    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
        return GenerationResult(
            "This is a local development response. Configure Bedrock "
            "for evidence-grounded generation."
        )


class ProviderError(RuntimeError):
    """A safe, actionable provider failure without prompt or credential data."""


class BedrockProvider(LLMProvider):
    def __init__(
        self,
        settings: Settings,
        *,
        max_attempts: int | None = None,
        timeout_seconds: float | None = None,
        max_output_tokens: int | None = None,
    ) -> None:
        region = (settings.aws_region or "").strip()
        model_id = (settings.bedrock_model_id or "").strip()
        if not region or not model_id:
            raise RuntimeError(
                "Bedrock requires non-empty AWS_REGION and BEDROCK_MODEL_ID."
            )
        if max_attempts is None:
            max_attempts = settings.bedrock_max_attempts
        if type(max_attempts) is not int or max_attempts != 1:
            raise ValueError("Bedrock inference must use exactly one attempt.")
        if timeout_seconds is not None and timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive.")
        if max_output_tokens is not None and max_output_tokens < 1:
            raise ValueError("max_output_tokens must be positive.")
        self.region = region
        self.model_id = model_id
        self.timeout = timeout_seconds or settings.bedrock_timeout_seconds
        self.max_output_tokens = max_output_tokens or settings.bedrock_max_output_tokens
        if (
            self.model_id.endswith(NOVA_LITE_MODEL_ID)
            and self.max_output_tokens > NOVA_LITE_MAX_OUTPUT_TOKENS
        ):
            raise ValueError("Nova Lite max_output_tokens cannot exceed 10000.")
        self.max_attempts = max_attempts
        self.temperature = settings.bedrock_temperature

    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
        request_id = str(uuid4())
        started_ns = perf_counter_ns()
        try:
            return self._generate(system_prompt, user_prompt, request_id)
        except ProviderError as exc:
            logger.warning(
                "Bedrock inference completed: request_id=%s model_id=%s "
                "outcome=failed failure_type=%s latency_ms=%s",
                request_id,
                self.model_id,
                type(exc).__name__,
                max(0, (perf_counter_ns() - started_ns) // 1_000_000),
            )
            raise

    def _generate(
        self, system_prompt: str, user_prompt: str, request_id: str
    ) -> GenerationResult:
        inference_config: dict[str, int | float] = {"maxTokens": self.max_output_tokens}
        if self.temperature is not None:
            inference_config["temperature"] = self.temperature
        try:
            client = boto3.client(
                "bedrock-runtime",
                region_name=self.region,
                config=Config(
                    connect_timeout=self.timeout,
                    read_timeout=self.timeout,
                    retries={"mode": "standard", "total_max_attempts": 1},
                ),
            )
            request_started_ns = perf_counter_ns()
            response = client.converse(
                modelId=self.model_id,
                system=[{"text": system_prompt}],
                messages=[{"role": "user", "content": [{"text": user_prompt}]}],
                inferenceConfig=inference_config,
            )
            latency_ms = max(0, (perf_counter_ns() - request_started_ns) // 1_000_000)
        except (
            NoCredentialsError, PartialCredentialsError, CredentialRetrievalError,
            SSOTokenLoadError, TokenRetrievalError, UnauthorizedSSOTokenError,
        ):
            raise ProviderError("AWS credentials are missing, incomplete, or unavailable.") from None
        except (ConnectTimeoutError, ReadTimeoutError):
            raise ProviderError("Bedrock request timed out.") from None
        except (EndpointConnectionError, ConnectionClosedError):
            raise ProviderError("Could not connect to the Bedrock Runtime endpoint.") from None
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in {
                "UnrecognizedClientException", "InvalidSignatureException",
                "InvalidClientTokenId", "SignatureDoesNotMatch",
                "ExpiredTokenException", "ExpiredToken", "IncompleteSignature",
            }:
                message = "AWS authentication failed; check the configured credentials."
            elif code in {"AccessDeniedException", "AccessDenied"}:
                message = "Bedrock access denied; check IAM permissions and model access."
            elif code in {"ThrottlingException", "TooManyRequestsException"}:
                message = "Bedrock request was throttled; try again later."
            elif code in {"ModelTimeoutException", "RequestTimeout", "RequestTimeoutException"}:
                message = "Bedrock request timed out."
            elif code in {"ValidationException", "ResourceNotFoundException"}:
                message = "Bedrock rejected the request; check the model, region, and inference settings."
            else:
                message = "Bedrock service request failed."
            raise ProviderError(message) from None
        except BotoCoreError:
            raise ProviderError("AWS client configuration or request failed.") from None

        if not isinstance(response, dict):
            raise ProviderError("Bedrock returned an unexpected response.")
        output = response.get("output")
        response_message = output.get("message") if isinstance(output, dict) else None
        content = (
            response_message.get("content")
            if isinstance(response_message, dict)
            else None
        )
        if not isinstance(content, list) or not all(isinstance(block, dict) for block in content):
            raise ProviderError("Bedrock returned an unexpected response.")
        if any("text" in block and not isinstance(block["text"], str) for block in content):
            raise ProviderError("Bedrock returned an unexpected response.")
        text_blocks = [block["text"] for block in content if isinstance(block.get("text"), str)]
        text = "".join(text_blocks)
        if not text.strip() and response.get("stopReason") != "max_tokens":
            raise ProviderError("Bedrock returned an empty text response.")
        known_block_types = {
            "text", "image", "document", "video", "toolUse", "toolResult",
            "guardContent", "reasoningContent", "citationsContent", "searchResult",
            "cachePoint",
        }
        content_block_types = tuple(
            tuple(sorted(
                key if key in known_block_types else "other"
                for key in block
            ))
            for block in content
        )
        usage = response.get("usage")
        if not isinstance(usage, dict):
            usage = {}
        response_metadata = response.get("ResponseMetadata")
        http_status_code = (
            response_metadata.get("HTTPStatusCode")
            if isinstance(response_metadata, dict)
            and type(response_metadata.get("HTTPStatusCode")) is int
            else None
        )
        input_tokens = usage.get("inputTokens")
        output_tokens = usage.get("outputTokens")
        stop_reason = response.get("stopReason")
        result = GenerationResult(
            text=text,
            input_tokens=input_tokens if type(input_tokens) is int and input_tokens >= 0 else None,
            output_tokens=output_tokens if type(output_tokens) is int and output_tokens >= 0 else None,
            stop_reason=(
                stop_reason
                if isinstance(stop_reason, str)
                and stop_reason in {
                    "end_turn", "max_tokens", "stop_sequence", "guardrail_intervened",
                    "content_filtered", "tool_use", "model_context_window_exceeded",
                    "malformed_model_output",
                }
                else "other" if stop_reason is not None else None
            ),
            content_block_types=content_block_types,
            latency_ms=latency_ms,
            http_status_code=http_status_code,
            request_id=request_id,
            model_id=self.model_id,
        )
        logger.info(
            "Bedrock inference completed: request_id=%s model_id=%s outcome=%s "
            "input_tokens=%s output_tokens=%s stop_reason=%s latency_ms=%s",
            result.request_id,
            result.model_id,
            "success" if result.stop_reason in SUCCESSFUL_STOP_REASONS else "incomplete",
            result.input_tokens,
            result.output_tokens,
            result.stop_reason,
            result.latency_ms,
        )
        return result


def build_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "mock":
        return MockProvider()
    if settings.llm_provider == "bedrock":
        return BedrockProvider(settings)
    raise RuntimeError(
        "Unknown LLM_PROVIDER. Use 'mock' or 'bedrock'."
    )
