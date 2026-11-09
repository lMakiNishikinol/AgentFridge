"""Loopback-only provisioning; never drops data or alters existing passwords."""

from dotenv import dotenv_values
from psycopg import connect, sql
from sqlalchemy.engine import make_url

from app.core.config import BACKEND_ROOT


def provision():
    values = dotenv_values(BACKEND_ROOT / ".env")
    url = make_url(values["AF_DATABASE_URL"])
    if (
        values.get("AF_ENV") != "local"
        or url.drivername != "postgresql+psycopg"
        or url.host not in {"127.0.0.1", "localhost"}
    ):
        raise ValueError("Provisioning is restricted to local loopback PostgreSQL")
    with connect(
        host=url.host,
        port=url.port,
        dbname="postgres",
        user="postgres",
        password=values["POSTGRES_PASSWORD"],
        connect_timeout=5,
        autocommit=True,
    ) as connection:
        for user, password, databases in [
            ("agentfridge", url.password, ["agentfridge", "agentfridge_test"]),
            (
                "agentfridge_relay",
                values["AF_LOCAL_RELAY_PASSWORD"],
                ["agentfridge_relay", "agentfridge_relay_test"],
            ),
        ]:
            if not connection.execute(
                "SELECT 1 FROM pg_roles WHERE rolname=%s", (user,)
            ).fetchone():
                connection.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE"
                    ).format(sql.Identifier(user), sql.Literal(password))
                )
            for database in databases:
                if not connection.execute(
                    "SELECT 1 FROM pg_database WHERE datname=%s", (database,)
                ).fetchone():
                    connection.execute(
                        sql.SQL(
                            "CREATE DATABASE {} OWNER {} ENCODING 'UTF8' "
                            "TEMPLATE template0 LC_COLLATE 'C' LC_CTYPE 'C'"
                        ).format(sql.Identifier(database), sql.Identifier(user))
                    )
                owner = connection.execute(
                    "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname=%s", (database,)
                ).fetchone()[0]
                if owner != user:
                    raise ValueError(
                        "Existing database belongs to another role; ownership was not changed"
                    )
                connection.execute(
                    sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(
                        sql.Identifier(database)
                    )
                )
    print("PostgreSQL databases provisioned; business and relay roles are isolated.")


if __name__ == "__main__":
    provision()
