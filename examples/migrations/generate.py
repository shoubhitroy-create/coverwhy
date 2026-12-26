"""Produce deterministic synthetic inventories from explicit SQL bytes.

No SQL is executed. No migration directory is scanned. The optional lint
example is synthetic, in the source-verified Squawk JSON format.
"""
import hashlib
import json
from pathlib import Path


def row(name, value, sequence, applied=False):
    checksum = hashlib.sha256(value).hexdigest()
    result = dict(id=name, path=f"migrations/{name}.sql", sha256=checksum, sequence=sequence)
    if applied:
        result.update(applied=True, applied_sha256=checksum)
    return result


def main():
    policy = dict(kind="integer", contiguous=True, first=1, append_only=True)
    before = [
        row("001", b"CREATE TABLE example (id integer);\n", 1, applied=True),
        row("002", b"ALTER TABLE example ADD COLUMN note text;\n", 2, applied=True),
    ]
    after = [
        row("001", b"CREATE TABLE example (id bigint);\n", 1),
        row("004", b"ALTER TABLE example ADD COLUMN note text;\n", 2),
        row("005", b"ALTER TABLE example DROP COLUMN note;\n", 4),
    ]
    lint = [dict(file="migrations/005.sql", line=0, column=0, line_end=0, column_end=10,
                 level="Warning", rule_name="ban-drop-column", message="Synthetic demonstration only",
                 note=None, help=None)]
    directory = Path(__file__).resolve().parent
    for name, payload in (
        ("base.json", dict(schema_version=1, complete=True, order=policy, migrations=before)),
        ("candidate.json", dict(schema_version=1, complete=True, order=policy, migrations=after)),
        ("squawk-example.json", lint),
    ):
        (directory / name).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
