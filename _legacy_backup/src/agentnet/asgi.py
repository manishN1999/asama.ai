"""ASGI entrypoint: ``uvicorn agentnet.asgi:app``."""

from .main import create_app

app = create_app()
