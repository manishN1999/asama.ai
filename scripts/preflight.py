"""Check the repo is safe to zip or push, then upload.

    python scripts/preflight.py

Fails loudly if a live-looking key is anywhere in the tree, if ``.env`` still
holds a key, or if a database / screenshot would be shipped.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules", ".mypy_cache", ".ruff_cache"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".zip", ".png", ".jpg", ".jpeg", ".gif", ".pdf", ".ico"}
TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".toml", ".yml", ".yaml", ".json", ".env", ".example",
    ".sh", ".bat", ".js", ".css", ".html", ".cfg", ".ini", "",
}

# A real Sarvam key is sk_ + a long random tail; documentation placeholders are
# short or carry an obvious marker, so they must not trip the scan.
KEY_RE = re.compile(r"sk_[A-Za-z0-9_\-]{20,}")
PLACEHOLDER_HINTS = (
    "your", "xxx", "test", "example", "placeholder", "redacted", "dummy",
    "secret", "fake", "notreal", "should_not", "local", "...", "<", "abc123",
)


def iter_files() -> list[Path]:
    files: list[Path] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        suffix = path.suffix.lower()
        if suffix in SKIP_SUFFIXES:
            continue
        if suffix not in TEXT_SUFFIXES and path.name not in {".env", ".gitignore", ".dockerignore"}:
            continue
        files.append(path)
    return files


def main() -> int:
    problems: list[str] = []
    notes: list[str] = []

    env_path = ROOT / ".env"
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if stripped.startswith("SARVAM_API_KEY="):
                value = stripped.split("=", 1)[1].strip().strip('"').strip("'")
                if value:
                    problems.append(
                        f".env still contains a {len(value)}-character SARVAM_API_KEY. "
                        "Run: python scripts/configure.py --clear"
                    )
                else:
                    notes.append(".env exists with an empty SARVAM_API_KEY (safe)")
    else:
        notes.append("no .env file (nothing to leak)")

    for path in iter_files():
        if path.name == ".env":
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in KEY_RE.finditer(text):
            token = match.group(0)
            if any(hint in token.lower() for hint in PLACEHOLDER_HINTS):
                continue
            problems.append(f"{path.relative_to(ROOT)}: looks like a real key ({token[:6]}...)")

    for pattern in ("*.db", "*.db-wal", "*.db-shm", "*.sqlite3"):
        for path in ROOT.rglob(pattern):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            problems.append(f"{path.relative_to(ROOT)}: local database would be shipped (delete it)")

    for pattern in ("ui-check*.png", "*.egg-info"):
        for path in ROOT.rglob(pattern):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            problems.append(f"{path.relative_to(ROOT)}: generated artifact would be shipped")

    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8") if (ROOT / ".gitignore").is_file() else ""
    if ".env" not in gitignore.split():
        problems.append(".gitignore does not list .env")

    for note in notes:
        print(f"  ok    {note}")

    if problems:
        print()
        for problem in problems:
            print(f"  RISK  {problem}")
        print("\nNOT safe to upload yet. Fix the lines above and re-run.")
        return 1

    print("\nClean: no key, no database, .env ignored. Safe to zip and upload.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
