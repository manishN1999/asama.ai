"""Platform API service entrypoint.

Run with:
    uvicorn main:app --app-dir apps/platform-api --port 8000
or inside Docker (see Dockerfile).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Allow running straight from a checkout without pip install -e .
SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agentnet.main import create_app  # noqa: E402

app = create_app()


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
        app_dir=str(Path(__file__).resolve().parent),
    )
