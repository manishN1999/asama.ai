"""Find a free TCP port, so the launcher never prints a URL that cannot work.

    python scripts/free_port.py 8000          # -> 8000, or the next free one
    python scripts/free_port.py 8000 --check  # -> exit 0 if free, 1 if busy

Used by ``run_local.sh`` and ``run_local.bat``. Binds to the same interface the
server will use (0.0.0.0) so a port held by another process is detected, not just
a port held on loopback.
"""

from __future__ import annotations

import argparse
import socket
import sys

MAX_TRIES = 20


def is_free(port: int, host: str = "0.0.0.0") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def find_free(start: int, host: str = "0.0.0.0") -> int | None:
    for port in range(start, start + MAX_TRIES):
        if is_free(port, host):
            return port
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Find a free TCP port for the AgentMesh server")
    parser.add_argument("port", type=int, nargs="?", default=8000)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--check", action="store_true", help="exit 0 if the port is free, 1 if busy")
    args = parser.parse_args(argv)

    if args.check:
        return 0 if is_free(args.port, args.host) else 1

    port = find_free(args.port, args.host)
    if port is None:
        print(
            f"no free port in {args.port}-{args.port + MAX_TRIES - 1}; "
            f"stop something or pass a different port",
            file=sys.stderr,
        )
        return 1
    print(port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
