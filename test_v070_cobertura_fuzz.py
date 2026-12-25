"""Differential fuzzing of cobertura.py against an independent ElementTree oracle.

The oracle builds a tree from trusted, locally generated data and follows the
v0.7.0 contract; it shares no code with cobertura.py. For a longer run:

    COVERWHY_FUZZ_CASES=20000 python -m unittest test_v070_cobertura_fuzz
"""
from __future__ import annotations

import os
import random
import re
import sys
import time
import unittest
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from xml.sax.saxutils import escape

import cobertura

CASES = int(os.environ.get("COVERWHY_FUZZ_CASES", "1000"))
SEED = int(os.environ.get("COVERWHY_FUZZ_SEED", "70"))
SLOWEST = 2.0  # CPU seconds for one small report

ALLOWED = {"coverage": ["sources", "packages"], "sources": ["source"], "packages": ["package"],
           "package": ["classes"], "classes": ["class"], "class": ["methods", "lines"],
           "methods": ["method"], "method": ["lines"], "lines": ["line"]}
RECORDS = "packages package classes class methods method lines line".split()
ENCODINGS = "utf-8 utf-16 utf-16le utf-16be us-ascii iso-8859-1 windows-1252".split()


class Rejected(Exception):
    """The oracle's reason for refusing a report."""


# --- Oracle ---------------------------------------------------------------

def decode(data):
    """Good enough to find ASCII markup in any encoding the parser supports."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    if data[1:2] == b"\0":
        return data.decode("utf-16-le", "replace")
    if data[:1] == b"\0":
        return data.decode("utf-16-be", "replace")
    return data.decode("latin-1").replace("\xef\xbb\xbf", "", 1)


def check_prolog(text):
    declared = re.match(r"<\?xml\s[^>]*?encoding\s*=\s*[\"']([^\"']*)", text)
    if declared and declared.group(1).lower() not in ENCODINGS:
        raise Rejected("encoding")
    position = 0
    while True:  # step over the declaration, comments and processing instructions
        rest = text[position:].lstrip(" \t\r\n")
        position = len(text) - len(rest)
        if rest.startswith("<?"):
            position = text.index("?>", position) + 2
        elif rest.startswith("<!--"):
            position = text.index("-->", position) + 3
        else:
            break
    if not rest.startswith("<!DOCTYPE"):
        return
    bare = r"<!DOCTYPE\s+coverage\s+(SYSTEM|PUBLIC\s+(\"[^\"]*\"|'[^']*'))\s*(\"[^\"]*\"|'[^']*')\s*>"
    if not re.match(bare, rest):
        raise Rejected("doctype")
    for piece in text.split("&")[1:]:
        name, semicolon, _ = piece.partition(";")
        if not semicolon or not (name in ("amp", "lt", "gt", "quot", "apos")
                                 or re.fullmatch("#[0-9]+|#x[0-9a-fA-F]+", name)):
            raise Rejected("entity")


def whole(value, low, high):
    if value is None or not value or set(value) - set("0123456789") or len(value) > 20:
        raise Rejected("number")
    if not low <= int(value) <= high:
        raise Rejected("range")
    return int(value)


def oracle(data):
    """Return (files, branches, noted summary names) or raise Rejected."""
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, LookupError, UnicodeError, ValueError):
        raise Rejected("xml") from None
    check_prolog(decode(data))
    namespace, _, local = root.tag.rpartition("}")
    if local != "coverage":
        raise Rejected("root")

    def depth(element):
        return 1 + max((depth(child) for child in element), default=0)

    if depth(root) > 32:
        raise Rejected("depth")

    def known(element):
        """Direct children in the report's own namespace and place."""
        name = element.tag.rpartition("}")[2]
        found = []
        for child in element:
            space, _, child_name = child.tag.rpartition("}")
            if space != namespace:
                continue
            if child_name in ALLOWED.get(name, ()):
                found.append((child_name, child))
            elif child_name in RECORDS:
                raise Rejected("misplaced")
        return found

    def walk(element, *names):
        """Validate every known child, then follow the named path."""
        children = known(element)
        if not names:
            return [element]
        return [leaf for name, child in children if name == names[0] for leaf in walk(child, *names[1:])]

    def validate(element):
        for _, child in known(element):
            validate(child)

    validate(root)
    branches = False

    def records(cls, *path):
        nonlocal branches
        found = []
        for line in walk(cls, *path):
            found.append((whole(line.get("number"), 1, 10_000_000), whole(line.get("hits"), 0, 10 ** 20) > 0))
            branches |= line.get("branch", "").lower() == "true" or line.get("condition-coverage") is not None
        return found

    if not [1 for name, _ in known(root) if name == "packages"]:
        raise Rejected("no packages")
    measured, hit, seen = {}, {}, []
    for cls in walk(root, "packages", "package", "classes", "class"):
        filename = cls.get("filename", "")
        if not filename or len(filename) > 4096 or not filename.isprintable():
            raise Rejected("filename")
        seen.append(filename)
        own, method = records(cls, "lines", "line"), records(cls, "methods", "method", "lines", "line")
        numbers = {n for n, _ in own or method}
        measured.setdefault(filename, set()).update(numbers)
        hit.setdefault(filename, set()).update(n for n, covered in own + method if covered and n in numbers)
    files = {name: (len(hit[name]), len(measured[name])) for name in measured}
    covered, total = (sum(pair[i] for pair in files.values()) for i in (0, 1))
    if not total:
        raise Rejected("no lines")

    noted = set()
    for name, actual in (("lines-valid", total), ("lines-covered", covered)):
        value = root.get(name)
        if value is not None and not (re.fullmatch("[0-9]{1,20}", value) and int(value) == actual):
            noted.add(name)
    rate = root.get("line-rate")
    if rate is not None:
        try:
            wrong = abs(Decimal(rate) * total - covered) > Decimal("0.0001") * total
        except InvalidOperation:
            wrong = True
        if wrong:
            noted.add("line-rate")
    if len(walk(root, "sources", "source")) > 1 and len(seen) != len(set(seen)):
        noted.add("sources")
    return files, branches, noted


