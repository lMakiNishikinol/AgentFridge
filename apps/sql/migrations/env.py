from alembic import context

from app.core.config import Settings
from app.db import models  # noqa: F401 - register all tables
from app.db.base import Base, UTCDateTime
from app.db.session import create_database


def render_item(type_, obj, autogen_context):
    if type_ == "type" and isinstance(obj, UTCDateTime):
        autogen_context.imports.add("from sqlalchemy.dialects import mysql")
        return "mysql.DATETIME(fsp=6)"
    return False


settings = Settings()
options = {
    "target_metadata": Base.metadata,
    "compare_type": True,
    "render_item": render_item,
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
    # Migrations are a separate invocation, never application startup side effects.
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, **options)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()
