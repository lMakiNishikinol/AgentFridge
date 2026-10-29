import logging

from relay_app.application import create_app

logging.basicConfig(level=logging.INFO, format="%(message)s")
for name in ("mcp", "httpx", "httpx2", "httpcore", "uvicorn.access"):
    logging.getLogger(name).setLevel(logging.CRITICAL)
app = create_app()
