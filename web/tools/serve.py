"""Validate, package or run the static build with only the Python standard library."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import re
import sys
import threading
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST = "127.0.0.1"
MEDIA = {
    "html": "text/html; charset=utf-8",
    "js": "text/javascript; charset=utf-8",
    "mjs": "text/javascript; charset=utf-8",
    "css": "text/css; charset=utf-8",
    "svg": "image/svg+xml",
    "json": "application/json",
    "txt": "text/plain; charset=utf-8",
    "gz": "application/gzip",
    "wasm": "application/wasm",
    "woff": "font/woff",
    "woff2": "font/woff2",
    "ttf": "font/ttf",
}
RESOURCE = re.compile(
    r"(?:index\.html|catalog\.json|NOTICE\.txt|assets/[\w.-]+"
    r"|snapshots/[a-f0-9]{64}/(?:manifest\.json|(?:[\w-]+/)+(?:[\w-]+\.json\.gz|p\d+-\d+\.bin)))",
    re.ASCII,
)
START = (
    "@echo off\r\n"
    'cd /d "%~dp0"\r\n'
    'python -B "__main__.py" --open\r\n'
    "if errorlevel 1 pause\r\n"
)
INSTRUCTIONS = """AI Conference Papers

Windows users can extract the entire archive and run Start.cmd.
You can also run the ZIP directly with Python 3.12 or newer.

    python -B AI-Conference-Papers-frontend.zip --open

Control-C stops the loopback server. The default address is
http://127.0.0.1:8765/. Use the same browser profile and address to
access your library. Export a private backup in Settings before clearing
browser data or switching devices.

The dist/ directory is a standalone static site. The .json.gz files
use application/gzip and .bin packs use application/octet-stream with byte
ranges. Serve both unchanged without Content-Encoding. Serve from
a dedicated HTTPS origin, or use loopback locally. See dist/NOTICE.txt.

