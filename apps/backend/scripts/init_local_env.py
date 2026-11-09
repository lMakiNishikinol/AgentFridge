"""Local configuration entry point, now PostgreSQL-only."""

from scripts.init_postgres_env import main

if __name__ == "__main__":
    main()