# --- Generator ------------------------------------------------------------

NAMES = ["a.py", "src/b.js", "C:\\w\\c.cs", "d e.py", "x&y<z>\".py", "A.py", "./a.py", "../up.py", "/etc/passwd",
         "http://example.invalid/x"]
WIDE = ["caf\xe9.py", "\xfcber/\xdf.cs"]
UNICODE = ["\u65e5\u672c.py", "\U0001f600.py", "e\u0301.py"]
ODD = ["", "0", "-1", "+1", " 1", "1 ", "1.0", "1e2", "0x1", "\u0661", "\xb2", "007", "10000000", "10000001",
       "9" * 20, "9" * 21, "9" * 5000, "nan", "true", "1_0", "1\t", "&#49;", "1&#10;"]
JUNK = ["<!-- <line number='9' hits='1'/> -->", "<![CDATA[<line number=\"8\" hits=\"1\"/>&amp;]]>", "<?p <lines> ?>",
        "text", "&#65;", "&amp;", "&lt;line/>", "<extra a='1'>x<deep/></extra>",
        "<o:line xmlns:o='urn:o' number='7' hits='1'/>", "<o:package xmlns:o='urn:o'><o:line/></o:package>",
        "<line xmlns='urn:other' number='bad'/>", "\n\t "]
TRICKS = ["&foo;", "&#0;", "&#x110000;", "&", "<!ENTITY a 'b'>", "%pe;", "]]>", "\0", "&lt", "<![CDATA[", "<!--",
          "<!DOCTYPE coverage>", "<line/>", "<lines>", "</lines>", "<class filename='z'/>", "<packages/>", "\ufffe",
          "<!-- -- -->", "&foo;" * 40, "<x:y/>", "<?xml version='1.0'?>", "<![CDATA[&foo;]]>", "<!--&foo;-->"]
DOCTYPES = ["<!DOCTYPE coverage SYSTEM \"http://cobertura.invalid/coverage-04.dtd\">",
            "<!DOCTYPE coverage PUBLIC '-//x' 'file:///etc/passwd'>", "<!DOCTYPE coverage SYSTEM '/etc/passwd' >"]