本机启动推荐使用 Python 3.12 或更新版本。检索、阅读和导出无需网络、SDK 或翻译服务。
完整解压后在 Windows 双击 Start.cmd 即可打开。按 Ctrl+C 关闭服务。
个人资料保存在浏览器里。更换设备、浏览器或地址前，请从设置导出私人备份。
"""


def checksum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Site:
    """Only the verified inventory is addressable, never the containing folder."""

    def __init__(self, directory: Path | None = None) -> None:
        here = Path(__file__).resolve().parent
        self.archive = zipfile.ZipFile(here) if here.is_file() else None
        self.root = directory or (here.parent if here.name == "tools" else here) / "dist"
        meta = self.read("offline.json")
        self.version = checksum(meta)
        index = json.loads(meta)
        self.snapshot = index["snapshot"]
        if json.loads(self.read("catalog.json")) != {
            "release": index["release"],
            "snapshot": self.snapshot,
            "packs": index["packs"],
        }:
            raise ValueError("Catalog and inventory disagree")
        self.files: dict[str, tuple[str, int]] = {}
        for name, digest, size in index["files"]:
            if not RESOURCE.fullmatch(name) or ".." in name or name in self.files:
                raise ValueError(f"Invalid resource {name}")
            if name.startswith("snapshots/") and not name.startswith(f"snapshots/{self.snapshot}/"):
                raise ValueError("Mixed snapshots")
            self.files[name] = (digest, size)
        manifest = f"snapshots/{self.snapshot}/manifest.json"
        if self.files[manifest][0] != self.snapshot:
            raise ValueError("Unexpected manifest")
        for name in ("index.html", "catalog.json", "NOTICE.txt"):
            if name not in self.files:
                raise ValueError(f"Missing resource {name}")
        for name in ("offline.json", "offline.js"):
            data = self.read(name)
            self.files[name] = checksum(data), len(data)

    def read(self, name: str) -> bytes:
        if self.archive:
            return self.archive.read("dist/" + name)
        return (self.root / name).read_bytes()

    def checked(self, name: str) -> bytes:
        data = self.read(name)
        if (checksum(data), len(data)) != self.files[name]:
            raise ValueError(f"Incorrect content for {name}")
        return data

    def verify(self) -> None:
        for name in self.files:
            self.checked(name)
        print(f"Verified {len(self.files):,} files. Snapshot {self.snapshot}")

    def pack(self, dest: Path) -> None:
        if self.archive or dest.suffix.lower() != ".zip":
            raise ValueError("Use tools/serve.py --bundle <new-file.zip> in a built checkout")
        with zipfile.ZipFile(dest, "x", compression=zipfile.ZIP_DEFLATED) as bundle:
            def add(name: str, data: bytes, mode: int = zipfile.ZIP_DEFLATED) -> None:
                # Stable timestamp, permissions and entry order on all release hosts.
                entry = zipfile.ZipInfo(name)
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                bundle.writestr(entry, data, compress_type=mode)

            add("__main__.py", Path(__file__).read_bytes())
            add("Start.cmd", START.encode())
            add("README.txt", INSTRUCTIONS.encode())
            for name in sorted(self.files):
                mode = zipfile.ZIP_STORED if name.endswith((".gz", ".woff2", ".bin")) else zipfile.ZIP_DEFLATED
                add("dist/" + name, self.checked(name), mode)
        print(f"Wrote {dest}")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Papers"
    sys_version = ""
    timeout = 30
    site: Site

    def log_message(self, *args: object) -> None:
        pass  # Keep requests, query text and local activity out of logs.

    def do_HEAD(self) -> None:
        self.respond(False)

    def do_GET(self) -> None:
        self.respond(True)

    def respond(self, send_body: bool) -> None:
        port = self.server.server_port
        if self.headers.get("Host") not in {f"{HOST}:{port}", f"localhost:{port}"}:
            self.send_error(400)
            return
        name = self.path.partition("?")[0].removeprefix("/") or "index.html"
        if name not in self.site.files:
            self.send_error(404)
            return
        try:
            data = self.site.checked(name)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            self.send_error(503)
            return
        cache = "public, max-age=31536000, immutable" if name.startswith(("assets/", "snapshots/")) else "no-cache"
        requested = self.headers.get("Range") if name.endswith(".bin") else None
        if requested:
            pair = re.fullmatch(r"bytes=([0-9]{1,10})-([0-9]{1,10})", requested)
            if not pair or not 0 <= int(pair[1]) <= int(pair[2]) < len(data):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{len(data)}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            first, last = int(pair[1]), int(pair[2])
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {first}-{last}/{len(data)}")
            data = data[first : last + 1]
        else:
            self.send_response(200)
        if name.endswith(".bin"):
            self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Type", MEDIA.get(name.rsplit(".", 1)[-1], "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Papers-Build", self.site.version)
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if send_body:
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass


class LocalServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR may let two processes bind a single port.
    # Keep the default Unix restart behavior on systems with POSIX semantics.
    allow_reuse_address = sys.platform != "win32"
    request_queue_size = 48

    def handle_error(self, request, client_address) -> None:
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


def serving(port: int, site: Site) -> bool:
    conn = http.client.HTTPConnection(HOST, port, timeout=2)
    try:
        conn.request("HEAD", "/")
        return conn.getresponse().getheader("X-Papers-Build") == site.version
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true")
    group.add_argument("--bundle", type=Path)
    args = parser.parse_args()
    site = Site()
    if not 0 < args.port <= 65535:
        parser.error("Specify a port from 1 to 65535")
    if args.check:
        site.verify()
        return
    if args.bundle:
        site.pack(args.bundle)
        return
    address = f"http://{HOST}:{args.port}/"
    if serving(args.port, site):
        if args.open:
            webbrowser.open(address)
        print(f"Already running at {address}")
        return
    Handler.site = site
    try:
        server = LocalServer((HOST, args.port), Handler)
    except OSError:
        parser.error(f"Cannot use {address} (stop the other application or choose a port with --port)")
    with server:
        print(f"AI Conference Papers at {address}   Ctrl+C to stop.", flush=True)
        if args.open:
            threading.Timer(0.25, webbrowser.open, (address,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
