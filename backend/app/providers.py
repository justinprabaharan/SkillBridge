from dataclasses import dataclass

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
            "This is a local development response. Configure Bedrock "
            "for evidence-grounded generation."
        )


class ProviderError(RuntimeError):
    """A safe, actionable provider failure without prompt or credential data."""


class BedrockProvider(LLMProvider):
    def __init__(self, settings: Settings) -> None:
        region = (settings.aws_region or "").strip()
        model_id = (settings.bedrock_model_id or "").strip()
        if not region or not model_id:
            raise RuntimeError(
                "Bedrock requires non-empty AWS_REGION and BEDROCK_MODEL_ID."
            )
        self.region = region
        self.model_id = model_id
        self.timeout = settings.bedrock_timeout_seconds
        self.max_output_tokens = settings.bedrock_max_output_tokens
        self.temperature = settings.bedrock_temperature

    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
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
                    retries={"mode": "standard", "total_max_attempts": 3},
                ),
            )
            response = client.converse(
                modelId=self.model_id,
                system=[{"text": system_prompt}],
                messages=[{"role": "user", "content": [{"text": user_prompt}]}],
                inferenceConfig=inference_config,
            )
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
        message = output.get("message") if isinstance(output, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list) or not all(isinstance(block, dict) for block in content):
            raise ProviderError("Bedrock returned an unexpected response.")
        if any("text" in block and not isinstance(block["text"], str) for block in content):
            raise ProviderError("Bedrock returned an unexpected response.")
        text_blocks = [block["text"] for block in content if isinstance(block.get("text"), str)]
        text = "".join(text_blocks)
        if not text.strip():
            raise ProviderError("Bedrock returned an empty text response.")
        usage = response.get("usage")
        if not isinstance(usage, dict):
            usage = {}
        input_tokens = usage.get("inputTokens")
        output_tokens = usage.get("outputTokens")
        return GenerationResult(
            text=text,
            input_tokens=input_tokens if type(input_tokens) is int and input_tokens >= 0 else None,
            output_tokens=output_tokens if type(output_tokens) is int and output_tokens >= 0 else None,
        )


def build_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "mock":
        return MockProvider()
    if settings.llm_provider == "bedrock":
        return BedrockProvider(settings)
    raise RuntimeError(
        "Unknown LLM_PROVIDER. Use 'mock' or 'bedrock'."
    )
