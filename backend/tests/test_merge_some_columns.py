"""A merge whose input has only some of the table's columns (2026-12-25).

The Database destination's merge deleted the rows with the same keys and
inserted the new ones, so every column the input did not have went back to its
default or to empty, and the run reported success. Those columns now keep their
values.

SQLite always runs. The other databases run when REVOLUZEN_FLOW_TEST_DBS holds a
JSON object of ``{"mysql": {connection settings}, "mssql": {...}, "postgresql": {...}}``.
"""

import json
import os
import sqlite3
import uuid

import duckdb
import pytest

from revoluzen_flow.nodes import db_source
from revoluzen_flow.nodes.activities import DbSinkNode
from revoluzen_flow.nodes.base import ExecutionContext
from revoluzen_flow.nodes.flow_control import CopyDataNode
from revoluzen_flow.nodes.sinks import WarehouseSinkNode

DBS = json.loads(os.environ.get("REVOLUZEN_FLOW_TEST_DBS") or "{}")


class _Database:
    def __init__(self, engine, tmp_path):
        self.engine, self.table = engine, f"some_{uuid.uuid4().hex[:10]}"
        self.config = ({"file_path": str(tmp_path / "t.db")} if engine == "sqlite"
                       else {**DBS[engine], "trust_server_certificate": "yes"})

    def sql(self, *statements):
        conn = (sqlite3.connect(self.config["file_path"]) if self.engine == "sqlite"
                else WarehouseSinkNode._connect(self.engine, self.config))
        try:
            cur, rows = conn.cursor(), []
            for statement in statements:
                cur.execute(statement.replace("{t}", self.table))
                rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
            conn.commit()
            return rows
        finally:
            conn.close()

    def merge(self, query, keys=("id",), mode="merge"):
        ctx = ExecutionContext(duckdb.connect())
        ctx.set_result("a", ctx.conn.sql(query))
        DbSinkNode({"_input_step_ids": ["a"], "connection_id": "c", "table": self.table,
                    "mode": mode, "merge_on": list(keys)}).execute(ctx)

    def copied(self, query, staging, keys=("id",)):
        """The same merge by Copy Data."""
        ctx = ExecutionContext(duckdb.connect())
        CopyDataNode({"sink_table": self.table, "write_behavior": "merge", "key_columns": list(keys),
                      "enable_staging": staging})._write_to_sink(ctx, ctx.conn.sql(query), "c")

    def rows(self, columns="id, a, b", order="1, 2"):
        return self.sql(f"SELECT {columns} FROM {{t}} ORDER BY {order}")


@pytest.fixture
def db(request, tmp_path, monkeypatch):
    if request.param != "sqlite" and request.param not in DBS:
        pytest.skip(f"no {request.param} server given")
    database = _Database(request.param, tmp_path)
    monkeypatch.setattr(db_source, "_get_connection_config",
                        lambda *a, **k: (dict(database.config), database.engine))
    yield database
    database.sql("DROP TABLE IF EXISTS {t}")


every = pytest.mark.parametrize("db", ["sqlite", "postgresql", "mysql", "mssql"], indirect=True)
staging = pytest.mark.parametrize("db", ["postgresql", "mssql"], indirect=True)

# No unique index: a merge must not need one.
PLAIN = "CREATE TABLE {t} (id INT, a VARCHAR(20), b VARCHAR(20) DEFAULT 'new')"
KEYED = PLAIN.replace("id INT", "id INT NOT NULL PRIMARY KEY")
STRICT = "CREATE TABLE {t} (id INT, a VARCHAR(20), b VARCHAR(20) DEFAULT 'new', must INT NOT NULL)"


def _values(*rows, columns="id, a"):
    return f"SELECT * FROM (VALUES {', '.join(rows)}) t({columns})"


@every
def test_columns_the_input_does_not_have_keep_their_values(db):
    db.sql(PLAIN, "INSERT INTO {t} VALUES (1, 'one', 'open')", "INSERT INTO {t} VALUES (2, 'two', 'closed')")
    db.merge(_values("(1, 'ONE')", "(3, 'three')"))
    assert db.rows() == [(1, "ONE", "open"), (2, "two", "closed"), (3, "three", "new")]


@every
def test_copy_data_without_staging(db):
    db.sql(PLAIN, "INSERT INTO {t} VALUES (1, 'one', 'open')")
    db.copied(_values("(1, 'ONE')", "(3, 'three')"), staging=False)
    assert db.rows() == [(1, "ONE", "open"), (3, "three", "new")]


