"""A minimal SignalOps webhook receiver, standard library only.

    SIGNALOPS_WEBHOOK_SECRET=... python examples/webhook/receiver.py 8787

It checks the signature, then prints each approved draft with its sources. Replace `handle` with your own step:
append to a sheet, create a CRM task, or post to a channel. Put it behind HTTPS before pointing SignalOps at it.
"""

import hashlib
import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any


def verify(raw_body: bytes, header: str | None, secret: str) -> bool:
    """True when the header is the HMAC-SHA256 of the exact raw body."""
    if not header or not header.startswith("sha256=") or not secret:
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(header.removeprefix("sha256="), expected)


def handle(event: dict[str, Any]) -> None:
    if event.get("event") != "draft.approved":
        print("Test event received.")
        return
    account, draft = event["account"], event["draft"]
    print(f"{draft['channel']} approved for {account['name']} ({account['domain']}), score {account['score']}")
    print(f"{draft['lines_traced']} of {draft['claim_lines']} claim lines traced")
    for source in draft["sources"]:
        print(f"  source: {source['title']} <{source['url']}>")


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 (http.server naming)
        length = int(self.headers.get("Content-Length", "0"))
        if length > 1_000_000:
            self.send_error(413)
            return
        raw = self.rfile.read(length)
        if not verify(raw, self.headers.get("X-SignalOps-Signature"), os.environ.get("SIGNALOPS_WEBHOOK_SECRET", "")):
            self.send_error(401, "Bad signature")
            return
        handle(json.loads(raw))
        self.send_response(204)
        self.end_headers()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8787
    print(f"Listening on http://127.0.0.1:{port}")
    HTTPServer(("127.0.0.1", port), Receiver).serve_forever()
