"""Generate synthetic PostgreSQL wrappers and native in-memory SQLite evidence.

Only the supplied synthetic fixtures are executed against an in-memory SQLite
connection. No user databases, SQL files, server or network is accessed.
"""
import json
from pathlib import Path
import sqlite3


def plan(kind, cost, rows, time, reads):
    return dict(schema_version=1, producer="postgresql", query_id="synthetic-example",
                scope_id="synthetic-scope", capture="analyze", complete=True,
                explain=[{"Plan": {"Node Type": kind, "Relation Name": "example",
                                   "Startup Cost": 0, "Total Cost": cost, "Plan Rows": 10, "Plan Width": 8,
                                   "Actual Rows": rows, "Actual Loops": 1, "Actual Startup Time": 0,
                                   "Actual Total Time": time, "Shared Read Blocks": reads,
                                   "Shared Hit Blocks": 4},
                          "Planning Time": 0.1, "Execution Time": time + 0.2}])


def inventory(statements):
    conn = sqlite3.connect(":memory:")
    try:
        conn.row_factory = sqlite3.Row
        conn.executescript(statements)
        tables = []
        for name in ("parent", "items"):
            columns = [dict(row) for row in conn.execute("SELECT * FROM pragma_table_xinfo(?)", (name,))]
            indexes = [dict(row) for row in conn.execute("SELECT * FROM pragma_index_list(?)", (name,))]
            details = {idx["name"]: [dict(row) for row in conn.execute(
                "SELECT * FROM pragma_index_xinfo(?)", (idx["name"],))] for idx in indexes}
            foreign = [dict(row) for row in conn.execute("SELECT * FROM pragma_foreign_key_list(?)", (name,))]
            tables.append(dict(schema="main", name=name, table_xinfo=columns, index_list=indexes,
                               index_xinfo=details, foreign_key_list=foreign))
        return dict(schema_version=1, producer="sqlite-pragma-v1", scope_id="synthetic-db",
                    complete=True, tables=tables)
    finally:
        conn.close()


def main():
    base = inventory("""
        CREATE TABLE parent(id INTEGER PRIMARY KEY);
        CREATE TABLE items(id INTEGER PRIMARY KEY, tag TEXT, parent_id INTEGER REFERENCES parent(id));
        CREATE INDEX idx_items_tag ON items(tag);
    """)
    head = inventory("""
        CREATE TABLE parent(id INTEGER PRIMARY KEY);
        CREATE TABLE items(id INTEGER PRIMARY KEY, tag TEXT NOT NULL, parent_id INTEGER REFERENCES parent(id) ON DELETE CASCADE,
                           title TEXT);
        CREATE UNIQUE INDEX idx_items_tag ON items(tag);
    """)
    directory = Path(__file__).resolve().parent
    for name, value in (
        ("plan-base.json", plan("Index Scan", 10, 11, 1, 2)),
        ("plan-candidate.json", plan("Seq Scan", 100, 100, 3, 20)),
        ("schema-base.json", base),
        ("schema-candidate.json", head),
    ):
        (directory / name).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
