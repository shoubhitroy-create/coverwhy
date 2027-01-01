"""EXPERIMENTAL read-only loopback HTTP view of the local aggregate evidence store.

This is not a hosted service. It listens on 127.0.0.1 only, has no
authentication, and answers GET/HEAD for six fixed query paths. Any local user
or process on this machine that can open a loopback connection can read every
stored aggregate. Host/Origin checks stop web pages in a browser from reading
it; they do not identify or authorize a caller.

The query table and renderer below are shared with the command line, so a
response body has exactly the bytes that the same ``query`` command prints.
"""
from __future__ import annotations

from datetime import datetime
import http.server
import json
import os
from pathlib import Path
import re
import signal
import socket
import socketserver
import sqlite3
import threading
import time
from typing import Any, Callable, Optional, Union
from urllib.parse import parse_qsl

import coverwhy_service_contract as contract
import coverwhy_service_store as store
from coverwhy_evidence_io import MAX_OUTPUT_BYTES

HOST = "127.0.0.1"
DEFAULT_LIMIT, MAX_LIMIT = 50, 200
MAX_REQUEST_LINE = 4096
MAX_HEAD_BYTES = 16 * 1024
MAX_HEADERS = 64
MAX_THREADS = 16
HEAD_SECONDS = 5.0      # total time to deliver a request head, not per read
WRITE_SECONDS = 15.0    # total time for the client to take the response
DRAIN_SECONDS = 5.0     # shutdown grace for requests already running

GATES = contract.GATES
_LABEL = r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}"
_TIME = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"
_FIELDS = {
    "project": _LABEL, "repository": _LABEL, "branch": _LABEL, "run_id": _LABEL,
    "commit": r"[0-9a-f]{40}|[0-9a-f]{64}", "scope": f"total|(?:flag|component):{_LABEL}",
    "gate": "|".join(GATES), "since": _TIME, "until": _TIME, "order": "asc|desc",
    "limit": "[1-9][0-9]{0,2}", "cursor": r"[\x21-\x7e]{1,2048}",
}
# query name -> (required filters, optional filters)
QUERIES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "projects": ((), ("limit", "cursor")),
    "runs": (("project",), ("repository", "branch", "commit", "run_id", "gate", "since", "until", "order",
                            "limit", "cursor")),
    "run": (("project", "repository", "run_id"), ()),
    "history": (("project", "repository", "branch", "scope"), ("since", "until", "limit", "cursor")),
    "conflicts": (("project",), ("limit", "cursor")),
    "tests": (("project", "repository", "branch"), ("since", "until", "limit", "cursor")),
}
# fixed public error code -> HTTP status
ERRORS = {
    "bad_request": 400, "unknown_parameter": 400, "repeated_parameter": 400, "missing_parameter": 400,
    "invalid_parameter": 400, "invalid_cursor": 400, "host_not_allowed": 403, "origin_not_allowed": 403,
    "not_found": 404, "method_not_allowed": 405, "request_timeout": 408, "request_line_too_long": 414,
    "headers_too_large": 431, "internal_error": 500, "result_too_large": 500, "store_unavailable": 503, "busy": 503,
}
_START = re.compile(rb"([!#$%&'*+.^_`|~0-9A-Za-z-]{1,32}) ([\x21-\x7e]+) HTTP/1\.[01]")
_HEADER = re.compile(rb"([!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}):[ \t]*([\t\x20-\x7e\x80-\xff]*)")


class QueryError(ValueError):
    """A fixed code from ERRORS, and for the command line the store's own fixed message."""

    def __init__(self, code: str, message: str = "Invalid query filter.") -> None:
        super().__init__(message)
        self.code = code


def parse_filters(name: str, raw: dict[str, str]) -> dict[str, Any]:
    """Validate text filters for one query; return keyword arguments for the store reader."""
    required, optional = QUERIES[name]
    if any(key not in required and key not in optional for key in raw):
        raise QueryError("unknown_parameter")
    if any(key not in raw for key in required):
        raise QueryError("missing_parameter")
    result: dict[str, Any] = {}
    for key, value in raw.items():
        if not re.fullmatch(_FIELDS[key], value, re.ASCII):
            raise QueryError("invalid_parameter")
        if key in ("since", "until"):
            try:
                datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                raise QueryError("invalid_parameter") from None
        result[key] = value
    if "since" in result and "until" in result and result["since"] >= result["until"]:
        raise QueryError("invalid_parameter")
    if "limit" in optional:
        result["limit"] = int(raw.get("limit", DEFAULT_LIMIT))
        if result["limit"] > MAX_LIMIT:
            raise QueryError("invalid_parameter")
        result.setdefault("cursor", None)
    if name in ("history", "tests"):  # these reader arguments have no default
        result.setdefault("since", None)
        result.setdefault("until", None)
    return result


