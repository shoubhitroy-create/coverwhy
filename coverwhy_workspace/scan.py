"""Bounded, sorted discovery. Each directory is enumerated at most once."""

from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

from . import preflight
from .safeio import IGNORED, allowed, directory, linked, relative, _stable

MIB = 1024 * 1024
ROOT = Path(__file__).absolute().parent.parent
BOOT = (
    "import sys; sys.path.insert(0,sys.argv[1]); "
    "from coverwhy_workspace.probe import main; sys.exit(main())"
)


@dataclass(frozen=True)
class Limits:
    depth: int = 8
    entries: int = 10000
    size: int = 8 * MIB
    probes: int = 64
    seconds: int = 15


def probe(data, timeout):
    # The interpreter, working directory and imported modules are from the
    # trusted checkout. Never add a target to sys.path or invoke a shell.
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-S", "-c", BOOT, str(ROOT)],
        cwd=ROOT,
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {},
        timeout=timeout,
        check=False,
    )
    if child.returncode == 3:
        raise ValueError("not a usable report")
    if child.returncode:
        raise OSError("parser stopped")
    return json.loads(child.stdout)


def candidate(name, explicit=False, path=""):
    n = name.lower()
    if (
        n
        in {
            "package.json",
            "package-lock.json",
            "tsconfig.json",
            "pom.xml",
            "settings.xml",
            "web.config",
            "google-services.json",
            "composer.json",
            "coverage-final.json",
            "coverage-summary.json",
        }
        or n.endswith((".cw.json", ".tfvars.json"))
        or n.startswith(
            (
                "appsettings.",
                "local.settings.",
                "firebase-",
                "config.",
                "launchsettings.",
            )
        )
    ):
        return False
    known_folder = any(
        part.lower()
        in {
            "coverage",
            "reports",
            "test-results",
            "testresults",
            "surefire-reports",
            "failsafe-reports",
            "junit",
            "lcov",
        }
        for part in path.split("/")[:-1]
    )
    if (explicit or known_folder) and n.endswith(
        (".json", ".xml", ".txt", ".out", ".info")
    ):
        return True
    return (
        n.endswith((".lcov", ".coverprofile", ".cov", ".junit", ".cobertura"))
        or n in {"coverage", "coverprofile", "coverage.txt", "cover.txt", "lcov"}
        or (
            n.endswith((".json", ".xml", ".info", ".out", ".txt"))
            and any(
                k in n
                for k in (
                    "cover",
                    "cov.",
                    "lcov",
                    "junit",
                    "test",
                    "report",
                    "result",
                    "surefire",
                    "failsafe",
                    "cobertura",
                )
            )
        )
    )


class Scan:
    def __init__(self, limits=Limits(), configs=False):
        self.limits = limits
        self.configs = configs
        self.left = limits.entries
        self.remaining = 64 * MIB
        self.count = 0
        self.identities = {}
        self.origin = None
        self.found = []
        self.omitted = Counter()
        self.deadline = time.monotonic() + limits.seconds
        self.truncated = False

    def omit(self, reason, partial=False):
        self.omitted[reason] += 1
        self.truncated |= partial

    def expired(self):
        if time.monotonic() < self.deadline:
            return False
        self.omitted["time limit"] = 1
        self.truncated = True
        return True

    def inspect(self, folder, name, info, path, explicit=False):
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or linked(info):
            self.omit("link or special file")
            return
        if self.configs:
            if not preflight.supported(path) or (
                not explicit and not path.lower().endswith((".yml", ".yaml"))
            ):
                return
        elif not candidate(name, explicit, path):
            if explicit or name.lower().endswith((".xml", ".json", ".info", ".out")):
                self.omit("outside report name policy")
            return
        size = info.st_size
        if size == 0:
            self.omit("empty")
            return
        if size > min(self.limits.size, 262144 if self.configs else 32 * MIB):
            self.omit("size limit", True)
            return
        if size > self.remaining or self.count >= self.limits.probes:
            self.omit("read or probe limit", True)
            return
        self.count += 1
        self.remaining -= size
        try:
            data = folder.read(name, info, size)
            if self.configs:
                self.found.append(preflight.analyze(path, data))
                return
            if self.expired():
                return
            kind, unit, mode = probe(
                data,
                max(
                    0.01,
                    min(
                        max(5, self.limits.seconds / 3),
                        self.deadline - time.monotonic(),
                    ),
                ),
            )
            _stable(info, folder.stat(name))
            self.identities[path] = info
            self.found.append(
                dict(
                    path=path,
                    size=size,
                    format=kind,
                    unit=unit,
                    mode=mode or None,
                    sha256=hashlib.sha256(data).hexdigest(),
                )
            )
        except subprocess.TimeoutExpired:
            self.omit("parser timeout", True)
        except ValueError:
            self.omit("unrecognized or invalid")
        except OSError:
            self.omit("unavailable, changed or parser stopped", True)

    def walk(self, folder, prefix="", depth=0):
        if self.expired():
            return
        names = []
        with os.scandir(folder.anchor) as entries:
            for entry in entries:
                if self.expired():
                    return
                if self.left == 0:
                    self.omit("entry limit (directory skipped)", True)
                    return
                self.left -= 1
                names.append(entry.name)
        for name in sorted(names):
            if self.expired():
                break
            if not allowed(name) or name.lower() in IGNORED:
                self.omit("private, ignored or unsafe name")
                continue
            path = prefix + name
            try:
                info = folder.stat(name)
                if linked(info):
                    self.omit("link or special file")
                elif stat.S_ISDIR(info.st_mode):
                    if self.configs and path not in (
                        ".github",
                        ".github/workflows",
                        ".circleci",
                    ):
                        continue
                    if depth >= self.limits.depth:
                        self.omit("depth limit", True)
                        continue
                    with folder.child(name, info) as child:
                        self.walk(child, path + "/", depth + 1)
                else:
                    self.inspect(folder, name, info, path)
            except OSError:
                self.omit("unreadable or changed entry", True)

    def recheck(self, root):
        # Revalidate earlier reports after the whole second scan, outside
        # the parser. Never trust inventory strings to select these paths.
        with directory(root) as folder:
            if not os.path.samestat(self.origin, os.fstat(folder.fd)):
                raise OSError("workspace changed")
            for path, before in self.identities.items():
                parts = relative(path)
                parent = folder
                with ExitStack() as stack:
                    for name in parts[:-1]:
                        parent = stack.enter_context(
                            parent.child(name, parent.stat(name))
                        )
                    _stable(before, parent.stat(parts[-1]))

    def run(self, root, only=(), missing_ok=False):
        with directory(root) as folder:
            self.origin = os.fstat(folder.fd)
            if not only:
                self.walk(folder)
            else:
                requested = sorted(set(tuple(relative(p)) for p in only))
                if len(requested) > self.limits.entries:
                    raise ValueError("too many paths")
                for parts in requested:
                    if self.expired():
                        break
                    parent = folder
                    try:
                        with ExitStack() as stack:
                            for name in parts[:-1]:
                                parent = stack.enter_context(
                                    parent.child(name, parent.stat(name))
                                )
                            name = parts[-1]
                            self.inspect(
                                parent, name, parent.stat(name), "/".join(parts), True
                            )
                    except FileNotFoundError:
                        if not missing_ok:
                            raise
                        self.omit("requested file missing")
        self.found.sort(key=lambda item: item["path"])
        return {
            "schema": 1,
            "kind": "preflight" if self.configs else "scan",
            "configs" if self.configs else "reports": self.found,
            "omitted": dict(self.omitted),
            "partial": self.truncated,
        }
