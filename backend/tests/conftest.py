from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine, URL

from app.config import Settings, get_settings
from app.database import create_database_engine, verify_integration_database
import app.main as api
from app.persistence import PostgreSQLPersistenceRepository


@pytest.fixture
def loopback_client() -> TestClient:
    async def direct_loopback(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await api.app(scope, receive, send)

    return TestClient(direct_loopback)


def _read_postgres_secret_file() -> dict[str, str | SecretStr]:
    secret_path = Path.home() / ".skillbridge" / "postgres.env"
    if not secret_path.is_file():
        raise RuntimeError("The external PostgreSQL secret file was not found.")

    required_keys = {"POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"}
    values: dict[str, str | SecretStr] = {}
    for raw_line in secret_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or key not in required_keys:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = SecretStr(value) if key == "POSTGRES_PASSWORD" else value

    return values


@pytest.fixture(scope="session")
def postgres_integration_url() -> Iterator[SecretStr]:
    settings = Settings()
    if not settings.postgres_integration_test_enabled:
        pytest.skip("PostgreSQL integration tests were not requested.")
    if not settings.postgres_integration_test_allow_migrations:
        pytest.fail(
            "PostgreSQL integration tests require explicit migration opt-in.",
            pytrace=False,
        )

    configured_secret = settings.postgres_integration_test_database_url
    configured_url: URL | None = None
    if configured_secret is not None and configured_secret.get_secret_value().strip():
        configured_url = verify_integration_database(configured_secret)

    if configured_url is not None and configured_url.port == 5434:
        database_url = configured_url
    else:
        secret = _read_postgres_secret_file()
        database = secret.get("POSTGRES_DB")
        username = secret.get("POSTGRES_USER")
        password = secret.pop("POSTGRES_PASSWORD", None)
        if isinstance(password, str):
            password = SecretStr(password)
        if (
            not isinstance(database, str)
            or not database.strip()
            or not isinstance(username, str)
            or not username.strip()
            or not isinstance(password, SecretStr)
            or not password.get_secret_value().strip()
        ):
            raise RuntimeError(
                "The external PostgreSQL secret file is missing required values."
            )
        url = URL.create(
            "postgresql+psycopg",
            username=username,
            password=password.get_secret_value(),
            host="127.0.0.1",
            port=5433,
            database=database,
        )
        database_url = verify_integration_database(url)

        if configured_url is not None and configured_url != database_url:
            raise RuntimeError(
                "The configured PostgreSQL integration URL does not match the external secret file."
            )

    environment = pytest.MonkeyPatch()
    # Environment variables require strings, so render only at this boundary.
    environment.setenv(
        "POSTGRES_INTEGRATION_TEST_DATABASE_URL",
        database_url.render_as_string(hide_password=False),
    )
    get_settings.cache_clear()
    try:
        yield SecretStr(database_url.render_as_string(hide_password=False))
    finally:
        environment.undo()
        get_settings.cache_clear()


@pytest.fixture(scope="session")
def postgres_engine(postgres_integration_url: SecretStr) -> Iterator[Engine]:
    engine = create_database_engine(postgres_integration_url)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def postgres_migrated(
    postgres_engine: Engine,
    postgres_integration_url: SecretStr,
) -> None:
    config_path = Path(__file__).resolve().parents[1] / "alembic.ini"
    alembic_config = Config(str(config_path))
    alembic_config.set_main_option(
        "script_location",
        str(config_path.parent / "migrations"),
    )
    alembic_config.config_file_name = None
    command.upgrade(alembic_config, "head")


@pytest.fixture
def postgres_repository(
    postgres_engine: Engine,
    postgres_migrated: None,
) -> PostgreSQLPersistenceRepository:
    return PostgreSQLPersistenceRepository(postgres_engine)


@pytest.fixture
def postgres_owner_document(
    postgres_engine: Engine,
    postgres_migrated: None,
) -> Iterator[tuple[str, str]]:
    owner_id = f"integration-owner-{uuid4()}"
    document_id = f"integration-document-{uuid4()}"
    try:
        yield owner_id, document_id
    finally:
        with postgres_engine.begin() as connection:
            connection.execute(
                text(
                    "DELETE FROM documents "
                    "WHERE id = :document_id AND owner_id = :owner_id"
                ),
                {"document_id": document_id, "owner_id": owner_id},
            )
