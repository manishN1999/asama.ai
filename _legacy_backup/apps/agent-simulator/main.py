"""Simulated company-agent worker.

This is the second deployable in the monorepo: a process that runs the five
company agents against a live platform. In production each company would run
its own worker; here they share one process so the demo is one command.

    python -m agentnet.sim.runner --base-url https://your-api.onrender.com
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agentnet.sim.runner import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
