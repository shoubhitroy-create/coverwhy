"""Local, opt-in CoverWhy recipe for a pair of Go integration coverage directories."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


META = re.compile(r"covmeta\.([0-9a-f]{32})")
COUNTER = re.compile(r"covcounters\.([0-9a-f]{32})\.[0-9]+\.[0-9]+")


def check_snapshot(label, directory):
    if not directory.is_dir():
        raise ValueError(f"{label}: choose an extracted GOCOVERDIR directory")
    metadata = set()
    counters = set()
    for path in directory.iterdir():
        if not path.name.startswith(("covmeta.", "covcounters.")):
            continue
        match = META.fullmatch(path.name)
        destination = metadata
        if match is None:
            match = COUNTER.fullmatch(path.name)
            destination = counters
        if match is None or path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"{label}: malformed, linked, or empty coverage file; re-export this run")
        destination.add(match.group(1))
    if not metadata:
        raise ValueError(f"{label}: no coverage metadata; recover both covmeta and covcounters files")
    if not counters:
        raise ValueError(f"{label}: no execution counters; recover covcounters files, not just covmeta")
    if metadata != counters:
        raise ValueError(f"{label}: coverage metadata and counter IDs do not match; recover the complete artifact")
    if len(metadata) != 1:
        raise ValueError(f"{label}: mixed instrumented binaries; provide one binary per side for this trial")


def compare(base, head):
    for label, directory in (("base", base), ("head", head)):
        check_snapshot(label, directory)
    if base.samefile(head):
        raise ValueError("choose two distinct run directories, not the same artifact twice")
    go = shutil.which("go")
    coverwhy = shutil.which("coverwhy")
    if not go or not coverwhy:
        raise ValueError("activate the CoverWhy environment and put Go 1.20+ on PATH")
    # PATH entries can be relative to the caller. Preserve that resolution
    # before subprocesses change into artifact and temporary directories.
    go, coverwhy = os.path.abspath(go), os.path.abspath(coverwhy)
    # Don't let a go.mod/toolchain directive in an artifact cause a download.
    env = dict(os.environ, GO111MODULE="off", GOENV="off", GOFLAGS="", GOPROXY="off",
               GOSUMDB="off", GOTOOLCHAIN="local", GOWORK="off")
    with tempfile.TemporaryDirectory(prefix="coverwhy-go-") as tmp:
        profiles = []
        for label, directory in (("base", base), ("head", head)):
            out = Path(tmp).resolve() / (label + ".out")
            # covdata treats commas in -i as separators. A fixed "." works for
            # directories with commas or spaces without modifying those inputs.
            conversion = subprocess.run([go, "tool", "covdata", "textfmt", "-i=.", "-o=" + str(out)],
                                        cwd=directory, env=env, stderr=subprocess.PIPE)
            if conversion.returncode or conversion.stderr:
                raise ValueError(f"{label}: go tool covdata reported an error or warning; "
                                 "check your local Go toolchain and artifact; no comparison attempted")
            if not out.is_file() or not out.stat().st_size:
                raise ValueError(f"{label}: go tool covdata did not write a profile")
            with out.open("rb") as stream:
                if not stream.readline().startswith(b"mode: ") or not stream.readline().strip():
                    raise ValueError(f"{label}: no measured statements in the converted profile")
            profiles.append(str(out))
        return subprocess.run([coverwhy, *profiles, "--explain"], cwd=tmp).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="extracted GOCOVERDIR for the earlier run")
    parser.add_argument("head", type=Path, help="extracted GOCOVERDIR for the later run")
    args = parser.parse_args()
    try:
        return compare(args.base, args.head)
    except (ValueError, OSError) as error:
        print(f"No comparison: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
