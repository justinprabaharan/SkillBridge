import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import Mock

import boto3
from botocore.awsrequest import AWSResponse
from botocore.exceptions import (
    ClientError,
    NoCredentialsError,
    ReadTimeoutError,
)
import pytest

from app.config import Settings
from app.providers import BedrockProvider, MockProvider, ProviderError, build_provider


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        llm_provider="bedrock",
        aws_region="us-east-1",
        bedrock_model_id="example-model",
        bedrock_timeout_seconds=12,
        bedrock_max_output_tokens=200,
        bedrock_temperature=0.3,
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Mock:
    client = Mock()
    monkeypatch.setattr("app.providers.boto3.client", Mock(return_value=client))
    return client


def test_converse_payload_and_result(
    settings: Settings,
    client: Mock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(
        "app.providers.perf_counter_ns",
        Mock(side_effect=[0, 1_000_000, 126_000_000]),
    )
    client.converse.return_value = {
        "output": {"message": {"content": [{"text": "Hello"}, {"text": " world"}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 12, "outputTokens": 2},
        "ResponseMetadata": {"HTTPStatusCode": 200},
    }

    with caplog.at_level("INFO", logger="app.providers"):
        result = build_provider(settings).generate("System instruction", "Synthetic user input")

    assert (result.text, result.input_tokens, result.output_tokens) == ("Hello world", 12, 2)
    assert result.stop_reason == "end_turn"
    assert result.content_block_types == (("text",), ("text",))
    assert result.latency_ms == 125
    assert result.http_status_code == 200
    assert result.request_id
    assert result.model_id == "example-model"
    assert "request_id=" in caplog.text
    assert "model_id=example-model" in caplog.text
    assert "outcome=success" in caplog.text
    assert "input_tokens=12" in caplog.text
    assert "output_tokens=2" in caplog.text
    assert "latency_ms=125" in caplog.text
    assert "Synthetic user input" not in caplog.text
    client.converse.assert_called_once_with(
        modelId="example-model",
        system=[{"text": "System instruction"}],
        messages=[{"role": "user", "content": [{"text": "Synthetic user input"}]}],
        inferenceConfig={"maxTokens": 200, "temperature": 0.3},
    )
    kwargs = boto3.client.call_args.kwargs
    assert boto3.client.call_args.args == ("bedrock-runtime",)
    assert kwargs["region_name"] == "us-east-1"
    assert kwargs["config"].connect_timeout == 12
    assert kwargs["config"].read_timeout == 12
    assert kwargs["config"].retries == {"mode": "standard", "total_max_attempts": 1}


def test_omits_optional_temperature_and_usage(settings: Settings, client: Mock) -> None:
    settings.bedrock_temperature = None
    client.converse.return_value = {"output": {"message": {"content": [{"text": "OK"}]}}}
    result = BedrockProvider(settings).generate("system", "user")
    assert result.input_tokens is None and result.output_tokens is None
    assert client.converse.call_args.kwargs["inferenceConfig"] == {"maxTokens": 200}


@pytest.mark.parametrize(
    ("stop_reason", "expected"),
    [
        ("end_turn", "end_turn"),
        ("stop_sequence", "stop_sequence"),
        ("max_tokens", "max_tokens"),
        ("tool_use", "tool_use"),
        ("unexpected_reason", "other"),
        (None, None),
    ],
)
def test_stop_reason_is_preserved_or_marked_indeterminate(
    settings: Settings,
    client: Mock,
    stop_reason: str | None,
    expected: str | None,
) -> None:
    response = {"output": {"message": {"content": [{"text": "OK"}]}}}
    if stop_reason is not None:
        response["stopReason"] = stop_reason
    client.converse.return_value = response

    result = BedrockProvider(settings).generate("system", "user")

    assert result.stop_reason == expected


@pytest.mark.parametrize("content", [[], [{"text": ""}], [{"text": "  "}], [{"image": {}}]])
def test_empty_text_response(settings: Settings, client: Mock, content: list[dict[str, object]]) -> None:
    client.converse.return_value = {"output": {"message": {"content": content}}}
    with pytest.raises(ProviderError, match="empty text"):
        BedrockProvider(settings).generate("system", "user")


def test_empty_token_limited_response_retains_stop_reason(settings: Settings, client: Mock) -> None:
    client.converse.return_value = {
        "output": {"message": {"content": []}},
        "stopReason": "max_tokens",
        "usage": {"outputTokens": 200},
    }
    result = BedrockProvider(settings).generate("system", "user")
    assert result.text == ""
    assert result.stop_reason == "max_tokens"
    assert result.output_tokens == 200


@pytest.mark.parametrize(
    "response",
    [
        None,
        {},
        {"output": []},
        {"output": {"message": {"content": [None]}}},
        {"output": {"message": {"content": [{"text": 42}]}}},
    ],
)
def test_unexpected_response(settings: Settings, client: Mock, response: object) -> None:
    client.converse.return_value = response
    with pytest.raises(ProviderError, match="unexpected response"):
        BedrockProvider(settings).generate("system", "user")


@pytest.mark.parametrize(("region", "model"), [(None, "model"), ("region", None), (" ", "model")])
def test_missing_bedrock_configuration(settings: Settings, region: str | None, model: str | None) -> None:
    settings.aws_region = region
    settings.bedrock_model_id = model
    with pytest.raises(RuntimeError, match="AWS_REGION and BEDROCK_MODEL_ID"):
        build_provider(settings)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (NoCredentialsError(), "credentials are missing"),
        (ReadTimeoutError(endpoint_url="https://example.invalid", error="timeout"), "timed out"),
        (ClientError({"Error": {"Code": "UnrecognizedClientException", "Message": "private text"}}, "Converse"), "authentication failed"),
        (ClientError({"Error": {"Code": "AccessDeniedException", "Message": "private text"}}, "Converse"), "access denied"),
        (ClientError({"Error": {"Code": "ThrottlingException", "Message": "private text"}}, "Converse"), "throttled"),
        (ClientError({"Error": {"Code": "ModelTimeoutException", "Message": "private text"}}, "Converse"), "timed out"),
        (ClientError({"Error": {"Code": "InternalServerException", "Message": "private text"}}, "Converse"), "service request failed"),
        (ClientError({"Error": {"Code": "ValidationException", "Message": "private text"}}, "Converse"), "rejected the request"),
    ],
)
def test_safe_errors(settings: Settings, client: Mock, error: Exception, expected: str) -> None:
    client.converse.side_effect = error
    with pytest.raises(ProviderError, match=expected) as exc:
        BedrockProvider(settings).generate("private system", "private document")
    assert "private" not in str(exc.value)
    assert exc.value.__suppress_context__
    assert client.converse.call_count == 1


def test_credential_failure_during_client_creation(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.providers.boto3.client", Mock(side_effect=NoCredentialsError()))
    with pytest.raises(ProviderError, match="credentials are missing"):
        BedrockProvider(settings).generate("system", "user")


def test_failed_inference_logs_correlated_metadata_without_prompt_content(
    settings: Settings,
    client: Mock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client.converse.side_effect = ReadTimeoutError(
        endpoint_url="https://example.invalid", error="timeout"
    )

    with caplog.at_level("WARNING", logger="app.providers"):
        with pytest.raises(ProviderError):
            BedrockProvider(settings).generate("private system", "private document")

    assert "request_id=" in caplog.text
    assert "model_id=example-model" in caplog.text
    assert "outcome=failed" in caplog.text
    assert "private" not in caplog.text


def test_mock_selection_never_creates_aws_client(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.llm_provider = "mock"
    create_client = Mock()
    monkeypatch.setattr("app.providers.boto3.client", create_client)
    assert isinstance(build_provider(settings), MockProvider)
    assert build_provider(settings).generate("system", "user").text
    create_client.assert_not_called()


def test_default_provider_is_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    assert isinstance(build_provider(Settings(_env_file=None)), MockProvider)


def test_default_bedrock_settings_use_deterministic_generation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = Mock()
    monkeypatch.setattr("app.providers.boto3.client", Mock(return_value=client))
    client.converse.return_value = {"output": {"message": {"content": [{"text": "OK"}]}}}
    settings = Settings(
        _env_file=None,
        llm_provider="bedrock",
        aws_region="us-east-1",
        bedrock_model_id="example-model",
    )

    BedrockProvider(settings).generate("system", "user")

    assert client.converse.call_args.kwargs["inferenceConfig"] == {
        "maxTokens": 4096,
        "temperature": 0,
    }
    assert boto3.client.call_args.kwargs["config"].retries == {
        "mode": "standard",
        "total_max_attempts": 1,
    }


@pytest.mark.parametrize("max_tokens", [4096, 10_000])
def test_nova_lite_supported_output_token_limits(
    settings: Settings,
    max_tokens: int,
) -> None:
    settings.bedrock_model_id = "amazon.nova-lite-v1:0"
    assert BedrockProvider(settings, max_output_tokens=max_tokens).max_output_tokens == max_tokens


def test_nova_lite_rejects_output_limit_above_model_maximum(settings: Settings) -> None:
    settings.bedrock_model_id = "amazon.nova-lite-v1:0"
    with pytest.raises(ValueError, match="cannot exceed 10000"):
        BedrockProvider(settings, max_output_tokens=10_001)


def test_bedrock_pilot_limits_override_attempt_timeout_and_output(
    settings: Settings,
    client: Mock,
) -> None:
    client.converse.return_value = {"output": {"message": {"content": [{"text": "OK"}]}}}

    BedrockProvider(
        settings,
        max_attempts=1,
        timeout_seconds=60,
        max_output_tokens=1024,
    ).generate("system", "user")

    client_config = boto3.client.call_args.kwargs["config"]
    assert client_config.retries == {"mode": "standard", "total_max_attempts": 1}
    assert client_config.connect_timeout == 60
    assert client_config.read_timeout == 60
    assert client.converse.call_args.kwargs["inferenceConfig"]["maxTokens"] == 1024


def test_unknown_provider_is_rejected(settings: Settings) -> None:
    settings.llm_provider = "invalid"
    with pytest.raises(RuntimeError, match="Unknown LLM_PROVIDER"):
        build_provider(settings)


class RawResponse:
    def __init__(self, data: bytes) -> None:
        self.data = data

    def stream(self, amt: int = 1024, decode_content: bool = False) -> Iterator[bytes]:
        yield self.data


def aws_response(status: int, body: dict[str, object], error_code: str | None = None) -> AWSResponse:
    headers = {"content-type": "application/json"}
    if error_code:
        headers["x-amzn-errortype"] = error_code
    return AWSResponse(
        "https://bedrock-runtime.us-east-1.amazonaws.com",
        status,
        headers,
        RawResponse(json.dumps(body).encode()),
    )


@pytest.fixture
def offline_aws(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "synthetic")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "synthetic")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "credentials"))
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN", "AWS_SECURITY_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(boto3, "DEFAULT_SESSION", None)
    monkeypatch.setattr("botocore.endpoint.time.sleep", lambda _: None)


@pytest.mark.parametrize(
    ("status", "code", "error"),
    [
        (429, "ThrottlingException", "throttled"),
        (500, "InternalServerException", "service request failed"),
        (403, "AccessDeniedException", "access denied"),
        (400, "ValidationException", "rejected the request"),
    ],
)
def test_sdk_does_not_retry_inference_failures_offline(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    offline_aws: None,
    status: int,
    code: str,
    error: str,
) -> None:
    send = Mock(return_value=aws_response(status, {"message": "synthetic error"}, code))
    monkeypatch.setattr("botocore.httpsession.URLLib3Session.send", send)
    with pytest.raises(ProviderError, match=error):
        BedrockProvider(settings).generate("system", "user")
    assert send.call_count == 1


def test_sdk_does_not_retry_timeout_offline(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, offline_aws: None
) -> None:
    send = Mock(side_effect=ReadTimeoutError(endpoint_url="https://example.invalid", error="timeout"))
    monkeypatch.setattr("botocore.httpsession.URLLib3Session.send", send)
    with pytest.raises(ProviderError, match="timed out"):
        BedrockProvider(settings).generate("system", "user")
    assert send.call_count == 1


def test_pilot_retry_limit_makes_only_one_attempt_offline(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    offline_aws: None,
) -> None:
    send = Mock(
        return_value=aws_response(
            429,
            {"message": "synthetic throttling response"},
            "ThrottlingException",
        )
    )
    monkeypatch.setattr("botocore.httpsession.URLLib3Session.send", send)

    with pytest.raises(ProviderError, match="throttled"):
        BedrockProvider(settings, max_attempts=1).generate("system", "synthetic user")

    assert send.call_count == 1


@pytest.mark.parametrize("status, code", [(429, "ThrottlingException"), (500, "InternalServerException")])
def test_environment_one_attempt_is_effective_before_request_and_offline(
    monkeypatch: pytest.MonkeyPatch, offline_aws: None, status: int, code: str,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "bedrock")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("BEDROCK_MODEL_ID", "example-model")
    monkeypatch.setenv("BEDROCK_MAX_ATTEMPTS", "1")
    send = Mock(return_value=aws_response(status, {"message": "synthetic error"}, code))
    monkeypatch.setattr("botocore.httpsession.URLLib3Session.send", send)
    provider = build_provider(Settings(_env_file=None))
    assert isinstance(provider, BedrockProvider)
    assert provider.max_attempts == 1
    send.assert_not_called()
    with pytest.raises(ProviderError):
        provider.generate("system", "synthetic user")
    assert send.call_count == 1


@pytest.mark.parametrize("value", ["0", "-1", "2", "invalid"])
def test_invalid_environment_attempt_count_is_rejected(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("BEDROCK_MAX_ATTEMPTS", value)
    with pytest.raises(ValueError):
        Settings(_env_file=None)
