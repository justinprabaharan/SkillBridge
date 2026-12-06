import json
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import boto3
from botocore.exceptions import ClientError, NoCredentialsError, ReadTimeoutError
import pytest

from app.config import Settings
from app.embeddings import (
    EmbeddingProviderError,
    TitanTextEmbeddingsV2Provider,
)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        aws_region="ap-southeast-2",
        embedding_model_id="amazon.titan-embed-text-v2:0",
        embedding_dimensions=256,
        embedding_timeout_seconds=17,
        embedding_live_execution_enabled=True,
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Mock:
    client = Mock()
    monkeypatch.setattr("app.embeddings.boto3.client", Mock(return_value=client))
    return client


def response(*, dimensions: int = 256, tokens: int = 9) -> dict[str, object]:
    return {
        "body": BytesIO(
            json.dumps({
                "embedding": [0.125] * dimensions,
                "inputTextTokenCount": tokens,
            }).encode("utf-8")
        ),
        "ResponseMetadata": {"HTTPStatusCode": 200},
    }


def test_embed_uses_titan_v2_invoke_model_and_validates_result(
    settings: Settings,
    client: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.embeddings.perf_counter_ns",
        Mock(side_effect=[1_000_000, 24_000_000]),
    )
    client.invoke_model.return_value = response()

    result = TitanTextEmbeddingsV2Provider(settings).embed("Synthetic Python engineer")

    assert result.dimensions == 256
    assert result.model_id == "amazon.titan-embed-text-v2:0"
    assert result.input_tokens == 9
    assert result.latency_ms == 23
    assert len(result.embedding) == 256
    assert result.embedding == (0.125,) * 256
    client.invoke_model.assert_called_once()
    kwargs = client.invoke_model.call_args.kwargs
    assert kwargs["modelId"] == "amazon.titan-embed-text-v2:0"
    assert kwargs["accept"] == "application/json"
    assert kwargs["contentType"] == "application/json"
    assert json.loads(kwargs["body"]) == {
        "inputText": "Synthetic Python engineer",
        "dimensions": 256,
        "normalize": True,
    }
    assert boto3.client.call_args.args == ("bedrock-runtime",)
    client_kwargs = boto3.client.call_args.kwargs
    assert client_kwargs["region_name"] == "ap-southeast-2"
    assert client_kwargs["config"].connect_timeout == 17
    assert client_kwargs["config"].read_timeout == 17
    assert client_kwargs["config"].retries == {
        "mode": "standard",
        "total_max_attempts": 1,
    }


@pytest.mark.parametrize("dimensions", [256, 512, 1024])
def test_supported_dimensions_are_configurable(
    settings: Settings,
    dimensions: int,
) -> None:
    settings.embedding_dimensions = dimensions
    provider = TitanTextEmbeddingsV2Provider(settings)
    assert provider.dimensions == dimensions


@pytest.mark.parametrize("dimensions", [128, 768, 1536])
def test_unsupported_dimensions_are_rejected_by_settings(dimensions: int) -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, embedding_dimensions=dimensions)


@pytest.mark.parametrize("dimensions", [256, 512, 1024])
def test_embedding_dimensions_parse_from_environment(
    monkeypatch: pytest.MonkeyPatch, dimensions: int
) -> None:
    monkeypatch.setenv("EMBEDDING_DIMENSIONS", str(dimensions))

    assert Settings.model_validate({"_env_file": None}).embedding_dimensions == dimensions


@pytest.mark.parametrize("dimensions", ["1536", "1024.0", "invalid"])
def test_invalid_embedding_dimensions_are_rejected_from_environment(
    monkeypatch: pytest.MonkeyPatch, dimensions: str
) -> None:
    monkeypatch.setenv("EMBEDDING_DIMENSIONS", dimensions)

    with pytest.raises(ValueError):
        Settings.model_validate({"_env_file": None})


def test_example_environment_file_loads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EMBEDDING_DIMENSIONS", raising=False)
    monkeypatch.delenv("BEDROCK_MAX_OUTPUT_TOKENS", raising=False)
    settings = Settings.model_validate(
        {"_env_file": Path(__file__).resolve().parents[1] / ".env.example"}
    )

    assert settings.embedding_dimensions == 1024
    assert settings.bedrock_max_output_tokens == 1024


def test_unsupported_embedding_model_is_rejected(settings: Settings) -> None:
    settings.embedding_model_id = "some-other-model"
    with pytest.raises(ValueError, match="Only amazon.titan-embed-text-v2"):
        TitanTextEmbeddingsV2Provider(settings)