BAD_DOCTYPES = ["<!DOCTYPE coverage>", "<!DOCTYPE coverage []>", "<!DOCTYPE html SYSTEM 'x'>",
                "<!DOCTYPE coverage [<!ENTITY f SYSTEM 'file:///etc/passwd'>]>",
                "<!DOCTYPE coverage SYSTEM 'x' [<!ENTITY % p SYSTEM 'http://x.invalid/'>%p;]>",
                "<!DOCTYPE coverage SYSTEM 'x' []>", "<!DOCTYPE coverage SYSTEM 'x' [<!ATTLIST line hits CDATA '1'>]>",
                "<!DOCTYPE coverage [<!ATTLIST line hits CDATA '1'>]>",
                "<!DOCTYPE coverage [<!ENTITY a 'aaaa'><!ENTITY b '&a;&a;&a;'>]>"]


class Generator:
    def __init__(self, rng):
        self.rng = rng
        self.odd = rng.random() < 0.12
        self.prefix = rng.choice(["", "", "", "c:"])
        self.names = NAMES + WIDE + UNICODE

    def tag(self, name, attrs=(), body=""):
        rng = self.rng
        attrs = list(attrs)
        rng.shuffle(attrs)
        text = "".join(" {}={}{}{}".format(k, q, escape(v, {q: "&#%d;" % ord(q)}) if ";" not in v else v, q)
                       for k, v in attrs for q in [rng.choice("\"'")])
        name = self.prefix + name
        if not body and rng.random() < 0.8:
            return f"<{name}{text}/>"
        return f"<{name}{text}>{body}</{name}>"

    def junk(self):
        if self.odd and self.rng.random() < 0.01:  # often misplaced
            return self.tag(self.rng.choice(RECORDS))
        return self.rng.choice(JUNK) if self.rng.random() < 0.08 else ""

    def many(self, low, high, make):
        return self.junk() + "".join(make() + self.junk() for _ in range(self.rng.randint(low, high)))

    def number(self, high):
        rng = self.rng
        if self.odd and rng.random() < 0.04:
            return rng.choice(ODD)
        return "0" * rng.choice([0] * 9 + [2]) + str(rng.randint(0 if high == 3 else 1, high))

    def line(self):
        rng = self.rng
        attrs = [("number", self.number(12)), ("hits", self.number(3))]
        if rng.random() < 0.05:
            attrs.append(("branch", rng.choice(["true", "True", "false", ""])))
        if rng.random() < 0.02:
            attrs.append(("condition-coverage", "50% (1/2)"))
        if rng.random() < 0.01:
            attrs.append(("pad", "p" * rng.choice([5000, 70000])))
        if self.odd and rng.random() < 0.01:
            attrs.pop(rng.randrange(2))
        return self.tag("line", attrs)

    def lines(self):
        return self.tag("lines", body=self.many(0, 6, self.line))

    def klass(self):
        rng = self.rng
        filename = rng.choice(self.names[:4] if rng.random() < 0.6 else self.names)
        if self.odd and rng.random() < 0.08:
            filename = rng.choice(["", "a&#10;b", "a&x;b", "a&#66;c", "a&quot;&lt;b", "&#x202e;x", "p" * 4096, "p" * 4097,
                                   "&#9;", "\u00a0.py"])
        parts = [self.lines() for _ in range(rng.choice([0, 1, 1, 1, 1, 2]))]
        if rng.random() < 0.5:
            parts.insert(rng.randint(0, len(parts)), self.tag("methods", body=self.many(
                0, 2, lambda: self.tag("method", [("name", "m<T>"), ("signature", "()V")], self.lines()))))
        return self.tag("class", [("name", "K"), ("filename", filename), ("line-rate", "0.5")], "".join(parts))

    def package(self):
        rng = self.rng
        return self.tag("package", [("name", "p")], self.many(
            0 if rng.random() < 0.1 else 1, 2, lambda: self.tag("classes", body=self.many(rng.randint(0, 1), 3, self.klass))))

    def report(self):
        rng = self.rng
        body = self.many(1, 2, lambda: self.tag("packages", body=self.many(rng.randint(0, 1), 3, self.package)))
        if rng.random() < 0.6:
            body = self.tag("sources", body=self.many(0, 3, lambda: self.tag("source", body="/src"))) + body
        spaces = [("xmlns:c", "urn:c")] if self.prefix else rng.choice([[], [], [("xmlns", "urn:c")]])
        draft = self.tag("coverage", spaces, body)
        attrs = list(spaces)
        try:
            files = oracle(draft.encode("utf-8"))[0]
            covered, total = (sum(pair[i] for pair in files.values()) for i in (0, 1))
            exact = covered / total
            for name, actual in (("lines-valid", total), ("lines-covered", covered)):
                attrs.append((name, str(actual + rng.choice([0, 0, 0, 0, 1, 100]))))
            attrs.append(("line-rate", rng.choice([repr(exact), "%.4f" % exact, "%.2f" % exact, "%.6E" % exact, "1",
                                                   "0", "NaN", "-0.5", "", "1e99", "50%"]).replace("E+", "E")))
            attrs = [a for a in attrs if a in spaces or rng.random() < 0.7]
        except Rejected:
            pass
        text = self.tag("coverage", attrs, body)
        prolog = ""
        if rng.random() < 0.3:
            prolog += rng.choice(DOCTYPES if rng.random() < 0.8 else BAD_DOCTYPES)
            if rng.random() < 0.15:  # expat drops these silently in attributes
                text = re.sub("p[yst]", lambda m: m.group() + rng.choice(["&x;", "&amp;"]), text, count=1)
        if rng.random() < 0.1:
            prolog = rng.choice(["<!-- <!DOCTYPE x []> -->", "<?p q?>"]) + prolog + "<!-- after -->"
        if rng.random() < 0.08:
            at = rng.choice([m.start() for m in re.finditer("[<>\"']", text)]) + rng.randint(0, 1)
            text = text[:at] + rng.choice(TRICKS) + text[at:]
        return encode(rng, prolog + text)