def run_query(path: Union[str, Path], name: str, filters: dict[str, Any]) -> dict:
    """Run one validated query on a fresh read-only reader."""
    try:
        with store.open_reader(path) as reader:
            return getattr(reader, name)(**filters)
    except store.StoreError as error:
        message = str(error)  # StoreError messages are fixed; filters other than the cursor are already valid
        code = "invalid_cursor" if message.startswith("cursor ") else "store_unavailable"
        raise QueryError(code, message) from None
    except (sqlite3.Error, OSError):
        raise QueryError("store_unavailable", "Unable to use the local evidence store.") from None


def render(document: dict) -> str:
    """The one JSON form used by both interfaces; the caller adds a single newline."""
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _error_body(code: str) -> bytes:
    return (render({"kind": "coverwhy-service-error", "schema_version": 1, "error": code}) + "\n").encode("ascii")


class _Handler(http.server.BaseHTTPRequestHandler):
    server: "LoopbackServer"
    protocol_version = "HTTP/1.1"

    def log_request(self, code: Any = "-", size: Any = "-") -> None:
        """No access log: request targets contain project, branch and run labels."""

    def log_message(self, format: str, *args: Any) -> None:
        """No other log either: messages can quote request bytes."""

    def version_string(self) -> str:
        return "coverwhy-service"

    def _head(self) -> bytes:
        """Read one request head under one byte budget and one total deadline."""
        deadline = time.monotonic() + HEAD_SECONDS
        data = b""
        while True:
            line_end = data.find(b"\r\n")
            if (line_end if line_end >= 0 else len(data)) > MAX_REQUEST_LINE:
                raise QueryError("request_line_too_long")
            end = data.find(b"\r\n\r\n")
            if (end if end >= 0 else len(data)) > MAX_HEAD_BYTES:
                raise QueryError("headers_too_large")
            if end >= 0:
                return data[:end]
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise QueryError("request_timeout")
            self.connection.settimeout(remaining)
            try:
                block = self.connection.recv(4096)
            except socket.timeout:
                raise QueryError("request_timeout") from None
            if not block:
                raise ConnectionError
            data += block

    def _answer(self) -> bytes:
        lines = self._head().split(b"\r\n")
        start = _START.fullmatch(lines[0])
        if not start:
            raise QueryError("bad_request")
        self.command = start.group(1).decode("ascii")
        if len(lines) - 1 > MAX_HEADERS:
            raise QueryError("headers_too_large")
        headers: dict[str, list[str]] = {}
        for line in lines[1:]:
            header = _HEADER.fullmatch(line)
            if not header:
                raise QueryError("bad_request")
            headers.setdefault(header.group(1).decode("ascii").lower(), []).append(
                header.group(2).decode("latin-1").strip(" \t"))
        names = {f"{host}:{self.server.server_port}" for host in (HOST, "localhost")}
        hosts = headers.get("host", [])
        if len(hosts) != 1:
            raise QueryError("bad_request")
        if hosts[0].lower() not in names:
            raise QueryError("host_not_allowed")  # DNS rebinding arrives with the attacker's name
        if (any(origin.lower() not in {"http://" + name for name in names} for origin in headers.get("origin", []))
                or any(site not in ("same-origin", "none") for site in headers.get("sec-fetch-site", []))):
            raise QueryError("origin_not_allowed")
        if self.command not in ("GET", "HEAD"):
            raise QueryError("method_not_allowed")
        if "transfer-encoding" in headers or any(size != "0" for size in headers.get("content-length", [])):
            raise QueryError("bad_request")
        target = start.group(2).decode("ascii")
        if not target.startswith("/") or "#" in target:
            raise QueryError("bad_request")
        path, _, query = target.partition("?")
        name = path[len("/v1/"):]
        if not path.startswith("/v1/") or name not in QUERIES:
            raise QueryError("not_found")
        filters: dict[str, str] = {}
        if query:
            try:
                pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True, errors="strict",
                                  max_num_fields=len(_FIELDS))
            except ValueError:
                raise QueryError("bad_request") from None
            for key, value in pairs:
                if key in filters:
                    raise QueryError("repeated_parameter")
                filters[key] = value
        body = (render(run_query(self.server.store_path, name, parse_filters(name, filters))) + "\n").encode("ascii")
        if len(body) > MAX_OUTPUT_BYTES:  # the command line refuses the same document
            raise QueryError("result_too_large")
        return body

    def _respond(self, status: int, body: bytes) -> None:
        self.connection.settimeout(WRITE_SECONDS)
        self.send_response(status)
        for key, value in (
            ("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
            ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
            ("Cross-Origin-Resource-Policy", "same-origin"), ("Referrer-Policy", "no-referrer"),
            ("Connection", "close"),
        ):
            self.send_header(key, value)
        if status == 405:
            self.send_header("Allow", "GET, HEAD")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def handle(self) -> None:
        """One request per connection."""
        self.command = ""
        self.request_version = self.protocol_version
        try:
            try:
                status, body = 200, self._answer()
            except QueryError as error:
                status, body = ERRORS[error.code], _error_body(error.code)
            except ConnectionError:
                return
            except Exception:  # never show a traceback, path or value to the client or the terminal
                status, body = 500, _error_body("internal_error")
            self._respond(status, body)
            if status >= 400:
                self._discard_input()
        except OSError:
            pass  # the client went away or was too slow

    def _discard_input(self) -> None:
        """Take a little unread input, so that closing does not reset an error response."""
        self.connection.shutdown(socket.SHUT_WR)
        deadline = time.monotonic() + 0.5
        for _ in range(16):
            self.connection.settimeout(max(0.01, deadline - time.monotonic()))
            if time.monotonic() > deadline or not self.connection.recv(65536):
                return


class LoopbackServer(http.server.ThreadingHTTPServer):
    """Read-only server; the address is a constant, not an option."""
    daemon_threads = True
    request_queue_size = 32
    allow_reuse_address = os.name != "nt"  # on Windows this option would let another process share the port

    def __init__(self, store_path: Union[str, Path], port: int = 0) -> None:
        self.store_path = store_path
        self._slots = threading.BoundedSemaphore(MAX_THREADS)
        super().__init__((HOST, port), _Handler)

    def server_bind(self) -> None:
        # HTTPServer.server_bind calls getfqdn, which can send a DNS query.
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = HOST, self.server_address[1]

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._slots.acquire(blocking=False):
            body = _error_body("busy")
            try:
                request.settimeout(0.2)
                request.recv(MAX_HEAD_BYTES)
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Type: application/json; charset=utf-8\r\n"
                                b"Content-Length: %d\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n%s"
                                % (len(body), body))
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """No traceback: it can contain local paths."""

    def drain(self) -> None:
        """Wait a bounded time for requests that are already running."""
        deadline = time.monotonic() + DRAIN_SECONDS
        for _ in range(MAX_THREADS):
            if not self._slots.acquire(timeout=max(0.0, deadline - time.monotonic())):
                return


def serve(store_path: Union[str, Path], port: int, announce: Callable[[int], int]) -> int:
    """Serve until SIGINT/SIGTERM. Returns 0 after a clean stop, 2 if it cannot serve."""
    run_query(store_path, "projects", {"limit": 1, "cursor": None})  # refuse an unusable store before listening
    server = LoopbackServer(store_path, port)
    stop = threading.Event()
    previous = {number: signal.signal(number, lambda *_: stop.set())
                for number in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGBREAK", None)) if number is not None}
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    try:
        worker.start()
        failed: Optional[int] = announce(server.server_port)
        while not failed and not stop.wait(0.5):  # a timeout keeps signals deliverable on Windows
            if not worker.is_alive():
                failed = 2
        server.shutdown()
        server.drain()
        return failed or 0
    finally:
        server.server_close()
        for number, handler in previous.items():
            signal.signal(number, handler)