@every
def test_a_required_column_the_input_does_not_have(db):
    db.sql(STRICT, "INSERT INTO {t} VALUES (1, 'one', 'open', 7)")
    db.merge(_values("(1, 'ONE')"))
    assert db.rows("id, a, b, must") == [(1, "ONE", "open", 7)]
    with pytest.raises(Exception):
        db.merge(_values("(1, 'again')", "(2, 'two')"))
    assert db.rows("id, a, b, must") == [(1, "ONE", "open", 7)], "a new row needs it, and a failed load writes nothing"


@every
def test_the_same_load_again_changes_nothing(db):
    # MySQL reports 0 updated rows when the values are already there.
    db.sql(PLAIN, "INSERT INTO {t} VALUES (1, 'one', 'open')")
    for _ in range(2):
        db.merge(_values("(1, 'one')", "(2, NULL)"))
    assert db.rows() == [(1, "one", "open"), (2, None, "new")]


@every
def test_only_the_keys_adds_the_rows_that_are_missing(db):
    db.sql(PLAIN, "INSERT INTO {t} VALUES (1, 'one', 'open')")
    db.merge(_values("(1)", "(2)", columns="id"))
    assert db.rows() == [(1, "one", "open"), (2, None, "new")]


@every
def test_several_keys_and_more_rows_than_one_look_up(db):
    db.sql("CREATE TABLE {t} (id INT, line INT, a VARCHAR(20), b VARCHAR(20) DEFAULT 'new')",
           "INSERT INTO {t} VALUES " + ", ".join(f"({i}, {i % 3}, 'old', 'b{i}')" for i in range(0, 900, 2)))
    db.merge("SELECT i::INT AS id, (i % 3)::INT AS line, 'a' || i AS a FROM range(900) r(i)", ["line", "id"])
    assert db.rows("id, line, a, b") == [
        (i, i % 3, f"a{i}", "new" if i % 2 else f"b{i}") for i in range(900)]


@every
def test_a_key_is_compared_by_the_database(db):
    # A look-up that compared in Python would miss the row and add it again.
    db.sql("CREATE TABLE {t} (id DECIMAL(9,2), code VARCHAR(9), a VARCHAR(20), b VARCHAR(20) DEFAULT 'new')",
           "INSERT INTO {t} VALUES (1.50, 'x', 'one', 'open')")
    code = "X" if db.engine in ("mysql", "mssql") else "x"  # which ignore case unless told otherwise
    db.merge(f"SELECT 1.5::DOUBLE AS id, '{code}' AS code, 'ONE' AS a", ["id", "code"])
    assert db.rows("a, b") == [("ONE", "open")]


@pytest.mark.parametrize("db, kind", [
    ("sqlite", "TEXT"), ("postgresql", "TIMESTAMP(3)"), ("postgresql", "TIMESTAMPTZ"), ("mysql", "DATETIME(3)"),
    ("mssql", "DATETIME"), ("mssql", "DATETIME2(3)")], indirect=["db"])
def test_a_key_that_is_a_date_with_a_time(db, kind):
    db.sql(f"CREATE TABLE {{t}} (id {kind}, a VARCHAR(20), b VARCHAR(20) DEFAULT 'new')")
    seen = "TIMESTAMP '2026-11-04 01:02:03.123' AS id"
    db.merge(f"SELECT {seen}, 'one' AS a, 'open' AS b")
    db.merge(f"SELECT {seen}, 'ONE' AS a")
    assert db.rows("a, b") == [("ONE", "open")]


@every
def test_empty_and_repeated_keys_are_still_refused(db):
    db.sql(PLAIN, "INSERT INTO {t} VALUES (1, 'one', 'open')")
    with pytest.raises(ValueError, match="empty merge key"):
        db.merge(_values("(1, 'x')", "(NULL, 'y')"))
    with pytest.raises(ValueError, match="not unique"):
        db.merge(_values("(1, 'x')", "(1, 'y')"))
    assert db.rows() == [(1, "one", "open")]


@every
def test_with_every_column_the_row_is_still_replaced(db):
    db.sql(PLAIN, "INSERT INTO {t} VALUES (1, 'one', 'open')", "INSERT INTO {t} VALUES (1, 'twin', 'open')")
    db.merge(_values("(1, 'ONE', NULL)", columns="id, a, b"))
    assert db.rows() == [(1, "ONE", None)]


@pytest.mark.parametrize("columns, expected", [
    ("id, a", [(1, "ONE", "open"), (2, "two", "new")]), ("id", [(1, "one", "open"), (2, None, "new")])])