def encode(rng, text):
    pick = rng.randrange(30)
    if pick < 12:
        declared, codec, mark = rng.choice(["", "utf-8", "UTF-8"]), "utf-8", rng.choice([b"", b"", b"\xef\xbb\xbf"])
    elif pick < 18:
        codec, mark, declared = rng.choice([("utf-16-le", b"\xff\xfe", "UTF-16"), ("utf-16-be", b"\xfe\xff", "utf-16"),
                                            ("utf-16-le", b"", "utf-16le"), ("utf-16-be", b"", "UTF-16BE")])
    elif pick < 29:
        declared, codec = rng.choice([("ISO-8859-1", "latin-1"), ("windows-1252", "cp1252"), ("US-ASCII", "ascii")])
        mark = b""
    else:
        declared = rng.choice(["utf-7", "rot13", "nope", "zlib_codec", "idna", "cp037", "utf-16", "utf-8", "us-ascii"])
        codec, mark = rng.choice(["latin-1", "utf-8"]), b""
    if declared or rng.random() < 0.3:
        extra = " encoding='%s'" % declared if declared else ""
        text = f"<?xml version='1.0'{extra}?>{text}"
    return mark + text.encode(codec, "xmlcharrefreplace" if codec in ("latin-1", "cp1252", "ascii") else "replace")


def mutate(rng, data):
    for _ in range(rng.choice([1, 1, 2, 4])):
        at, size = rng.randrange(len(data) + 1), rng.choice([1, 2, 8, 60])
        kind = rng.randrange(6)
        if kind == 0:
            data = data[:at]
        elif kind == 1:
            data = data[:at] + bytes(rng.randrange(256) for _ in range(rng.choice([1, 2]))) + data[at + 1:]
        elif kind == 2:
            data = data[:at] + data[at + size:]
        elif kind == 3:
            data = data[:at] + data[at:at + size] + data[at:]
        elif kind == 4:
            data = data[:at] + rng.choice(TRICKS).encode("utf-8") + data[at:]
        else:  # swap digits or letters without breaking the markup
            spots = [m.start() for m in re.finditer(rb"[0-9a-z]", data)]
            if spots:
                at = rng.choice(spots)
                data = data[:at] + rng.choice([b"0", b"5", b"s", b"-"]) + data[at + 1:]
        if not data:
            break
    return data


