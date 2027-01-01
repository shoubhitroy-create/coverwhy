"""Loopback HTTP tests: the real ``serve`` command, real sockets, hand-written expected output."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import unittest

import test_service_cli as cli
from test_service_cli import evidence

HEADERS = {
    "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "x-content-type-options": "nosniff",
    "content-security-policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "cross-origin-resource-policy": "same-origin", "referrer-policy": "no-referrer", "connection": "close",
    "server": "coverwhy-service",
}
# Loaded by the interpreter before the service: records every network-related audit event.
AUDIT = '''import os, sys
def hook(name, args):
    if name in ("socket.connect", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo", "socket.gethostbyname",
                "socket.gethostbyaddr", "socket.getnameinfo", "socket.bind", "subprocess.Popen", "os.system"):
        with open(os.environ["CW_AUDIT"], "a") as log:
            log.write(name + "\\n")
sys.addaudithook(hook)
'''


def error(code):
    return ('{"error":"%s","kind":"coverwhy-service-error","schema_version":1}\n' % code).encode()


class HttpCase(cli.ServiceCase):
    def serve(self, *args, env=None):
        """Start the actual command; return (process, port) from its announcement."""
        process = subprocess.Popen(cli.command("serve", "--db", self.db, *args), cwd=self.root,
                                   env=env or cli.environment(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.finish, process)
        line = process.stdout.readline()
        ready = json.loads(line)
        port = ready["port"]
        self.assertEqual(ready, {"kind": "coverwhy-service-listening", "schema_version": 1, "host": "127.0.0.1",
                                 "port": port, "url": f"http://127.0.0.1:{port}/"})
        return process, port

    @staticmethod
    def finish(process):
        if process.poll() is None:
            process.kill()
        process.communicate()

    def stop(self, process, number=signal.SIGTERM):
        process.send_signal(number)
        out, err = process.communicate(timeout=20)
        return process.returncode, out, err

    def raw(self, port, data, timeout=15):
        """Send exact bytes; return everything received until the server closes."""
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as connection:
            connection.sendall(data)
            received = b""
            while True:
                block = connection.recv(65536)
                if not block:
                    return received
                received += block

    def request(self, port, target, method="GET", host=None, extra=()):
        lines = [f"{method} {target} HTTP/1.1", f"Host: {host or f'127.0.0.1:{port}'}", *extra, "", ""]
        return self.parse(self.raw(port, "\r\n".join(lines).encode("latin-1")))

    def parse(self, received):
        head, _, body = received.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        headers = {}
        for line in lines[1:]:
            key, _, value = line.partition(": ")
            self.assertNotIn(key.lower(), headers)
            headers[key.lower()] = value
        return int(lines[0].split(" ")[1]), headers, body

    def assert_error(self, response, status, code):
        self.assertEqual((response[0], response[2]), (status, error(code)))
        self.assertEqual({key: response[1].get(key) for key in HEADERS}, HEADERS)


class ResponseTests(HttpCase):
    def test_every_query_has_cli_bytes(self):
        partial = evidence("4", day=4, partial=True)
        self.store(evidence("1", day=1), evidence("2", day=2, native="failed"), evidence("3", day=3, native="skipped"),
                   partial, evidence(project="bank"))
        self.ok("ingest", "--db", self.db, self.put("again.json", evidence("1", covered=4)), code=3)
        _, port = self.serve()
        branch = {"project": "shop", "repository": "org/web", "branch": "main"}
        for name, filters in (
                ("projects", {}), ("projects", {"limit": "1"}), ("runs", {"project": "shop"}),
                ("runs", {"project": "shop", "limit": "2", "order": "asc"}), ("runs", {"project": "absent"}),
                ("runs", {"project": "shop", "gate": "policy_inconclusive"}),
                ("runs", {"project": "shop", "since": "2026-01-02T00:00:00Z", "until": "2026-01-03T00:00:00Z"}),
                ("run", {"project": "shop", "repository": "org/web", "run_id": "4"}),
                ("run", {"project": "shop", "repository": "org/web", "run_id": "absent"}),
                ("history", {**branch, "scope": "total"}), ("history", {**branch, "scope": "flag:unit"}),
                ("conflicts", {"project": "shop"}), ("tests", branch)):
            with self.subTest(name=name, filters=filters):
                flags = [part for key, value in filters.items() for part in ("--" + key.replace("_", "-"), value)]
                printed = cli.run("query", name, "--db", self.db, *flags)
                self.assertEqual((printed.returncode, printed.stderr), (0, b""))
                target = f"/v1/{name}" + ("?" if filters else "") + "&".join(f"{k}={v}" for k, v in filters.items())
                status, headers, body = self.request(port, target)
                self.assertEqual((status, body), (200, printed.stdout))
                self.assertEqual(headers.pop("content-length"), str(len(body)))
                headers.pop("date")
                self.assertEqual(headers, HEADERS)  # and so no CORS header
        # Not only equal to each other: equal to the hand-written document.
        expected = cli.document("runs", [cli.run_row(partial, gate="policy_inconclusive")])
        self.assertEqual(self.request(port, "/v1/runs?project=shop&gate=policy_inconclusive")[2],
                         cli.compact(expected) + b"\n")
        self.assertEqual([row["run_id"] for row in
                          json.loads(self.request(port, "/v1/runs?project=shop&gate=passed")[2])["items"]], ["1"])

    def test_pagination_and_percent_encoding(self):
        self.store(*(evidence(str(day), day=day) for day in (1, 2, 3)))
        _, port = self.serve()
        target = "/v1/history?project=shop&repository=org%2Fweb&branch=main&scope=total&limit=2"
        first = json.loads(self.request(port, target)[2])
        second = json.loads(self.request(port, target + "&cursor=" + first["next_cursor"])[2])
        self.assertEqual([row["run_id"] for row in first["items"] + second["items"]], ["3", "2", "1"])
        self.assertIsNone(second["next_cursor"])
        self.assert_error(self.request(port, "/v1/runs?project=shop&cursor=" + first["next_cursor"]), 400,
                          "invalid_cursor")

    def test_head_and_other_methods(self):
        self.store(evidence())
        _, port = self.serve()
        full = self.request(port, "/v1/projects")
        status, headers, body = self.request(port, "/v1/projects", "HEAD")
        self.assertEqual((status, headers["content-length"], body), (200, str(len(full[2])), b""))
        self.assertEqual(self.request(port, "/nothing", "HEAD")[::2], (404, b""))
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT", "get", "BREW"):
            with self.subTest(method=method):
                response = self.request(port, "/v1/projects", method)
                self.assert_error(response, 405, "method_not_allowed")
                self.assertEqual(response[1]["allow"], "GET, HEAD")
        body = b"x" * 200_000
        response = self.parse(self.raw(port, b"POST /v1/projects HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
                                             b"Content-Length: %d\r\n\r\n%s" % (port, len(body), body)))
        self.assert_error(response, 405, "method_not_allowed")

    def test_host_and_origin(self):
        self.store(evidence())
        _, port = self.serve()
        for host in (f"127.0.0.1:{port}", f"localhost:{port}", f"LocalHost:{port}"):
            self.assertEqual(self.request(port, "/v1/projects", host=host)[0], 200)
        for host in (f"attacker.example:{port}", "127.0.0.1", "localhost", f"127.0.0.1:{port + 1}", f"[::1]:{port}",
                     f"localhost.attacker.example:{port}", f"127.0.0.1:{port}@attacker.example"):
            with self.subTest(host=host):
                self.assert_error(self.request(port, "/v1/projects", host=host), 403, "host_not_allowed")
        for data in (b"GET /v1/projects HTTP/1.1\r\n\r\n", b"GET /v1/projects HTTP/1.0\r\n\r\n",
                     b"GET /v1/projects HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nHost: attacker.example\r\n\r\n" % port):
            self.assert_error(self.parse(self.raw(port, data)), 400, "bad_request")
        for header in (f"Origin: http://127.0.0.1:{port}", f"Origin: http://localhost:{port}",
                       "Sec-Fetch-Site: same-origin", "Sec-Fetch-Site: none"):
            self.assertEqual(self.request(port, "/v1/projects?", extra=[header])[0], 200)
        for header in ("Origin: https://attacker.example", "Origin: null", f"Origin: http://localhost:{port + 1}",
                       f"Origin: https://127.0.0.1:{port}", "Sec-Fetch-Site: cross-site", "Sec-Fetch-Site: same-site"):
            with self.subTest(header=header):
                self.assert_error(self.request(port, "/v1/projects", extra=[header]), 403, "origin_not_allowed")

    def test_paths_and_parameters(self):
        self.store(evidence())
        _, port = self.serve()
        for target in ("/", "/v1", "/v1/", "/v1/projects/", "/v2/projects", "/v1/%70rojects", "/v1/../v1/projects",
                       "//v1/projects", "/v1/ingest", "/" + cli.CANARY):
            with self.subTest(target=target):
                self.assert_error(self.request(port, target), 404, "not_found")
        for query, code in (
                ("runs", "missing_parameter"), ("runs?project=shop&x=1", "unknown_parameter"),
                ("projects?project=shop", "unknown_parameter"), ("runs?project=shop&project=bank", "repeated_parameter"),
                ("runs?project=", "invalid_parameter"), ("runs?project=a%20b", "invalid_parameter"),
                ("runs?project=shop%00", "invalid_parameter"), ("runs?project=shop%0A", "invalid_parameter"),
                ("runs?project=%ff", "bad_request"), ("runs?project", "bad_request"), ("runs?project=shop&", "bad_request"),
                ("runs?project=shop&limit=0", "invalid_parameter"), ("runs?project=shop&limit=201", "invalid_parameter"),
                ("runs?project=shop&limit=%2B5", "invalid_parameter"), ("runs?project=shop&gate=ok", "invalid_parameter"),
                ("runs?project=shop&commit=" + "A" * 40, "invalid_parameter"),
                ("runs?project=shop&since=2026-13-01T00:00:00Z", "invalid_parameter"),
                ("runs?project=shop&cursor=" + cli.CANARY, "invalid_cursor"),
                ("runs?" + "&".join(f"p{n}=1" for n in range(40)), "bad_request")):
            with self.subTest(query=query):
                self.assert_error(self.request(port, "/v1/" + query), 400, code)

    def test_malformed_and_oversized_requests(self):
        self.store(evidence())
        _, port = self.serve()
        host = b"Host: 127.0.0.1:%d\r\n" % port
        good = b"GET /v1/projects HTTP/1.1\r\n" + host
        for data, status, code in (
                (b"GET /v1/projects\r\n\r\n", 400, "bad_request"), (b"\x16\x03\x01\r\n\r\n", 400, "bad_request"),
                (b"GET /v1/projects HTTP/2.0\r\n" + host + b"\r\n", 400, "bad_request"),
                (b"GET http://127.0.0.1/v1/projects HTTP/1.1\r\n" + host + b"\r\n", 400, "bad_request"),
                (good + b"No colon\r\n\r\n", 400, "bad_request"), (good + b" folded: x\r\n\r\n", 400, "bad_request"),
                (good + b"Content-Length: 5\r\n\r\nhello", 400, "bad_request"),
                (good + b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n", 400, "bad_request"),
                (b"GET /" + b"a" * 5000 + b" HTTP/1.1\r\n" + host + b"\r\n", 414, "request_line_too_long"),
                (b"GET /" + b"a" * 100_000, 414, "request_line_too_long"),
                (good + b"X: " + b"a" * 17_000 + b"\r\n\r\n", 431, "headers_too_large"),
                (good + b"X: 1\r\n" * 64 + b"\r\n", 431, "headers_too_large")):
            with self.subTest(data=data[:50], size=len(data)):
                self.assert_error(self.parse(self.raw(port, data)), status, code)
        self.assertEqual(self.request(port, "/v1/projects")[0], 200)


class ServerTests(HttpCase):
    def test_slow_client_has_a_total_deadline(self):
        self.store()
        _, port = self.serve()
        started = time.monotonic()
        with socket.create_connection(("127.0.0.1", port), timeout=15) as slow:
            slow.sendall(b"GET /v1/projects HTTP/1.1\r\n")
            for _ in range(4):  # steady trickle: a per-read timeout alone would never end this
                time.sleep(1)
                slow.sendall(b"X: 1\r\n")
            self.assertEqual(self.request(port, "/v1/projects")[0], 200)
            self.assertIn(b" 408 ", slow.recv(65536).split(b"\r\n")[0])
        self.assertLess(time.monotonic() - started, 9)

    def test_connection_count_is_bounded(self):
        self.store()
        _, port = self.serve()
        idle = [socket.create_connection(("127.0.0.1", port), timeout=10) for _ in range(16)]
        try:
            time.sleep(0.5)
            status, _, body = self.request(port, "/v1/projects")
            self.assertEqual((status, body), (503, error("busy")))
        finally:
            for connection in idle:
                connection.close()
        time.sleep(0.5)
        self.assertEqual(self.request(port, "/v1/projects")[0], 200)

    def test_listens_on_ipv4_loopback_only(self):
        self.store()
        _, port = self.serve()
        if Path("/proc/net/tcp").exists():
            listening = []
            for table in ("/proc/net/tcp", "/proc/net/tcp6"):
                if Path(table).exists():
                    rows = [line.split() for line in Path(table).read_text().splitlines()[1:]]
                    listening += [row[1] for row in rows if row[3] == "0A" and row[1].endswith(f":{port:04X}")]
            self.assertEqual(listening, [f"0100007F:{port:04X}"])
        addresses = {"::1"} if socket.has_ipv6 else set()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            try:
                probe.connect(("192.0.2.1", 9))  # selects a route; a UDP connect sends nothing
                addresses.add(probe.getsockname()[0])
            except OSError:
                pass
        for address in addresses - {"127.0.0.1"}:
            with self.subTest(family="IPv6" if ":" in address else "IPv4"), self.assertRaises(OSError):
                socket.create_connection((address, port), timeout=3).close()

    def test_no_outbound_connection_or_lookup(self):
        self.store(evidence())
        (self.root / "hook").mkdir()
        self.put("hook/sitecustomize.py", AUDIT.encode())
        log = self.root / "audit.txt"
        env = cli.environment(PYTHONPATH=os.pathsep.join((str(self.root / "hook"), str(cli.ROOT))), CW_AUDIT=str(log))
        # Control: the hook does see a connection attempt.
        subprocess.run([sys.executable, "-c", "import socket; socket.socket().connect_ex(('127.0.0.1', 9))"], env=env,
                       timeout=30, check=True)
        self.assertEqual(log.read_text(), "socket.connect\n")
        log.unlink()
        process, port = self.serve(env=env)
        for target in ("/v1/projects", "/v1/runs?project=shop", "/nothing"):
            self.request(port, target)
        self.stop(process)
        self.assertEqual(log.read_text(), "socket.bind\n")

    def test_ingest_while_serving(self):
        self.store(evidence("0"))
        _, port = self.serve()
        files = [self.put(f"n{n}.json", evidence(str(n), day=n)) for n in range(1, 9)]
        writers = [subprocess.Popen(cli.command("ingest", "--db", self.db, path), env=cli.environment(),
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE) for path in files]
        counts = []
        while any(writer.poll() is None for writer in writers):
            status, _, body = self.request(port, "/v1/runs?project=shop", )
            self.assertEqual(status, 200)
            counts.append(len(json.loads(body)["items"]))
        self.assertEqual([(w.communicate()[1], w.returncode) for w in writers], [(b"", 0)] * 8)
        self.assertEqual(counts, sorted(counts))
        self.assertEqual(len(json.loads(self.request(port, "/v1/runs?project=shop")[2])["items"]), 9)

    def test_restart_on_the_same_port_keeps_data_and_is_silent(self):
        self.store(evidence())
        process, port = self.serve()
        before = self.request(port, "/v1/runs?project=shop")[2]
        self.request(port, "/v1/runs?project=" + cli.CANARY)
        self.request(port, "/" + cli.CANARY)
        if os.name == "posix":
            self.assertEqual(self.stop(process), (0, b"", b""))  # clean stop; no access log
        else:
            self.finish(process)
        process, again = self.serve("--port", str(port))
        self.assertEqual(again, port)
        self.assertEqual(self.request(port, "/v1/runs?project=shop")[2], before)
        if os.name == "posix":
            self.assertEqual(self.stop(process, signal.SIGINT), (0, b"", b""))

    def test_unusable_store_or_port_does_not_listen(self):
        self.refused("serve", "--db", self.root / (cli.CANARY + ".db"))
        self.store()
        _, port = self.serve()
        self.refused("serve", "--db", self.db, "--port", str(port))

    def test_store_lost_while_serving_is_a_fixed_error(self):
        self.store(evidence())
        _, port = self.serve()
        os.replace(self.db, self.root / "moved.db")
        self.assert_error(self.request(port, "/v1/projects"), 503, "store_unavailable")
        os.replace(self.root / "moved.db", self.db)
        self.assertEqual(self.request(port, "/v1/projects")[0], 200)

    def test_serving_does_not_change_the_store(self):
        self.store(evidence())
        before = self.db.read_bytes()
        process, port = self.serve()
        for target in ("/v1/projects", "/v1/runs?project=shop", "/v1/conflicts?project=shop"):
            self.assertEqual(self.request(port, target)[0], 200)
        self.stop(process)
        self.assertEqual(self.db.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
