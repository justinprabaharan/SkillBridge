from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.exc import ArgumentError
from sqlalchemy.engine import Engine, URL, make_url
from pydantic import SecretStr


def _as_sqlalchemy_url(database_url: SecretStr | URL) -> URL:
    if isinstance(database_url, URL):
        return database_url
    if not isinstance(database_url, SecretStr):
        raise ValueError("A database URL is required.")
    if not database_url.get_secret_value().strip():
        raise ValueError("A database URL is required.")
    try:
        return make_url(database_url.get_secret_value())
    except (ArgumentError, TypeError, ValueError):
        raise ValueError("Invalid database URL.") from None


def configure_migration_database_url(
    configuration: dict[str, Any],
    *,
    database_url: SecretStr | URL,
    integration_enabled: bool,
    integration_database_url: SecretStr | URL | None,
    allow_integration_migrations: bool,
) -> None:
    if not integration_enabled:
        configuration["sqlalchemy.url"] = _as_sqlalchemy_url(database_url)
        return
    if not allow_integration_migrations:
        raise RuntimeError(
            "PostgreSQL integration migrations require explicit migration opt-in."
        )
    if integration_database_url is None or (
        isinstance(integration_database_url, SecretStr)
        and not integration_database_url.get_secret_value().strip()
    ):
        raise ValueError(
            "A PostgreSQL integration database URL is required for migrations."
        )
    configuration["sqlalchemy.url"] = verify_integration_database(
        integration_database_url
    )


def create_database_engine(database_url: SecretStr | URL) -> Engine:
    if (
        isinstance(database_url, SecretStr)
        and not database_url.get_secret_value().strip()
    ):
        raise ValueError("A PostgreSQL database URL is required.")
    url = _as_sqlalchemy_url(database_url)
    if url.get_backend_name() != "postgresql":
        raise ValueError("Stage 3A requires PostgreSQL; SQLite is not supported.")
    return create_engine(url, pool_pre_ping=True)


def verify_integration_database(database_url: SecretStr | URL) -> URL:
    if (
        isinstance(database_url, SecretStr)
        and not database_url.get_secret_value().strip()
    ):
        raise ValueError("A PostgreSQL integration database URL is required.")
    try:
        url = _as_sqlalchemy_url(database_url)
    except ValueError:
        raise ValueError("Invalid PostgreSQL integration database URL.") from None

    if url.drivername != "postgresql+psycopg":
        raise ValueError("PostgreSQL integration tests require the psycopg driver.")
    if url.database != "skillbridge_test":
        raise ValueError("Refusing to use a non-test PostgreSQL database.")
    if (url.host or "").lower() not in {"127.0.0.1", "localhost"}:
        raise ValueError("Refusing to use a non-loopback PostgreSQL host.")
    if url.port not in {5433, 5434}:
        raise ValueError("Refusing to use an unexpected PostgreSQL port.")
    if not url.username or not url.username.strip():
        raise ValueError("A PostgreSQL integration username is required.")
    if not url.password or not url.password.strip():
        raise ValueError("A PostgreSQL integration password is required.")
    if url.query:
        raise ValueError("Unexpected PostgreSQL integration URL options.")
    return url
