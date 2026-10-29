from alembic import context
from relay_app import models  # noqa: F401
from relay_app.config import Settings
from relay_app.db import Base, create_database

settings = Settings()
options = {
    "target_metadata": Base.metadata,
    "compare_type": True,
    "version_table": "relay_alembic_version",
}
if context.is_offline_mode():
    context.configure(
        url=settings.database_url.get_secret_value(),
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        **options,
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    engine, _ = create_database(settings)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, **options)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()
