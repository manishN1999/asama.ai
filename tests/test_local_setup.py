"""Launcher helpers: the free-port picker that keeps run_local honest."""

from __future__ import annotations

import socket
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.free_port import find_free, is_free

ROOT = Path(__file__).resolve().parents[1]


def _hold_a_port():
    """Occupy an ephemeral port and return (socket, port)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", 0))
    sock.listen(1)
    return sock, sock.getsockname()[1]


def test_busy_port_is_detected_and_skipped():
    sock, port = _hold_a_port()
    try:
        assert is_free(port) is False
        chosen = find_free(port)
        assert chosen is not None
        assert chosen != port, "a busy port must not be offered"
        assert chosen > port
    finally:
        sock.close()


def test_check_mode_exit_codes():
    busy, port = _hold_a_port()
    try:
        assert subprocess.run(
            [sys.executable, "scripts/free_port.py", str(port), "--check"], cwd=ROOT
        ).returncode == 1
    finally:
        busy.close()

    free_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    free_sock.bind(("0.0.0.0", 0))
    free_port = free_sock.getsockname()[1]
    free_sock.close()
    assert subprocess.run(
        [sys.executable, "scripts/free_port.py", str(free_port), "--check"], cwd=ROOT
    ).returncode == 0


def test_cli_prints_a_usable_port():
    result = subprocess.run(
        [sys.executable, "scripts/free_port.py", "8300"], cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0
    port = int(result.stdout.strip())
    assert 8300 <= port < 8320
    assert is_free(port)
