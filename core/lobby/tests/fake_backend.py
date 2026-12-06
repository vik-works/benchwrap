# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""A stand-in for the backend in the lobby's tests: answers {"ok": true} to everything, prints each request. The
assistant's plan request takes 2 s (a language model at work), so that a client giving up on it can be tested."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import sys
import time


class H(BaseHTTPRequestHandler):
    def _ok(self):
        n = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(n) if n else b""
        if "chunked" in (self.headers.get("transfer-encoding") or ""):  # the lobby streams an upload
            while (size := int(self.rfile.readline().split(b";")[0] or b"0", 16)):
                body += self.rfile.read(size)
                self.rfile.readline()
            self.rfile.readline()
        if len(body) > 1000:
            body = f"<{len(body)} bytes>".encode()
        print(self.command, self.path, body.decode(errors="replace"), flush=True)
        if self.path.startswith("/api/agent/plan"):
            time.sleep(2)
        out = b'{"ok": true}'
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_GET = do_POST = _ok

    def log_message(self, *a):
        pass


print("prewarm stamp:", os.environ.get("BENCHWRAP_PREWARM_STAMP"), flush=True)
print("switches:", " ".join(f"{k}={os.environ.get(k)}" for k in (
    "PUPPET_MODEL", "BENCHWRAP_EMPTY", "BENCHWRAP_IMPORTERS", "BENCHWRAP_DOWNLOAD")), flush=True)
ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