def test_a_merge_inside_the_run(columns, expected):
    # This one failed: it inserted by position, and the table has more columns.
    ctx = ExecutionContext(duckdb.connect())
    ctx.conn.execute("CREATE TABLE t (id INT, a VARCHAR, b VARCHAR DEFAULT 'new')")
    ctx.conn.execute("INSERT INTO t VALUES (1, 'one', 'open')")
    ctx.set_result("a", ctx.conn.sql(f"SELECT {columns} FROM (VALUES (1, 'ONE'), (2, 'two')) t(id, a)"))
    DbSinkNode({"_input_step_ids": ["a"], "table": "t", "mode": "merge", "merge_on": ["id"]}).execute(ctx)
    assert ctx.conn.execute("SELECT * FROM t ORDER BY id").fetchall() == expected


# ── The same merge through a staging table (Copy Data with staging) ─────────

@staging
def test_staging_keeps_the_other_columns_too(db):
    db.sql(KEYED, "INSERT INTO {t} VALUES (1, 'one', 'open')")
    db.copied(_values("(1, 'ONE')", "(2, 'two')"), staging=True)
    assert db.rows() == [(1, "ONE", "open"), (2, "two", "new")]


@staging
def test_staging_with_a_required_column_the_input_does_not_have(db):
    # The staging table copied every column of the table, NOT NULL included.
    db.sql(STRICT.replace("id INT", "id INT NOT NULL PRIMARY KEY"), "INSERT INTO {t} VALUES (1, 'one', 'open', 7)")
    db.copied(_values("(1, 'ONE')"), staging=True)
    assert db.rows("id, a, b, must") == [(1, "ONE", "open", 7)]


@staging
def test_staging_with_only_the_keys(db):
    db.sql(KEYED, "INSERT INTO {t} VALUES (1, 'one', 'open')")
    db.copied(_values("(1)", "(2)", columns="id"), staging=True)
    assert db.rows() == [(1, "one", "open"), (2, None, "new")]


postgresql = pytest.mark.parametrize("db", ["postgresql"], indirect=True)


@postgresql
def test_staging_refuses_a_new_row_without_a_required_value(db):
    db.sql(STRICT.replace("id INT", "id INT PRIMARY KEY"), "INSERT INTO {t} VALUES (1, 'one', 'open', 7)")
    with pytest.raises(Exception, match="must"):
        db.copied(_values("(1, 'ONE')", "(2, 'two')"), staging=True)
    assert db.rows("id, a, b, must") == [(1, "one", "open", 7)], "a failed load writes nothing"


@postgresql
def test_staging_with_only_the_keys_and_a_required_column(db):
    db.sql(STRICT.replace("id INT", "id INT PRIMARY KEY"), "INSERT INTO {t} VALUES (1, 'one', 'open', 7)")
    db.copied(_values("(1)", columns="id"), staging=True)
    assert db.rows("id, a, b, must") == [(1, "one", "open", 7)]


@postgresql
@pytest.mark.parametrize("kind, held, sent", [
    ("VARCHAR(20)", "'15'", "15"), ("BIGINT", "15", "'15'"), ("INT", "2", "1.6::DOUBLE"),
    ("NUMERIC(9,2)", "1.50", "1.499::DOUBLE"), ("DATE", "'2026-11-04'", "TIMESTAMP '2026-11-04 10:00:00'"),
    ("TIMESTAMP(3)", "'2026-11-04 01:02:03.123'", "TIMESTAMP '2026-11-04 01:02:03.123400'"),
    ("UUID", "'6f1c1f0e-0000-4000-8000-000000000001'", "'6F1C1F0E-0000-4000-8000-000000000001'"),
    ("CHAR(5)", "'ab'", "'ab'")])
def test_staging_finds_a_key_of_another_type(db, kind, held, sent):
    # The input's key becomes the table's type first, as in an INSERT, and is then compared.
    db.sql(STRICT.replace("id INT", f"id {kind} PRIMARY KEY"), f"INSERT INTO {{t}} VALUES ({held}, 'one', 'open', 7)")
    db.copied(f"SELECT {sent} AS id, 'ONE' AS a", staging=True)
    assert db.rows("a, b, must") == [("ONE", "open", 7)]


@postgresql
def test_staging_refuses_keys_that_become_the_same(db):
    db.sql(PLAIN.replace("id INT", "id NUMERIC(9,2) PRIMARY KEY"), "INSERT INTO {t} VALUES (1.50, 'one', 'open')")
    with pytest.raises(Exception, match="not unique|second time"):
        db.copied(_values("(1.501::DOUBLE, 'x')", "(1.502::DOUBLE, 'y')"), staging=True)
    assert db.rows("a, b") == [("one", "open")]


@postgresql
def test_staging_still_needs_a_unique_index(db):
    db.sql(PLAIN, "INSERT INTO {t} VALUES (1, 'one', 'open')")
    with pytest.raises(Exception, match="ON CONFLICT"):
        db.copied(_values("(1, 'ONE')"), staging=True)
    assert db.rows() == [(1, "one", "open")]
