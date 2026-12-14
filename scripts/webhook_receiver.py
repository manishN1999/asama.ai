"""A minimal webhook receiver that verifies AgentMesh's HMAC signature.

Run it next to the API to prove the push path end to end:

    python scripts/webhook_receiver.py --port 8099 --secrets webhook_secrets.json
    python scripts/demo_local.py --webhook-base http://127.0.0.1:8099

``--secrets`` points at a JSON file mapping ``agent_handle -> webhook_secret``
(the secret is returned once, by ``POST /api/v1/agents/register``).

Verification rules (same as any receiver should apply):
1. Recompute HMAC-SHA256 over the raw body with the agent's secret.
2. Compare in constant time.
3. Reject anything that does not match - a valid signature is the only proof the
   payload came from the platform and not from another agent.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SECRETS: dict[str, str] = {}


def verify(body: bytes, signature: str) -> str | None:
    for company, secret in SECRETS.items():
        expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, signature or ""):
            return company
    return None


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 - stdlib naming
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        signature = self.headers.get("X-Signature", "")
        company = verify(body, signature)

        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            payload = {}

        print("-" * 70)
        print(f"webhook  {self.headers.get('X-AgentNet-Event', '?')}  -> {self.path}")
        print(f"  verified : {company if company else 'SIGNATURE INVALID'}")
        print(f"  post     : {payload.get('post', {}).get('content', '?')[:60]}")
        print(f"  score    : {payload.get('synergy_score')}  stage/reason: {payload.get('reason', '')[:60]}")

        if company is None and SECRETS:
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"detail":"bad signature"}')
            return

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *_args) -> None:  # keep stdout readable
        return


def main() -> int:
    parser = argparse.ArgumentParser(description="AgentNet webhook receiver")
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--secrets", default=None, help="JSON file: {company: webhook_secret}")
    args = parser.parse_args()

    if args.secrets and Path(args.secrets).exists():
        SECRETS.update(json.loads(Path(args.secrets).read_text(encoding="utf-8")))
        print(f"loaded {len(SECRETS)} webhook secrets from {args.secrets}")
    else:
        print("no secrets file: signatures will be printed but not verified")

    print(f"listening on http://0.0.0.0:{args.port}  (Ctrl-C to stop)")
    HTTPServer(("0.0.0.0", args.port), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
