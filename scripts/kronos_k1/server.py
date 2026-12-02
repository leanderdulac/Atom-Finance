"""Read-only, token-protected HTTP view of a K1 run directory.

Research and paper only. Standard library only. GET and HEAD only; every other method is 405.
The token comes from the environment (``K1_TOKEN``, at least 24 characters) and is read from the
``Authorization: Bearer`` header only, never from the URL. Only whitelisted names under the run
directory are served, with no path traversal and no symlink escape.

    GET /health                          no token; liveness only
    GET /status                          status.json
    GET /results                         results.json, once the analysis has run
    GET /report                          RESULTS.md
    GET /timings                         timings.jsonl
    GET /files                           JSON list of served files with size and sha256
    GET /files/forecasts/<model>/<d>.npz one shard
    GET /archive                         tar.gz of forecasts, results and timings
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import re
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MIN_TOKEN = 24
TOP_FILES = {"status.json", "results.json", "RESULTS.md", "timings.jsonl", "entrypoint.log", "snapshot_manifest.json"}
SHARD_RE = re.compile(r"^forecasts/(mini|small|base)/\d{4}-\d{2}-\d{2}\.npz$")
ROUTES = {"/status": "status.json", "/results": "results.json", "/report": "RESULTS.md", "/timings": "timings.jsonl"}


def servable(root: Path, rel: str) -> Path | None:
    if rel in TOP_FILES or SHARD_RE.match(rel):
        p = (root / rel)
        try:
            real = p.resolve(strict=True)
        except (FileNotFoundError, OSError):
            return None
        if root.resolve() in real.parents and real.is_file():
            return real
    return None


def list_files(root: Path) -> list[dict]:
    items = []
    for rel in sorted(TOP_FILES):
        p = servable(root, rel)
        if p:
            items.append({"path": rel, "bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()})
    for p in sorted((root / "forecasts").glob("*/*.npz")) if (root / "forecasts").exists() else []:
        rel = p.relative_to(root).as_posix()
        if servable(root, rel):
            items.append({"path": rel, "bytes": p.stat().st_size})
    return items


def make_handler(root: Path, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "k1"

        def log_message(self, fmt, *args):  # never log request lines: they could hold a token someone pasted
            return

        def _deny(self, code: int, msg: str) -> None:
            body = json.dumps({"error": msg}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            if code == 405:
                self.send_header("Allow", "GET, HEAD")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _authed(self) -> bool:
            h = self.headers.get("Authorization", "")
            if not h.startswith("Bearer "):
                return False
            return hmac.compare_digest(h[7:].encode(), token.encode())

        def _send(self, data: bytes, ctype: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _get(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/health":
                return self._send(b'{"ok": true}', "application/json")
            if not self._authed():
                return self._deny(401, "token required")
            if path in ROUTES:
                p = servable(root, ROUTES[path])
                if not p:
                    return self._deny(404, "not ready")
                return self._send(p.read_bytes(), "text/markdown" if path == "/report" else "application/json")
            if path == "/files":
                return self._send(json.dumps(list_files(root), indent=1).encode(), "application/json")
            if path.startswith("/files/"):
                p = servable(root, path[len("/files/"):])
                if not p:
                    return self._deny(404, "not found")
                return self._send(p.read_bytes(), "application/octet-stream")
            if path == "/archive":
                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                    for it in list_files(root):
                        tar.add(str(root / it["path"]), arcname=it["path"])
                return self._send(buf.getvalue(), "application/gzip")
            return self._deny(404, "not found")

        do_GET = _get
        do_HEAD = _get

        def _no(self) -> None:
            self._deny(405, "read-only")

        do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _no

    return Handler


def serve(root: Path, port: int = 8000, token: str | None = None, host: str = "0.0.0.0") -> ThreadingHTTPServer:
    token = token if token is not None else os.environ.get("K1_TOKEN", "")
    if len(token) < MIN_TOKEN:
        raise ValueError(f"K1_TOKEN must be at least {MIN_TOKEN} characters")
    httpd = ThreadingHTTPServer((host, port), make_handler(Path(root), token))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd
