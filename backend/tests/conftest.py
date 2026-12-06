from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.config import Settings, get_settings
from app.database import (
    INTEGRATION_TEST_TARGETS,
    create_database_engine,
    verify_integration_database,
)
import app.main as api
from app.persistence import PostgreSQLPersistenceRepository


@pytest.fixture
def loopback_client() -> Iterator[TestClient]:
    async def direct_loopback(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await api.app(scope, receive, send)

    with TestClient(direct_loopback) as client:
        yield client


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
    if configured_secret is None or not configured_secret.get_secret_value().strip():
        pytest.fail(
            "PostgreSQL integration tests require an explicit "
            "POSTGRES_INTEGRATION_TEST_DATABASE_URL.",
            pytrace=False,
        )
    database_url = verify_integration_database(configured_secret)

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
        with engine.connect() as connection:
            database_name = connection.execute(
                text("SELECT current_database()")
            ).scalar_one()
        if database_name not in {name for _, name in INTEGRATION_TEST_TARGETS}:
            raise RuntimeError(
                "PostgreSQL integration URL connected to an unexpected database."
            )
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
