from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings


def create_database(settings: Settings):
    connect_args = {
        "connect_timeout": settings.db_connect_timeout,
        "read_timeout": 10,
        "write_timeout": 10,
    }
    if settings.db_ssl_ca:
        connect_args.update(
            ssl_ca=settings.db_ssl_ca,
            ssl_verify_cert=True,
            ssl_verify_identity=True,
        )
    engine = create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        connect_args=connect_args,
        echo=False,
        hide_parameters=True,
        isolation_level="REPEATABLE READ",
    )
    return engine, sessionmaker(bind=engine, expire_on_commit=False)
