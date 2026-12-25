"""Differential fuzzing of LCOV input through read_profile and compare.

The oracle is written from the geninfo(1) tracefile description and shares no
code with lcov.py. Every case is seeded. For a longer run:
COVERWHY_LCOV_FUZZ_CASES=50000 python3 -m unittest test_v070_lcov_fuzz
"""
import math
import os
import random
import re
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import coverwhy

CASES = int(os.environ.get("COVERWHY_LCOV_FUZZ_CASES", "1500"))
SEED = int(os.environ.get("COVERWHY_LCOV_FUZZ_SEED", "70"))

# geninfo(1): record grammar. Only DA carries line coverage.
DA = re.compile(r"DA:0*([1-9][0-9]*),([0-9]+)(?:,[^,]*)?")
NUMBER = r"[0-9]+"
DETAIL = [re.compile(p) for p in (
    rf"FN:{NUMBER},.*", rf"FNDA:{NUMBER},.*", rf"FNL:{NUMBER},{NUMBER}(,{NUMBER})?",
    rf"FNA:{NUMBER},{NUMBER},.*", rf"BRDA:{NUMBER},[^,]*,.*,(-|{NUMBER})", rf"(FNF|FNH|BRF|BRH):{NUMBER}")]
SECTION_TAGS = ("FN:", "FNDA:", "FNL:", "FNA:", "BRDA:", "FNF:", "FNH:", "BRF:", "BRH:")
EMBEDDED = re.compile(r":.*(?:SF:(?!:)|(?<!BR)DA:[0-9]+,[0-9]+)")


class Malformed(Exception):
    pass


