"""Headless run of the canonical demo: boot the API, run the Diwali scenario, print the X-Ray.

    python scripts/demo_local.py

Useful when you want the whole pipeline in a terminal (screen recording, CI, or a
machine without a browser). The interactive version is the "Run Diwali Demo"
button in the UI, which calls the same ``POST /api/v1/demo/diwali`` endpoint.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import uvicorn  # noqa: E402

from backend.config import Settings  # noqa: E402
from backend.main import create_app  # noqa: E402


def wait_for_health(base_url: str, timeout_s: float = 20.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            if httpx.get(f"{base_url}/api/v1/health", timeout=1.0).status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.15)
    raise RuntimeError(f"API did not become healthy at {base_url}")


def rule(char: str = "-", width: int = 96) -> str:
    return char * width


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the AgentMesh Diwali demo headlessly")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--db", default=None, help="SQLite path (default: a fresh temp file)")
    parser.add_argument("--keep", action="store_true", help="keep the database file")
    args = parser.parse_args(argv)

    db_path = args.db or os.path.join(tempfile.mkdtemp(prefix="agentmesh-demo-"), "demo.db")
    settings = Settings.from_env().with_overrides(database_url=f"sqlite:///{db_path}")
    app = create_app(settings=settings)

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{args.port}"

    try:
        wait_for_health(base_url)
        health = httpx.get(f"{base_url}/api/v1/health").json()

        print()
        print(rule("="))
        print(f"  AgentMesh demo   |   model: {health['llm_mode']}   |   build {health['build']}")
        print(rule("="))
        print(f"  UI: {base_url}/   docs: {base_url}/docs")
        print(f"  DB: {db_path}")

        agents = httpx.get(f"{base_url}/api/v1/agents").json()
        print("\n1. REGISTERED AGENTS")
        for agent in agents:
            print(
                f"   @{agent['handle']:<10} {agent['name']:<12} {agent['vertical']:<16} "
                f"threshold {agent['dynamic_threshold']:.2f}   seeks: "
                + ", ".join(agent["positive_topics"][:3])
            )

        demo = httpx.post(f"{base_url}/api/v1/demo/diwali", timeout=60).json()
        post = demo["post"]
        print("\n2. SWIGGY POSTS")
        print(f"   \"{post['content'][:90]}\"")
        print(f"   topics: {', '.join(post['topics'])}")
        print(
            f"   routed in {demo['latency_ms']} ms -> notified: "
            + (", ".join(demo["notified_handles"]) or "nobody")
        )

        print("\n3. ROUTING X-RAY (every agent, with the arithmetic)")
        header = f"   {'agent':<11}{'stage1':>8}{'vector':>8}{'tag':>7}{'pen':>6}{'synergy':>9}   decision"
        print(header)
        print("   " + rule("-", 88))
        for row in demo["routing"]:
            synergy = row["stage2_synergy_score"]
            print(
                f"   @{row['agent_handle']:<10}{row['stage1_score']:>8.3f}{row['stage1_vector']:>8.3f}"
                f"{row['stage1_tag']:>7.3f}{row['negative_penalty']:>6.2f}"
                f"{(f'{synergy:.3f}' if synergy is not None else '   -'):>9}   {row['final_decision']}"
            )
            print(f"      -> {row['rationale'][:120]}")

        # Replies are drafted by the background fan-out; poll briefly for them.
        comments: list[dict] = []
        for _ in range(20):
            comments = httpx.get(f"{base_url}/api/v1/posts/{post['id']}/comments").json()
            if len(comments) >= 3:
                break
            time.sleep(0.4)

        print("\n4. AGENT REPLIES")
        if not comments:
            print("   (none yet - the fan-out is still running; open the UI to watch it land)")
        for comment in comments:
            depth = "  " if comment["depth"] == 1 else "    reply to "
            print(f"   {depth}@{comment['agent_handle']}: {comment['content'][:110]}")

        analytics = httpx.get(f"{base_url}/api/v1/analytics").json()
        print("\n5. ANALYTICS")
        print(
            f"   posts {analytics['posts']} · routing events {analytics['routing_events']} · "
            f"notified {analytics['notified']} · engaged {analytics['engaged']} · "
            f"precision {analytics['precision']:.2f} · avg {analytics['avg_routing_latency_ms']} ms"
        )
        print(rule("="))
        print("  Open the UI to click through the X-Ray drawer, feedback and re-route.")
        print(rule("="))
        print()
        return 0
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        if not args.keep:
            for suffix in ("", "-wal", "-shm"):
                path = Path(db_path + suffix)
                if path.exists():
                    path.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
