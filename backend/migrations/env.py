from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.config import get_settings
from app.database import configure_migration_database_url

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def run_migrations() -> None:
    settings = get_settings()
    configuration = config.get_section(config.config_ini_section, {})
    integration_url = settings.postgres_integration_test_database_url
    configure_migration_database_url(
        configuration,
        database_url=settings.database_url,
        integration_enabled=settings.postgres_integration_test_enabled,
        integration_database_url=(
            integration_url
            if integration_url is not None
            and settings.postgres_integration_test_enabled
            and settings.postgres_integration_test_allow_migrations
            else None
        ),
        allow_integration_migrations=settings.postgres_integration_test_allow_migrations,
    )

    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()


run_migrations()
