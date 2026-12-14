"""Put the Sarvam API key in the one place the code reads it, or take it back out.

    python scripts/configure.py                 # prompts, hides what you paste
    python scripts/configure.py --key sk_...    # non-interactive
    python scripts/configure.py --verify        # prove the key works right now
    python scripts/configure.py --status
    python scripts/configure.py --clear         # remove it before you upload

The key goes into ``.env`` in the repo root as ``SARVAM_API_KEY``, and
``LLM_MODE`` is set to ``auto`` so the app picks Sarvam up automatically. That
file is gitignored, is never read by the tests, and nothing else in the codebase
changes when it is present or absent.

Get a key at https://dashboard.sarvam.ai -> API Keys -> Create API key
(format ``sk_...``; shown once, so copy it immediately).
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
EXAMPLE_PATH = ROOT / ".env.example"
KEY_NAME = "SARVAM_API_KEY"

WHERE = "https://dashboard.sarvam.ai  ->  API Keys  ->  Create API key"


def _read_env() -> list[str]:
    if ENV_PATH.is_file():
        return ENV_PATH.read_text(encoding="utf-8").splitlines()
    if EXAMPLE_PATH.is_file():
        return EXAMPLE_PATH.read_text(encoding="utf-8").splitlines()
    return ["# AgentMesh local configuration", "", f"{KEY_NAME}=", "LLM_MODE=auto"]


def _write_env(lines: list[str]) -> None:
    ENV_PATH.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    try:
        ENV_PATH.chmod(0o600)  # owner-only; best effort on Windows
    except OSError:
        pass


def _set_key(value: str) -> None:
    lines = _read_env()
    out: list[str] = []
    wrote_key = False
    wrote_mode = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(f"{KEY_NAME}=") or stripped.startswith(f"export {KEY_NAME}="):
            out.append(f"{KEY_NAME}={value}")
            wrote_key = True
        elif stripped.startswith("LLM_MODE="):
            out.append("LLM_MODE=auto" if value else line)
            wrote_mode = True
        elif stripped.startswith("SARVAM_MODEL="):
            current_model = stripped.split("=", 1)[1].strip().strip('"').strip("'").lower()
            if current_model in {"", "sarvam-m", "sarvam-30b", "deterministic-engine", "local_mock", "local"}:
                out.append("SARVAM_MODEL=sarvam-105b")
            else:
                out.append(line)
        else:
            out.append(line)
    if not wrote_key:
        out.append(f"{KEY_NAME}={value}")
    if value and not wrote_mode:
        out.append("LLM_MODE=auto")
    _write_env(out)


def _current_key() -> str:
    """Read the key from .env only (not the wider environment)."""
    if not ENV_PATH.is_file():
        return ""
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith(f"{KEY_NAME}="):
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _mask(key: str) -> str:
    if not key:
        return "(empty)"
    return f"{key[:3]}...{key[-4:]}  ({len(key)} chars)" if len(key) > 10 else "(set, short)"


def cmd_status() -> int:
    key = _current_key()
    print(f".env          : {ENV_PATH}  ({'exists' if ENV_PATH.is_file() else 'missing'})")
    print(f"{KEY_NAME:<14}: {_mask(key)}")
    print(f"status        : {'configured - Sarvam AI will be used' if key else 'no key - local engine will be used'}")
    if not key:
        print(f"\nget one here  : {WHERE}")
        print("then run      : python scripts/configure.py")
    return 0


def cmd_set(value: str) -> int:
    value = value.strip()
    if not value:
        print("empty key, nothing written", file=sys.stderr)
        return 1
    if not value.startswith("sk_"):
        print("warning: Sarvam keys normally start with 'sk_' - saving anyway", file=sys.stderr)
    _set_key(value)
    print(f"wrote {KEY_NAME} to {ENV_PATH}  ->  {_mask(value)}")
    print("next: python scripts/configure.py --verify   (checks it against the API)")
    return 0


def cmd_clear() -> int:
    if not ENV_PATH.is_file():
        print("no .env file, nothing to clear")
        return 0
    _set_key("")
    print(f"cleared {KEY_NAME} in {ENV_PATH}")
    print("the repo is now safe to zip and upload; the demo still runs on the local engine")
    return 0


def cmd_verify() -> int:
    key = _current_key() or os.getenv(KEY_NAME, "")
    if not key:
        print("no key to verify. run: python scripts/configure.py", file=sys.stderr)
        return 1

    sys.path.insert(0, str(ROOT))
    from backend.config import Settings
    from backend.services.llm_provider import SarvamChatClient

    settings = Settings.from_env()
    client = SarvamChatClient(
        api_key=key,
        base_url=settings.sarvam_base_url,
        model=settings.sarvam_model,
        timeout_s=settings.llm_timeout_s,
        max_retries=0,
    )
    print(f"calling {settings.sarvam_base_url}/v2/chat/completions  model={settings.sarvam_model} ...")
    result = client.complete(
        [{"role": "user", "content": "Reply with the single word: ready"}],
        temperature=0.0,
        max_tokens=32,
        purpose="verify",
    )
    if result.ok:
        print(f"OK  ({result.latency_ms} ms)  model said: {result.text.strip()[:60]!r}")
        print("reranking and agent replies will now use Sarvam AI")
        return 0
    print(f"FAILED  {result.error}", file=sys.stderr)
    print("\ncommon causes: key typo, key deleted on the dashboard, no credits, or no network.", file=sys.stderr)
    print(f"keys are managed at {WHERE}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Set or clear the Sarvam API key for local runs")
    parser.add_argument("--key", help="paste the key directly (otherwise you are prompted)")
    parser.add_argument("--verify", action="store_true", help="call the API once to prove the key works")
    parser.add_argument("--status", action="store_true", help="show whether a key is configured")
    parser.add_argument("--clear", action="store_true", help="remove the key before uploading")
    args = parser.parse_args(argv)

    if args.status:
        return cmd_status()
    if args.clear:
        return cmd_clear()
    if args.verify:
        return cmd_verify()
    if args.key:
        return cmd_set(args.key)

    print(f"Get a key here: {WHERE}\n")
    print("Paste your Sarvam API key (input is hidden, nothing is echoed):")
    try:
        value = getpass.getpass("sk_... : ")
    except (EOFError, KeyboardInterrupt):
        print("\ncancelled")
        return 1
    return cmd_set(value)


if __name__ == "__main__":
    raise SystemExit(main())
