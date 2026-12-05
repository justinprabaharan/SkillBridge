from sqlalchemy.engine import Engine, make_url
from sqlalchemy import create_engine


def create_database_engine(database_url: str) -> Engine:
    if not database_url.strip():
        raise ValueError("A PostgreSQL database URL is required.")
    url = make_url(database_url)
    if url.get_backend_name() != "postgresql":
        raise ValueError("Stage 3A requires PostgreSQL; SQLite is not supported.")
    return create_engine(database_url, pool_pre_ping=True)


def verify_integration_database(database_url: str) -> str:
    url = make_url(database_url)
    if url.get_backend_name() != "postgresql":
        raise ValueError("PostgreSQL integration tests require PostgreSQL.")
    database_name = (url.database or "").casefold()
    if "test" not in database_name:
        raise ValueError(
            "Refusing to use a database without 'test' in its database name."
        )
    return database_url
