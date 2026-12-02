import sys
from unittest.mock import Mock

import pytest

from app import dev_server


@pytest.mark.parametrize("arguments", [[], ["--reload"]])
def test_dev_server_uses_loopback_without_proxy_headers(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str]
) -> None:
    run = Mock()
    monkeypatch.setattr(dev_server.uvicorn, "run", run)
    monkeypatch.setattr(sys, "argv", ["app.dev_server", *arguments])

    dev_server.main()

    run.assert_called_once_with(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        proxy_headers=False,
        reload=bool(arguments),
    )


@pytest.mark.parametrize("arguments", [["--host", "0.0.0.0"], ["--host"], ["--proxy-headers"]])
def test_dev_server_rejects_exposure_options(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str]
) -> None:
    run = Mock()
    monkeypatch.setattr(dev_server.uvicorn, "run", run)
    monkeypatch.setattr(sys, "argv", ["app.dev_server", *arguments])

    with pytest.raises(SystemExit) as exc:
        dev_server.main()

    assert exc.value.code != 0
    run.assert_not_called()
