"""Offline native tools only, no CoverWhy imports. Writes a NEW directory."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def produce(out):
    out.mkdir()
    reports = out / "reports"
    reports.mkdir()
    src = Path(__file__).resolve().parent / "src"
    shutil.copytree(src, out / "src")
    receipt, manifest = [], {}
    with tempfile.TemporaryDirectory(prefix="cw-native-") as tmp:
        cwd = Path(tmp)
        for file in src.iterdir():
            shutil.copyfile(file, cwd / file.name)

        def run(*args, selector=None, code=0):
            env = {"PATH": os.environ["PATH"], "LC_ALL": "C"}
            if selector:
                env["POSITIVE"] = selector
            p = subprocess.run(args, cwd=cwd, env=env, capture_output=True, timeout=60)
            receipt.append({"argv": args, "selector": selector, "exit": p.returncode,
                            "stdout": p.stdout.decode(), "stderr": p.stderr.decode()})
            if p.returncode != code:
                raise RuntimeError(receipt[-1])
            return p.stdout

        def add(job, fmt, config, file, raw):
            (reports / job).write_bytes(raw)
            manifest[job] = {"sha256": sha(raw), "format": fmt, "configuration": sha(config),
                             "sources": {file: sha((cwd / file).read_bytes())}}

        versions = {t: run(t, "--version") for t in ("gcc", "gcov", "node")}
        compile_args = ["gcc", "-O0", "--coverage", "-c", "price.c"]
        run(*compile_args)
        run("gcc", "--coverage", "price.o", "-o", "price")
        gcov = ["gcov", "-j", "-t", "price.gcno"]
        c_config = versions["gcc"] + versions["gcov"] + json.dumps([compile_args, gcov]).encode()
        node = ["node", "--test", "--experimental-test-coverage", "--test-coverage-include=choice.mjs",
                "--test-reporter=lcov", "--test-reporter-destination=out.info",
                "--test-reporter=tap", "--test-reporter-destination=out.tap",
                "--test-reporter=junit", "--test-reporter-destination=out.xml", "check.mjs"]
        js_config = versions["node"] + json.dumps(node).encode()
        for case in ("yes", "no"):
            run("./price", *(["positive"] if case == "yes" else []))
            add("c_" + case, "gcov-json", c_config, "price.c", run(*gcov))
            run("gcov", "price.gcno")
            shutil.copyfile(cwd / "price.c.gcov", reports / ("c_" + case + ".gcov"))
            (cwd / "price.gcda").unlink()
            run(*node, selector=case, code=int(case == "no"))
            add("js_" + case, "lcov", js_config, "choice.mjs", (cwd / "out.info").read_bytes())
            sidecars = {ext: (cwd / ("out." + ext)).read_bytes().decode("utf8") for ext in ("tap", "xml")}
            (reports / ("js_" + case + ".json")).write_text(json.dumps(sidecars, indent=2) + "\n")
            for ext in ("tap", "xml", "info"):
                (cwd / ("out." + ext)).unlink()

    for name, value in (("manifest", manifest), ("commands", receipt)):
        (out / (name + ".json")).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    produce(Path(sys.argv[1]))