def make_case(seed):
    rng = random.Random(f"cobertura:{SEED}:{seed}")
    data = Generator(rng).report()
    return mutate(rng, data) if rng.random() < 0.3 else data


# --- Comparison -----------------------------------------------------------

_watching = []  # non-empty only while cobertura.py runs
_touched = []

def noted_names(notes, covered, total):
    """Name each note, keeping the whole text when its figures are wrong."""
    figures = {"lines-valid": total, "lines-covered": covered, "line-rate": f"{covered}/{total}"}
    names = set()
    for note in notes:
        summary = re.match(r"(lines-valid|lines-covered|line-rate)=.* disagrees with line records \((.*?)\)", note, re.S)
        if summary and summary.group(2) == str(figures[summary.group(1)]):
            names.add(summary.group(1))
        else:
            names.add("sources" if "<source> roots" in note else note)
    return names


def difference(data):
    """Return (accepted, None) or (accepted, description of the mismatch)."""
    try:
        expected, reason = oracle(data), None
    except Rejected as exc:
        expected, reason = None, str(exc)
    started = time.process_time()
    _watching.append(True)
    try:
        profile = cobertura.parse_cobertura(data)
    except ValueError as exc:
        if type(exc) is not ValueError or not str(exc).startswith("Cobertura XML: "):
            return False, f"unexpected error type or text: {exc!r}"
        return False, None if expected is None else f"rejected ({exc}), oracle accepts {expected}"
    except Exception as exc:  # anything else breaks the documented contract
        return False, f"raised {exc!r}"
    finally:
        _watching.pop()
    elapsed = time.process_time() - started
    if elapsed > SLOWEST:
        return True, f"took {elapsed:.1f}s"
    covered, total = (sum(pair[i] for pair in profile.files.values()) for i in (0, 1))
    actual = profile.files, profile.branch_data_present, noted_names(profile.notes, covered, total)
    if expected is None:
        return True, f"accepted {actual}, oracle rejects ({reason})"
    return True, None if actual == expected else f"got {actual}, oracle {expected}"




def _audit(event, _args):
    if _watching and (event == "open" or event.startswith(("socket.", "subprocess.", "os.", "urllib."))):
        _touched.append(event)


class CoberturaFuzz(unittest.TestCase):
    def test_oracle_by_hand(self):
        data = (b"<coverage lines-valid='9' line-rate='0.6667'><packages><package><classes>"
                b"<class filename='a'><methods><method><lines><line number='1' hits='1'/><line number='5' hits='1'/>"
                b"</lines></method></methods><lines><line number='1' hits='0'/><line number='2' hits='0'/></lines>"
                b"</class><class filename='a'><methods><method><lines><line number='3' hits='2'/></lines></method>"
                b"</methods></class></classes></package></packages></coverage>")
        self.assertEqual(oracle(data), ({"a": (2, 3)}, False, {"lines-valid"}))
        self.assertEqual(difference(data), (True, None))

    def test_differential(self):
        sys.addaudithook(_audit)
        accepted, failures = 0, []
        for seed in range(CASES):
            data = make_case(seed)
            ok, problem = difference(data)
            accepted += ok
            if problem:
                failures.append((len(data), seed, problem, data[:1500]))
        failures.sort()
        self.assertFalse(failures, f"{len(failures)} of {CASES} cases differ; smallest: {failures[:3]}")
        self.assertEqual(_touched, [])
        # Guard against a generator that only ever produces rejected input, or none.
        self.assertGreater(accepted, CASES * 0.4)
        self.assertLess(accepted, CASES * 0.8)

    def test_every_truncation_is_rejected(self):
        data = make_case(next(s for s in range(CASES) if difference(make_case(s))[0])).rstrip()
        for size in range(len(data) - 1):
            with self.assertRaises(ValueError):
                cobertura.parse_cobertura(data[:size])


if __name__ == "__main__":
    unittest.main()