def oracle(data):
    """Return ({path: (hit, found)}, reasons a note is required) or raise Malformed."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Malformed("encoding")
    files, current, suspicious, claims = {}, None, set(), set()
    if not re.match(r"(?:\s|#.*)*(?:TN|SF):", text.lstrip("\ufeff")):
        raise Malformed("no TN or SF first")  # nothing identifies the format
    for row in re.split(r"\r\n|\r|\n", text.lstrip("\ufeff")):
        if row.startswith("#") or not row.strip():
            continue
        if row.startswith("SF:"):
            if current is not None or not row[3:].strip() or not row.isprintable():
                raise Malformed("SF")
            current = row[3:]
            files.setdefault(current, {})
            if EMBEDDED.search(row):
                suspicious.add("joined")
            continue
        row = row.rstrip(" \t")
        hit = DA.fullmatch(row)
        if hit:
            if current is None:
                raise Malformed("DA outside a section")
            if EMBEDDED.search(row):
                suspicious.add("joined")
            files[current].setdefault(int(hit[1]), []).append(int(hit[2]))
        elif row == "end_of_record":
            if current is None:
                raise Malformed("end_of_record")
            current = None
        elif re.fullmatch(r"L[FH]:[0-9]+", row):
            if current is None:
                raise Malformed("summary outside a section")
            if int(row[3:]):
                claims.add(current)
        elif row.startswith(SECTION_TAGS):
            if current is None:
                raise Malformed("detail outside a section")
            if not any(p.fullmatch(row) for p in DETAIL):
                suspicious.add("detail")
            elif EMBEDDED.search(row):
                suspicious.add("joined")
        elif row.startswith(("TN:", "VER:", "MCDC:", "MCF:", "MCH:")):
            if EMBEDDED.search(row):
                suspicious.add("joined")
        elif re.match(r"[A-Z0-9]+:", row) and not row.startswith(("DA:", "LF:", "LH:")) \
                and not row.partition(":")[0].endswith("SF"):
            suspicious.add("unknown")
        else:
            raise Malformed("record")
    if current is not None or any(not files[p] for p in claims) or not any(files.values()):
        raise Malformed("incomplete")
    return {p: (sum(any(h) for h in lines.values()), len(lines)) for p, lines in files.items()}, suspicious


PATHS = ["src/a.c", "src/b.c", "/abs/x.cpp", "lib/a b.js", "C:\\w\\src\\m.dart", "src\\a.c", "D:/w/k.ts",
         "src/\u65e5\u672c\u8a9e.py", "src/\u00e9.rs", "src/e\u0301.rs", "\u0444/\U0001f600.go", "a,b.c", "a:b.c",
         "webpack:///./src/i.ts", "#x.c", "trail ", " lead.c", "%20[id].tsx", "\\\\srv\\s\\u.c", "NSF::x.h"]


def tracefile(rng, paths):
    """Sections as lists of rows, the way geninfo and other producers write them."""
    sections = []
    for path in paths:
        rows = ["TN:" + rng.choice(["", "unit", "t_1"])] if rng.random() < .6 else []
        rows.append("SF:" + path)
        if rng.random() < .2:
            rows.append("VER:" + rng.choice(["1", "abc123"]))
        if rng.random() < .3:
            rows += rng.choice([["FN:3,main", "FNDA:0,main"], ["FN:3,9,f(int, int)", "FNDA:2,f(int, int)"],
                                ["FNL:0,3,9", "FNA:0,2,ns::f"]]) + ["FNF:1", "FNH:1"]
        if rng.random() < .25:
            rows += ["BRDA:4,0,0,-", "BRDA:4,e0,1,7", "BRDA:5,0,a && b,1", "BRF:3", "BRH:2"]
        lines = [] if rng.random() < .12 else rng.sample(range(1, 40), rng.randint(1, 9))
        checks = rng.random() < .25
        hits = {n: rng.choice([0, 0, 1, 2, 17, 10**9, 2**64, "00", "007"]) for n in lines}
        rows += [f"DA:{n},{h}" + (",1B2M2Y8AsgTpgAmY7PhCfg==" if checks else "") for n, h in hits.items()]
        if rng.random() < .7:
            rows += [f"LF:{len(hits)}", f"LH:{sum(int(h) > 0 for h in hits.values())}"]
        sections.append(rows + ["end_of_record"])
    return sections


def render(rng, sections, dress=True):
    rows = [row for rows in sections for row in rows]
    if dress and rng.random() < .3:
        for _ in range(3):
            rows.insert(rng.randint(0, len(rows)), rng.choice(["# note", "", "#SF:no.c", "#DA:1,1", "   "]))
    newline = rng.choice(["\n", "\n", "\r\n"])
    text = newline.join(rows) + (newline if rng.random() < .8 else "")
    return (b"\xef\xbb\xbf" if dress and rng.random() < .15 else b"") + text.encode("utf-8")


def valid(rng):
    paths = rng.sample(PATHS, rng.randint(1, 5))
    paths += rng.sample(paths, rng.randint(0, len(paths)))
    sections = tracefile(rng, paths)
    if rng.random() < .3:  # repeated DA records inside one section
        for rows in sections:
            hits = [r for r in rows if r.startswith("DA:")]
            if hits:
                rows[-1:-1] = [rng.choice(hits), "DA:%d,%d" % (rng.randint(1, 40), rng.randint(0, 1))]
    return sections


def mutate(rng, data):
    kind = rng.choice(["byte", "byte", "newline", "truncate", "drop", "swap", "repeat", "join", "token"])
    if kind == "byte":
        out = bytearray(data)
        for _ in range(rng.randint(1, 3)):
            at = rng.randrange(len(out))
            byte = rng.choice(b"\x00\t\n\r ,:-#0159ADFLNSae_\\\x7f\xc3\xff\x85")
            out[at:at + rng.randint(0, 1)] = bytes([byte]) if rng.random() < .7 else b""
            if not out:
                break
        return kind, bytes(out)
    if kind == "newline":
        ends = [m.start() for m in re.finditer(b"\n", data)]
        at = rng.choice(ends) if ends else 0
        return kind, data[:at] + data[at + 1:]
    if kind == "truncate":
        return kind, data[:rng.randrange(len(data))]
    if kind == "join":  # a cut-off shard concatenated with the next one
        other = render(rng, valid(rng), dress=False)
        return kind, data[:rng.randrange(len(data))] + other
    if kind == "token":
        old, new = rng.choice([(b"DA:", b"DA:-"), (b"DA:", b"DA: "), (b"SF:", b"SF"), (b"SF:", b"KF:"), (b",", b",,"),
                               (b"DA:", b"da:"), (b"DA:", b"DA:0"), (b"LF:", b"LF:9"), (b"end_of_record", b""),
                               (b"DA:", b"XX:"), (b",", b";"), (b"SF:", b"SF:\xe2\x80\xa8"), (b"DA:", b" DA:")])
        parts = data.split(old)
        if len(parts) == 1:
            return kind, data
        at = rng.randrange(1, len(parts))
        return kind, old.join(parts[:at]) + new + old.join(parts[at:])
    rows = data.split(b"\n")
    at, to = rng.randrange(len(rows)), rng.randrange(len(rows))
    if kind == "drop":
        del rows[at]
    elif kind == "swap":
        rows[at], rows[to] = rows[to], rows[at]
    else:
        rows.insert(to, rows[at])
    return kind, b"\n".join(rows)


def profile_of(path, data):
    if path.exists():
        path.unlink()  # overwriting in place makes ext4 flush every case
    path.write_bytes(data)
    try:
        return coverwhy.read_profile(path)
    except ValueError:
        return None


def check_input(path, data):
    """Return (mismatch or None, profile or None) for one tracefile."""
    profile = profile_of(path, data)
    if profile != profile_of(path, data):
        return "nondeterministic", profile
    try:
        expected, suspicious = oracle(data)
    except Malformed as reason:
        return (None if profile is None else f"accepted malformed input ({reason})"), profile
    if profile is None:
        return "rejected valid input" if not suspicious else None, None
    if set(profile.files) != set(expected):
        return "lost or invented file", profile
    if profile.files != expected:
        return "wrong counts", profile
    said = " ".join(profile.notes)
    wanted = {"joined": ("joined", "LF says", "LH says", "malformed"), "detail": ("malformed",), "unknown": ("unknown",)}
    silent = sorted(kind for kind in suspicious if not any(word in said for word in wanted[kind]))
    if silent:
        return "silent: " + ", ".join(silent), profile
    return None, profile


def check_compare(base, head, **options):
    try:
        report = coverwhy.compare(base, head, by_package=True, **options)
    except ValueError:
        folded = [{p.replace("\\", "/") for p in side.files} for side in (base, head)]
        collides = any(len(f) != len(s.files) for f, s in zip(folded, (base, head)))
        return None if options and collides else "compare rejected two valid profiles"
    if report != coverwhy.compare(base, head, by_package=True, **options):
        return "nondeterministic compare"
    if report["before"] != [sum(c) for c in zip(*base.files.values())] or \
            report["after"] != [sum(c) for c in zip(*head.files.values())]:
        return "wrong totals"
    (x, n), (y, m) = report["before"], report["after"]
    if not math.isclose(report["delta_pp"], 100 * y / m - 100 * x / n, abs_tol=1e-9):
        return "wrong delta"
    for rows in (report["files"], report["packages"]):
        impacts = [row["impact_pp"] for row in rows]
        if abs(math.fsum(impacts) - report["delta_pp"]) > 1e-12 * (100 + sum(map(abs, impacts))):
            return "impacts do not sum to delta"
    if not options:
        listed = {row["file"]: (tuple(row["before"]), tuple(row["after"])) for row in report["files"]}
        for name in set(base.files) | set(head.files):
            pair = (base.files.get(name, (0, 0)), head.files.get(name, (0, 0)))
            if listed.get(name, pair) != pair or (name not in listed and pair[0] != pair[1]):
                return "wrong or missing file row"
    return None


def fuzz(cases, seed):
    """Yield (mismatch, label, case data) and finish with the outcome counts."""
    failures, seen = [], Counter()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "r.info"
        previous = None
        for number in range(cases):
            rng = random.Random(seed * 1_000_003 + number)
            sections = valid(rng)
            data, label = render(rng, sections), "valid"
            if number % 2:
                label, data = mutate(rng, data)
            problem, profile = check_input(path, data)
            seen[label, "accepted" if profile else "rejected"] += 1
            if problem is None and label == "valid" and profile:
                rng.shuffle(sections)
                for rows in sections:  # line records may come in any order
                    where = [i for i, r in enumerate(rows) if r.startswith("DA:")]
                    for i, row in zip(where, rng.sample([rows[i] for i in where], len(where))):
                        rows[i] = row
                again = profile_of(path, render(rng, sections))
                if again is None or again.files != profile.files:
                    problem = "order changes counts"
            if problem is None and profile:
                previous = previous or profile
                problem = check_compare(previous, profile) or \
                    check_compare(profile, previous, normalize_separators=True)
                previous = profile
            if problem:
                failures.append((problem, label, data))
    return failures, seen


class LcovFuzz(unittest.TestCase):
    def test_reader_and_compare_agree_with_oracle(self):
        failures, seen = fuzz(CASES, SEED)
        # Records glued together without a note are the open defects below.
        failures = [f for f in failures if f[0] != "silent: joined"]
        self.assertEqual([], failures[:3], Counter(f[0] for f in failures))
        self.assertEqual(CASES, sum(seen.values()))
        self.assertGreater(seen["valid", "accepted"], CASES // 3)
        self.assertGreater(sum(n for (label, end), n in seen.items() if label != "valid" and end == "accepted"), 0)
        self.assertGreater(seen["truncate", "rejected"], 0)

    def check_glued(self, rows):
        with tempfile.TemporaryDirectory() as folder:
            for row in rows:
                data = f"SF:a.c\nDA:1,1\n{row}\nDA:2,0\nend_of_record\n".encode()
                with self.subTest(row=row):
                    self.assertIsNone(check_input(Path(folder) / "r.info", data)[0])

    @unittest.expectedFailure
    def test_cut_off_shard_joined_to_next_file_is_reported(self):
        # The lines of b.c are counted under a.c and b.c disappears.
        self.check_glued(["VER:1SF:b.c", "MCF:1SF:b.c", "DA:3,1,abcSF:b.c"])

    @unittest.expectedFailure
    def test_line_record_joined_to_previous_record_is_reported(self):
        self.check_glued(["VER:1DA:3,1", "FNDA:1,fDA:3,1", "end_of_record\nSF:b.cDA:3,1"])


if __name__ == "__main__":
    unittest.main()
