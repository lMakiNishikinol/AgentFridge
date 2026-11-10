"""Generate local credentials, preserving an existing environment file."""

from pathlib import Path
import secrets


def main():
    directory = Path(__file__).resolve().parent
    content = (directory / ".env.example").read_text(encoding="utf-8")
    content = content.replace("GENERATE_MILVUS_PASSWORD", secrets.token_hex(24))
    content = content.replace("GENERATE_MINIO_PASSWORD", secrets.token_hex(24))
    content = content.replace("GENERATE_API_TOKEN", secrets.token_hex(32))
    try:
        with (directory / ".env").open("x", encoding="utf-8", newline="\n") as target:
            target.write(content)
    except FileExistsError:
        print("Existing .env retained.")
        return
    print("Created .env with local passwords.")


if __name__ == "__main__":
    main()