def test_missing_region_is_rejected(settings: Settings) -> None:
    settings.aws_region = None
    with pytest.raises(ValueError, match="AWS_REGION is required"):
        TitanTextEmbeddingsV2Provider(settings)


def test_live_embedding_requires_explicit_opt_in(
    settings: Settings,
    client: Mock,
) -> None:
    settings.embedding_live_execution_enabled = False

    with pytest.raises(
        EmbeddingProviderError, match="Live embedding execution is disabled"
    ):
        TitanTextEmbeddingsV2Provider(settings).embed("synthetic input")

    boto3.client.assert_not_called()
    client.invoke_model.assert_not_called()


@pytest.mark.parametrize("text", ["", "  ", None, 123])
def test_empty_or_non_text_input_is_rejected_without_aws(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    text: object,
) -> None:
    create_client = Mock()
    monkeypatch.setattr("app.embeddings.boto3.client", create_client)
    with pytest.raises(ValueError, match="non-empty string"):
        TitanTextEmbeddingsV2Provider(settings).embed(text)  # type: ignore[arg-type]
    create_client.assert_not_called()


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"embedding": [0.1], "inputTextTokenCount": 1},
        {"embedding": [0.1] * 256, "inputTextTokenCount": 0},
        {"embedding": [0.1] * 256, "inputTextTokenCount": 8193},
        {"embedding": [True] * 256, "inputTextTokenCount": 1},
        {"embedding": [float("nan")] * 256, "inputTextTokenCount": 1},
        {"embedding": [float("inf")] * 256, "inputTextTokenCount": 1},
        {"embedding": ["0.1"] * 256, "inputTextTokenCount": 1},
    ],
)
def test_invalid_embedding_response_is_rejected(
    settings: Settings,
    client: Mock,
    payload: dict[str, object],
) -> None:
    client.invoke_model.return_value = {"body": BytesIO(json.dumps(payload).encode())}
    with pytest.raises(EmbeddingProviderError, match="invalid vector or token count"):
        TitanTextEmbeddingsV2Provider(settings).embed("synthetic input")


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (NoCredentialsError(), "credentials are missing"),
        (ReadTimeoutError(endpoint_url="https://example.invalid", error="timeout"), "timed out"),
        (
            ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": "private details"}},
                "InvokeModel",
            ),
            "access denied",
        ),
        (
            ClientError(
                {"Error": {"Code": "ThrottlingException", "Message": "private details"}},
                "InvokeModel",
            ),
            "throttled",
        ),
        (
            ClientError(
                {"Error": {"Code": "ValidationException", "Message": "private details"}},
                "InvokeModel",
            ),
            "rejected the embedding request",
        ),
    ],
)
def test_provider_errors_are_sanitized_and_not_retried(
    settings: Settings,
    client: Mock,
    error: Exception,
    expected: str,
) -> None:
    client.invoke_model.side_effect = error
    with pytest.raises(EmbeddingProviderError, match=expected) as exc:
        TitanTextEmbeddingsV2Provider(settings).embed("private synthetic text")
    assert "private details" not in str(exc.value)
    assert exc.value.__suppress_context__
    assert client.invoke_model.call_count == 1


def test_embed_many_is_sequential_and_preserves_input_order(
    settings: Settings,
    client: Mock,
) -> None:
    client.invoke_model.side_effect = [response(tokens=2), response(tokens=3)]
    provider = TitanTextEmbeddingsV2Provider(settings)

    results = provider.embed_many(["first synthetic input", "second synthetic input"])

    assert [result.input_tokens for result in results] == [2, 3]
    assert client.invoke_model.call_count == 2
    assert [
        json.loads(call.kwargs["body"])["inputText"]
        for call in client.invoke_model.call_args_list
    ] == ["first synthetic input", "second synthetic input"]


def test_embed_many_validates_all_inputs_before_spending(
    settings: Settings,
    client: Mock,
) -> None:
    provider = TitanTextEmbeddingsV2Provider(settings)

    with pytest.raises(ValueError, match="non-empty string"):
        provider.embed_many(["valid first input", "  ", "valid third input"])

    client.invoke_model.assert_not_called()


def test_embed_many_stops_on_first_provider_failure(
    settings: Settings,
    client: Mock,
) -> None:
    client.invoke_model.side_effect = [
        response(),
        ClientError(
            {"Error": {"Code": "ThrottlingException", "Message": "synthetic"}},
            "InvokeModel",
        ),
        response(),
    ]

    with pytest.raises(EmbeddingProviderError, match="throttled"):
        TitanTextEmbeddingsV2Provider(settings).embed_many(
            ["first", "second", "third"]
        )

    assert client.invoke_model.call_count == 2
