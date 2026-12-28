"""The columns Flow makes in a database hold the values it writes, run after run.

Until 2026-12-23:

* a date without a time zone could not be written to a new SQL Server table,
  whose TIMESTAMP is a row version and not a date;
* the Warehouse destination's second append failed on any column that is not
  text, because it took every existing column for text;
* MySQL columns were made without fractions of a second, so a Merge on such a
  column never found its row and added it again on every run. Existing columns
  that round or cut a key did the same on SQL Server and PostgreSQL;
* a merge through a staging table (the Warehouse destination, Copy Data with
  staging) could fill only text columns in PostgreSQL, and in SQL Server it
  failed on a date that came as text;
* Copy Data made every column of a new table text, and with staging it stopped
  when the table did not exist yet, or kept the old rows of a SQL Server table it
  had to recreate.

The database tests need servers and are skipped without them::

    REVOLUZEN_FLOW_TEST_PG=postgresql://postgres:flowtest@127.0.0.1:55432/flowtest
    REVOLUZEN_FLOW_TEST_MYSQL=mysql://root:flowtest@127.0.0.1:53306/flowtest
    REVOLUZEN_FLOW_TEST_MSSQL=mssql://sa:FlowTest!2026x@127.0.0.1:51433/master
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import uuid
from decimal import Decimal
from urllib.parse import unquote, urlparse

import duckdb
import pytest

from revoluzen_flow.connectors.jdbc import _basic_insert
from revoluzen_flow.intelligence.schema_policy import SchemaDriftError
from revoluzen_flow.nodes import db_source
from revoluzen_flow.nodes.activities import DbSinkNode, _rows_with_fitting_keys
from revoluzen_flow.nodes.base import ExecutionContext
from revoluzen_flow.nodes.flow_control import CopyDataNode
from revoluzen_flow.nodes.sinks import WarehouseSinkNode, _cuts_values

SERVERS = {
    "postgresql": os.environ.get("REVOLUZEN_FLOW_TEST_PG", ""),
    "mysql": os.environ.get("REVOLUZEN_FLOW_TEST_MYSQL", ""),
    "mssql": os.environ.get("REVOLUZEN_FLOW_TEST_MSSQL", ""),
}
SCHEMA = {"postgresql": "public", "mssql": "dbo", "mysql": "", "sqlite": ""}
SEEN = dt.datetime(2026, 11, 4, 1, 2, 3, 654321)
ROW = f"SELECT 1 AS id, TIMESTAMP '{SEEN}' AS seen, TIME '10:11:12.654321' AS tod, 'a' AS note"
APPENDED = f"SELECT 1 AS id, TIMESTAMP '{SEEN}' AS seen, 'a' AS note"


class _Database:
    def __init__(self, engine, tmp_path):
        self.engine, self.table = engine, f"coltypes_{uuid.uuid4().hex[:10]}"
        if engine == "sqlite":
            self.config = {"database": str(tmp_path / "out.db")}
            sqlite3.connect(self.config["database"]).close()
        else:
            u = urlparse(SERVERS[engine])
            self.config = {"host": u.hostname, "port": u.port, "database": u.path.lstrip("/"),
                           "user": unquote(u.username or ""), "password": unquote(u.password or ""),
                           "trust_server_certificate": "yes"}

    def sql(self, statement):
        conn = WarehouseSinkNode._connect(self.engine, self.config)
        try:
            cur = conn.cursor()
            cur.execute(statement)
            rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
            conn.commit()
            return rows
        finally:
            conn.close()

    def write(self, node, query, **params):
        ctx = ExecutionContext(conn=duckdb.connect(), full_run=True)
        ctx.set_result("a", ctx.conn.sql(query))
        node({"_input_step_ids": ["a"], "connection_id": "c", "table": self.table, **params}).execute(ctx)

    def append(self, query, **params):
        self.write(WarehouseSinkNode, query, mode="append", schema=SCHEMA[self.engine], **params)

    def merge(self, query, key, **params):
        self.write(DbSinkNode, query, **{"mode": "merge", "merge_on": [key], **params})

    def staged(self, writer, query, key):
        """A merge through a staging table."""
        if writer == "warehouse":
            self.write(WarehouseSinkNode, query, mode="merge", schema=SCHEMA[self.engine], primary_keys=key)
            return
        ctx = ExecutionContext(conn=duckdb.connect(), full_run=True)
        table = f"dbo.{self.table}" if self.engine == "mssql" else self.table
        CopyDataNode({"sink_table": table, "write_behavior": "merge", "key_columns": [key],
                      "enable_staging": True})._write_to_sink(ctx, ctx.conn.sql(query), "c")

    def rows(self, columns="*"):
        return self.sql(f"SELECT {columns} FROM {self.table} ORDER BY 1")


@pytest.fixture
def db(request, tmp_path, monkeypatch):
    database = _Database(request.param, tmp_path)
    monkeypatch.setattr(db_source, "_get_connection_config",
                        lambda *a, **k: (dict(database.config), database.engine))
    yield database
    database.sql(f"DROP TABLE IF EXISTS {database.table}")


def _on(*engines):
    return pytest.mark.parametrize("db", [
        e if e == "sqlite" else pytest.param(e, marks=[
            pytest.mark.external,
            pytest.mark.skipif(not SERVERS[e], reason=f"set the URL of a {e} server")])
        for e in engines], indirect=True)


# ── New columns ─────────────────────────────────────────────────────

@pytest.mark.parametrize("node", [DbSinkNode, WarehouseSinkNode])
@pytest.mark.parametrize("given, engine, made", [
    ("TIMESTAMP", "mssql", "DATETIME2"),
    ("TIMESTAMP WITH TIME ZONE", "mssql", "DATETIMEOFFSET"),
    ("TIMESTAMP", "mysql", "DATETIME(6)"),
    ("TIMESTAMP WITH TIME ZONE", "mysql", "DATETIME(6)"),
    ("TIME", "mysql", "TIME(6)"),
    ("TIMESTAMP", "postgresql", "TIMESTAMP"),
    ("DECIMAL(38,2)", "mssql", "DECIMAL(38,2)"),
    ("DECIMAL(38,2)", "mysql", "DECIMAL(38,2)"),
])
def test_the_column_a_new_table_gets(node, given, engine, made):
    assert node._map_type(given, engine) == made


@_on("mysql", "mssql", "postgresql")
@pytest.mark.parametrize("mode", ["create", "append", "merge"])
def test_a_date_without_a_time_zone_keeps_its_fraction_in_a_new_table(db, mode):
    for _ in range(2):
        db.write(DbSinkNode, ROW, mode=mode, merge_on=["id"])
    rows = db.rows("id, seen, tod")
    assert len(rows) == (2 if mode == "append" else 1)
    for _id, seen, tod in rows:
        assert seen == SEEN
        assert str(tod) == "10:11:12.654321"


@_on("mysql", "mssql", "postgresql")
def test_a_date_after_2038_without_a_time_zone_is_written(db):
    for _ in range(2):
        db.merge("SELECT 1 AS id, TIMESTAMP '9999-12-31 23:59:59' AS ends", "ends")
    assert db.rows() == [(1, dt.datetime(9999, 12, 31, 23, 59, 59))]


# ── The Warehouse destination's next append ─────────────────────────

@_on("sqlite", "mysql", "mssql", "postgresql")
def test_the_warehouse_destination_appends_again_and_adds_a_column(db):
    price = "2.25::DECIMAL(3,2)"
    query = APPENDED + f", 1.5::DOUBLE AS amount, {price} AS price, true AS ok, DATE '2026-11-04' AS day"
    for _ in range(3):
        db.append(query)
    # A wider price than the first batch had, and a column the table lacks.
    db.append(query.replace(price, price.replace("2.25", "12345.75").replace("(3,2)", "(7,2)")) + ", 7 AS extra")
    rows = db.rows("price, extra, amount")
    assert [(Decimal(str(p)), e, a) for p, e, a in rows] == [
        (Decimal("2.25"), None, 1.5)] * 3 + [(Decimal("12345.75"), 7, 1.5)]


@_on("mssql", "postgresql")
def test_text_still_goes_into_a_typed_column(db):
    """The database reads the text itself, as it always did."""
    db.sql(f"CREATE TABLE {db.table} (id int, day date)")
    db.append("SELECT '1' AS id, '2026-11-04' AS day")
    assert [(i, str(d)) for i, d in db.rows()] == [(1, "2026-11-04")]


@_on("mssql", "postgresql")
@pytest.mark.parametrize("column, value", [
    ("int", "1.7::DOUBLE"), ("decimal(10,2)", "1.239::DECIMAL(10,3)"), ("date", f"TIMESTAMP '{SEEN}'")])
def test_an_append_that_would_cut_values_is_refused(db, column, value):
    """The database rounds or cuts these without an error."""
    db.sql(f"CREATE TABLE {db.table} (v {column})")
    with pytest.raises(SchemaDriftError, match=r"\bv: "):
        db.append(f"SELECT {value} AS v")
    assert db.rows() == []
    db.append(f"SELECT {value} AS v", schema_policy="allow_all_with_warning")
    assert len(db.rows()) == 1


@_on("sqlite", "mssql", "postgresql")
def test_a_missing_column_is_still_refused_and_strict_refuses_a_new_one(db):
    db.append(APPENDED)
    with pytest.raises(SchemaDriftError, match="-note"):
        db.append("SELECT 2 AS id")
    with pytest.raises(SchemaDriftError, match="extra"):
        db.append(APPENDED + ", 7 AS extra", schema_policy="strict")
    db.append(APPENDED, schema_policy="strict")
    assert len(db.rows("id")) == 2


@pytest.mark.parametrize("engine, held, given, cut", [
    ("postgresql", "integer", "BIGINT", False),  # too big a number is an error there
    ("postgresql", "integer", "DOUBLE", True),
    ("postgresql", "integer", "DECIMAL(18,0)", False),
    ("postgresql", "numeric", "DECIMAL(18,6)", False),
    ("mssql", "decimal(18,0)", "DECIMAL(18,2)", True),
    ("mssql", "decimal(38,2)", "DECIMAL(18,2)", False),
    ("mssql", "numeric(10,2)", "DOUBLE", False),
    ("mssql", "date", "TIMESTAMP WITH TIME ZONE", True),
    ("mssql", "datetime2", "DATE", False),
    ("postgresql", "uuid", "UUID", False),
    ("sqlite", "INTEGER", "DOUBLE", False),
])
def test_which_columns_cut_values(engine, held, given, cut):
    assert _cuts_values(engine, held, given) is cut


# ── A merge on a column with fractions of a second ──────────────────

@_on("mysql", "mssql", "postgresql")
@pytest.mark.parametrize("key", ["seen", "tod"])
def test_a_merge_keyed_on_a_fraction_of_a_second_finds_its_row(db, key):
    for note in ("a", "b", "c"):
        db.merge(ROW.replace("'a'", f"'{note}'"), key)
    assert db.rows("id, note") == [(1, "c")]


def _kinds(**engines):
    return pytest.mark.parametrize("db, kind", [
        pytest.param(e, kind, marks=[
            pytest.mark.external,
            pytest.mark.skipif(not SERVERS[e], reason=f"set the URL of a {e} server")])
        for e, kinds in engines.items() for kind in kinds], indirect=["db"])


def _keyed(value, note, mode):
    return f"SELECT 1 AS id, {value} AS seen, '{note}' AS note" + (
        ", 'insert' AS _op" if mode == "apply_changes" else "")


@_kinds(mysql=["datetime", "timestamp", "datetime(3)"],
        mssql=["datetime", "smalldatetime", "datetime2(0)", "datetime2(3)", "datetimeoffset(0)"],
        postgresql=["timestamp(0)", "timestamp(3)", "timestamptz(0)"])
@pytest.mark.parametrize("zoned", ["", "TZ"])
@pytest.mark.parametrize("mode", ["merge", "apply_changes"])
def test_a_key_an_existing_column_would_round_is_refused(db, kind, zoned, mode):
    db.sql(f"CREATE TABLE {db.table} (id int, seen {kind} NULL, note varchar(9))")
    fraction, whole = (f"TIMESTAMP{zoned} '2026-11-04 01:02:{s}'" for s in ("03.654321", "00"))
    with pytest.raises(ValueError, match="'seen' is .*Change the column to"):
        db.merge(_keyed(fraction, "a", mode), "seen", mode=mode)
    assert db.rows() == []
    # A whole minute fits, and so does any fraction in a column that is not a key.
    for note in ("a", "b"):
        db.merge(_keyed(whole, note, mode), "seen", mode=mode)
    db.merge(_keyed(fraction, "c", mode), "id", mode=mode)
    assert db.rows("id, note") == [(1, "c")]


@_kinds(mysql=["datetime(3)"], mssql=["datetime2(3)", "datetime"], postgresql=["timestamp(3)"])
@pytest.mark.parametrize("zoned", ["", "TZ"])
@pytest.mark.parametrize("mode", ["merge", "apply_changes"])
def test_a_fraction_the_column_holds_finds_its_row(db, kind, zoned, mode):
    """SQL Server's DATETIME holds .003 and .007, and compares them as 1/300 of a second."""
    db.sql(f"CREATE TABLE {db.table} (id int, seen {kind} NULL, note varchar(9))")
    for note in ("a", "b"):
        for ms in ("003", "007", "010", "997"):
            db.merge(_keyed(f"TIMESTAMP{zoned} '2026-11-04 01:02:03.{ms}'", note, mode), "seen", mode=mode)
    assert [(seen.microsecond, note) for seen, note in db.rows("seen, note")] == [
        (3000, "b"), (7000, "b"), (10000, "b"), (997000, "b")]


@_kinds(mysql=["date"], mssql=["date"], postgresql=["date"])
def test_a_key_with_a_time_does_not_fit_a_date_column(db, kind):
    db.sql(f"CREATE TABLE {db.table} (id int, seen {kind} NULL, note varchar(9))")
    with pytest.raises(ValueError, match="'seen' is DATE in"):
        db.merge(_keyed("TIMESTAMP '2026-11-04 01:02:03'", "a", "merge"), "seen")
    for note in ("a", "b"):
        db.merge(_keyed("TIMESTAMP '2026-11-04 00:00:00'", note, "merge"), "seen")
    assert db.rows("id, note") == [(1, "b")]


@_kinds(postgresql=["date"])
def test_a_date_with_a_time_zone_fits_a_date_column_only_at_midnight(db, kind):
    """Midnight on the PostgreSQL server, which is in UTC here."""
    db.sql(f"CREATE TABLE {db.table} (id int, seen {kind} NULL, note varchar(9))")
    with pytest.raises(ValueError, match="'seen' is DATE in"):
        db.merge(_keyed("TIMESTAMPTZ '2026-11-04 01:02:03+00'", "a", "merge"), "seen")
    for note in ("a", "b"):
        db.merge(_keyed("TIMESTAMPTZ '2026-11-04 00:00:00+00'", note, "merge"), "seen")
    assert db.rows("id, note") == [(1, "b")]


@_kinds(mysql=["time"], mssql=["time(0)"], postgresql=["time(0)"])
def test_a_time_of_day_key_the_column_would_round_is_refused(db, kind):
    db.sql(f"CREATE TABLE {db.table} (id int, seen {kind} NULL, note varchar(9))")
    with pytest.raises(ValueError, match=r"'seen' is TIME(\(0\))? in"):
        db.merge(_keyed("TIME '10:11:12.654321'", "a", "merge"), "seen")
    for note in ("a", "b"):
        db.merge(_keyed("TIME '10:11:12'", note, "merge"), "seen")
    assert db.rows("id, note") == [(1, "b")]


@_on("mssql", "postgresql")
def test_the_key_check_reads_the_table_in_the_steps_schema(db):
    schema = f"s_{db.table}"
    db.sql(f"CREATE SCHEMA {schema}")
    db.sql(f"CREATE TABLE {schema}.{db.table} (seen {'datetime2' if db.engine == 'mssql' else 'timestamp'}(0))")
    try:
        with pytest.raises(ValueError, match="'seen' is"):
            db.merge(f"SELECT TIMESTAMP '{SEEN}' AS seen", "seen", schema=schema)
    finally:
        db.sql(f"DROP TABLE {schema}.{db.table}")
        db.sql(f"DROP SCHEMA {schema}")


class _Columns:
    """A cursor on a table with a DATETIME(3) column ``seen``."""
    def __init__(self):
        self.asked = []

    def execute(self, sql, params):
        self.asked.append(params)

    def fetchall(self):
        return [("Seen", "datetime", 3)]


def test_the_key_check_asks_the_database_only_when_it_has_to():
    def check(parts, columns, rows, keys, engine="mysql"):
        assert _rows_with_fitting_keys(cur, engine, parts, columns, rows, keys) is rows

    cur, milli = _Columns(), SEEN.replace(microsecond=654000)
    check(["t"], ["seen", "note"], [(dt.datetime(2026, 11, 4), "a"), (None, "b"), (dt.date(2026, 11, 4), "c")], ["seen"])
    check(["t"], ["seen", "id"], [(SEEN, 1)], ["id"])
    check(["t"], ["seen"], [(SEEN,)], ["seen"], "sqlite")
    assert cur.asked == []
    check(["shop", "t"], ["seen"], [(milli,)], ["seen"])
    assert cur.asked == [("t", "shop")]
    with pytest.raises(ValueError, match=r"DATETIME\(3\) in MySQL.*Change the column to DATETIME\(6\)"):
        check(["t"], ["seen"], [(milli,), (SEEN,)], ["seen"])


# ── A merge through a staging table ─────────────────────────────────

VALUES = {
    "postgresql": [
        ("int", "7"), ("int", "'7'"), ("numeric(10,2)", "1.25::DECIMAL(10,2)"), ("double precision", "1.5::DOUBLE"),
        ("boolean", "true"), ("bytea", "'ab'::BLOB"), ("uuid", "'0f8fad5b-d9cb-469f-a165-70867728950e'"),
        ("time", "TIME '10:11:12.654321'"), ("varchar(40)", "'a, \"b\"'")],
    "mssql": [("int", "7"), ("numeric(10,2)", "1.25::DECIMAL(10,2)"), ("varchar(40)", "'a, \"b\"'")],
}
DATES = {"postgresql": ["date", "timestamp", "timestamp(0)", "timestamptz", "timestamptz(0)", "varchar(40)"],
         "mssql": ["date", "datetime2", "datetimeoffset", "datetimeoffset(0)", "varchar(40)"]}
for _engine, _kinds_ in DATES.items():
    VALUES[_engine] += [(k, f"'{t}'") for k in _kinds_ for t in (
        f"{SEEN}+00:00", "2026-11-04 20:32:03.654321-05:30", str(SEEN))]
    VALUES[_engine] += [(k, f"TIMESTAMP '{SEEN}'") for k in _kinds_ if k.startswith(("timestamp", "datetime2"))]


@pytest.mark.parametrize("db, kind, value", [
    pytest.param(e, kind, value, marks=[pytest.mark.external, pytest.mark.skipif(
        not SERVERS[e], reason=f"set the URL of a {e} server")])
    for e, cases in VALUES.items() for kind, value in cases], indirect=["db"])
@pytest.mark.parametrize("writer", ["warehouse", "copy"])
def test_a_staged_merge_writes_what_the_database_destination_writes(db, kind, value, writer):
    def query(note):
        return f"SELECT 1 AS id, {value} AS v, '{note}' AS note UNION ALL SELECT 2, NULL, '{note}'"

    stored = "id, CAST(v AS varchar(40)), note"  # pyodbc can't read a DATETIMEOFFSET
    db.sql(f"CREATE TABLE {db.table} (id int NOT NULL PRIMARY KEY, v {kind} NULL, note varchar(9))")
    db.write(DbSinkNode, query("b"), mode="append")
    expected = db.rows(stored)
    db.sql(f"DELETE FROM {db.table}")
    for note in ("a", "b"):
        db.staged(writer, query(note), "id")
    assert db.rows(stored) == expected


@_on("mssql")
@pytest.mark.parametrize("value", [
    f"TIMESTAMP '{SEEN}'", "TIMESTAMP '1950-01-01 00:00:00'", "DATE '2026-07-04'"])
@pytest.mark.parametrize("column", ["datetimeoffset", "datetimeoffset(0)", "datetimeoffset(3)"])
@pytest.mark.parametrize("writer", ["warehouse", "copy"])
def test_a_date_without_a_time_zone_gets_no_offset_of_the_flow_server(db, column, value, writer):
    """The ODBC driver took it to be in the operating system's time zone.
    Seen only where that is not UTC."""
    query = f"SELECT 1 AS id, {value} AS seen, 'a' AS note UNION ALL SELECT 2, NULL, 'a'"
    stored = "id, CAST(seen AS varchar(40))"
    db.sql(f"CREATE TABLE {db.table} (id int, seen {column} NULL, note varchar(9))")
    db.write(DbSinkNode, query, mode="append")
    expected = db.rows(stored)
    assert expected[0][1].endswith("+00:00")
    db.sql(f"DELETE FROM {db.table}")
    for key in ("id", "id", "seen"):
        db.staged(writer, query if key == "id" else query.split(" UNION")[0], key)
        assert db.rows(stored) == expected


@_on("postgresql")
@pytest.mark.parametrize("load", [
    {}, {"table_action": "truncate"}, {"table_action": "recreate"}, {"write_behavior": "merge", "key_columns": ["id"]}],
    ids=["append", "truncate", "recreate", "merge"])
def test_staged_copy_data_keeps_empty_text_apart_from_null(db, load):
    db.sql(f"CREATE TABLE {db.table} (id int PRIMARY KEY, a text, b varchar(9) NOT NULL)")
    ctx = ExecutionContext(conn=duckdb.connect(), full_run=True)
    CopyDataNode({"sink_table": db.table, "enable_staging": True, **load})._write_to_sink(ctx, ctx.conn.sql(
        "SELECT * FROM (VALUES (1, '', ''), (2, NULL, 'x'), (3, ' ', 'NULL')) t(id, a, b)"), "c")
    assert [r[1:] for r in db.rows()] == [("", ""), (None, "x"), (" ", "NULL")]


@_on("postgresql")
@pytest.mark.parametrize("load", [{}, {"write_behavior": "merge", "key_columns": ["id"]}], ids=["append", "merge"])
@pytest.mark.parametrize("kind", ["int", "numeric(10,2)", "date", "timestamptz", "boolean", "uuid"])
def test_empty_text_in_a_column_that_holds_no_text_is_null(db, load, kind):
    """As it always was with staging: a file often has empty cells in such a column."""
    db.sql(f"CREATE TABLE {db.table} (id int PRIMARY KEY, v {kind})")
    ctx = ExecutionContext(conn=duckdb.connect(), full_run=True)
    CopyDataNode({"sink_table": db.table, "enable_staging": True, **load})._write_to_sink(
        ctx, ctx.conn.sql("SELECT 1 AS id, '' AS v"), "c")
    assert db.rows() == [(1, None)]


@_on("postgresql")
@pytest.mark.parametrize("value", [
    "7", "7::TINYINT", "9000000000", "7::HUGEINT",
    "18446744073709551615::UBIGINT", "4000000000::UINTEGER", "1.5::FLOAT", "1.5::DOUBLE", "1.25::DECIMAL(10,2)",
    "true", "DATE '2026-11-04'", f"TIMESTAMP '{SEEN}'", f"TIMESTAMPTZ '{SEEN}+00'", "TIME '10:11:12.654321'",
    "'ab'::BLOB", "'0f8fad5b-d9cb-469f-a165-70867728950e'::UUID", "'a, \"b\"'", "'007'", "''"])
def test_a_staged_recreate_makes_the_columns_the_database_destination_makes(db, value):
    query = f"SELECT 1 AS id, {value} AS v UNION ALL SELECT 2, NULL"

    def made():
        rows = [(i, bytes(v) if isinstance(v, memoryview) else v) for i, v in db.rows()]
        return rows, db.sql("SELECT column_name, data_type, numeric_precision, numeric_scale "
                                 f"FROM information_schema.columns WHERE table_name = '{db.table}' ORDER BY 1")

    db.write(DbSinkNode, query, mode="create")
    expected = made()
    db.sql(f"DROP TABLE {db.table}")
    db.sql(f"CREATE TABLE {db.table} (other text)")  # replaced
    ctx = ExecutionContext(conn=duckdb.connect(), full_run=True)
    copy = CopyDataNode({"sink_table": db.table, "enable_staging": True, "table_action": "recreate"})
    for _ in range(2):
        copy._write_to_sink(ctx, ctx.conn.sql(query), "c")
    assert made() == expected


@_on("sqlite", "mysql", "mssql", "postgresql")
@pytest.mark.parametrize("load, mode", [
    ({"table_action": "recreate"}, "create"), ({"write_behavior": "overwrite"}, "create"),
    ({"table_action": "autocreate"}, "append"), ({}, "append"),
    ({"write_behavior": "merge", "key_columns": ["id"]}, "merge")],
    ids=["recreate", "overwrite", "autocreate", "append", "merge"])
def test_copy_data_makes_the_columns_the_database_destination_makes(db, load, mode):
    values = {"whole": "7", "big": "9000000000", "part": "1.5::DOUBLE", "ok": "true", "day": "DATE '2026-11-04'",
              "seen": f"TIMESTAMP '{SEEN}'", "note": "'a, \"b\"'", "code": "'007'", "blank": "''"}
    if db.engine != "sqlite":  # SQLite takes no Decimal and no time of day
        values |= {"amount": "1.25::DECIMAL(10,2)", "tod": "TIME '10:11:12'", "zoned": f"TIMESTAMPTZ '{SEEN}+00'"}
    query = "SELECT 1 AS id, " + ", ".join(f"{v} AS {c}" for c, v in values.items())
    query += " UNION ALL SELECT 2, " + ", ".join("NULL" for _ in values)
    text = {"mysql": "char(60)", "sqlite": "text"}.get(db.engine, "varchar(60)")  # pyodbc can't read a DATETIMEOFFSET

    def made():
        columns = db.sql(f"PRAGMA table_info({db.table})" if db.engine == "sqlite" else
                         "SELECT column_name, data_type, numeric_precision, numeric_scale, datetime_precision "
                         f"FROM information_schema.columns WHERE table_name = '{db.table}' ORDER BY 1")
        return columns, db.rows("id, " + ", ".join(f"CAST({c} AS {text})" for c in values))

    db.write(DbSinkNode, query, mode=mode, merge_on=["id"])
    expected = made()
    db.sql(f"DROP TABLE {db.table}")
    if mode == "create":
        db.sql(f"CREATE TABLE {db.table} (other int)")  # replaced
    ctx = ExecutionContext(conn=duckdb.connect(), full_run=True)
    copy = CopyDataNode({"sink_table": db.table, **load})
    copy._write_to_sink(ctx, ctx.conn.sql(query), "c")
    assert made() == expected
    copy._write_to_sink(ctx, ctx.conn.sql(query), "c")  # the next run
    assert len(db.rows("id")) == (4 if mode == "append" else 2)


def _staged_copy(db, query, schema, **load):
    ctx = ExecutionContext(conn=duckdb.connect(), full_run=True)
    CopyDataNode({"sink_table": f"{schema}.{db.table}" if schema else db.table, "enable_staging": True,
                  **load})._write_to_sink(ctx, ctx.conn.sql(query), "c")


@_on("postgresql", "mssql")
@pytest.mark.parametrize("load", [
    {"table_action": "autocreate"}, {}, {"write_behavior": "merge", "key_columns": ["id"]}],
    ids=["autocreate", "append", "merge"])
@pytest.mark.parametrize("named", [True, False], ids=["schema", "no schema"])
def test_staged_copy_data_makes_a_missing_table(db, load, named):
    """It stopped, because the table did not exist. Without a schema in the name,
    SQL Server was asked for the table in a schema called public."""
    query = ("SELECT * FROM (VALUES (1, 1.25::DECIMAL(10,2), DATE '2026-11-04', TIMESTAMP '2026-11-04 01:02:03.654321', "
             "'a', ''), (2, NULL, NULL, NULL, NULL, NULL)) t(id, amount, day, seen, note, blank)")

    def made():
        return (db.sql("SELECT table_schema, column_name, data_type, numeric_precision, datetime_precision "
                       f"FROM information_schema.columns WHERE table_name = '{db.table}' ORDER BY 2"),
                db.rows("id, amount, day, seen, note, blank"))

    merge = "write_behavior" in load
    db.write(DbSinkNode, query, mode="merge" if merge else "append", merge_on=["id"])
    expected = made()
    db.sql(f"DROP TABLE {db.table}")
    schema = SCHEMA[db.engine] if named else ""
    _staged_copy(db, query, schema, **load)
    assert made() == expected
    _staged_copy(db, query, schema, **load)
    assert len(db.rows("id")) == (2 if merge else 4)


@_on("postgresql", "mssql")
@pytest.mark.parametrize("load", [{"table_action": "recreate"}, {"write_behavior": "overwrite"}], ids=["recreate", "overwrite"])
def test_a_staged_recreate_replaces_the_table(db, load):
    """In SQL Server it kept the old table, and added the new rows to the old ones."""
    query = "SELECT 1 AS id, 1.25::DECIMAL(10,2) AS amount, DATE '2026-11-04' AS day, 'a' AS note"

    def columns():
        return db.sql("SELECT column_name, data_type, numeric_precision FROM information_schema.columns "
                      f"WHERE table_name = '{db.table}' ORDER BY 1")

    db.write(DbSinkNode, query, mode="create")
    expected, rows = columns(), db.rows("id, amount, day, note")
    db.sql(f"DROP TABLE {db.table}")
    db.sql(f"CREATE TABLE {db.table} (id int, old int)")
    db.sql(f"INSERT INTO {db.table} VALUES (99, 1)")
    for _ in range(2):
        _staged_copy(db, query, SCHEMA[db.engine], **load)
        assert (columns(), db.rows("id, amount, day, note")) == (expected, rows)
    # A load that fails leaves the table as it was.
    with pytest.raises(Exception, match="(?i)range|too (big|large)"):
        _staged_copy(db, "SELECT 99999999999999999999::HUGEINT AS id", SCHEMA[db.engine], **load)
    assert (columns(), db.rows("id, amount, day, note")) == (expected, rows)


@_on("postgresql")
def test_a_missing_table_is_made_in_the_connections_schema(db):
    """As it is without staging. A table that is already in public is still found there."""
    def where():
        return db.sql(f"SELECT table_schema FROM information_schema.tables WHERE table_name = '{db.table}'")

    schema = f"s_{db.table}"
    db.sql(f"CREATE SCHEMA {schema}")
    db.config["schema"] = schema
    try:
        for _ in range(2):
            _staged_copy(db, "SELECT 1 AS id", "")
        assert where() == [(schema,)]
        db.sql(f"DROP TABLE {schema}.{db.table}")
        db.sql(f"CREATE TABLE public.{db.table} (id int)")
        _staged_copy(db, "SELECT 1 AS id", "")
        assert where() == [("public",)]
        # With a table in both, public was filled. Without staging it is the connection's.
        db.sql(f"CREATE TABLE {schema}.{db.table} (id int PRIMARY KEY)")
        for load in ({}, {"write_behavior": "merge", "key_columns": ["id"]}, {"table_action": "truncate"},
                     {"table_action": "recreate"}):
            _staged_copy(db, "SELECT 2 AS id", "", **load)
            assert db.sql(f"SELECT id FROM {schema}.{db.table}") == [(2,)]
        assert db.sql(f"SELECT id FROM public.{db.table}") == [(1,)]
    finally:
        db.sql(f"DROP SCHEMA {schema} CASCADE")
        del db.config["schema"]


@_on("mssql")
def test_a_staged_append_through_a_view_still_works(db):
    db.sql(f"CREATE TABLE {db.table} (id int)")
    db.sql(f"CREATE VIEW {db.table}_v AS SELECT id FROM {db.table}")
    try:
        ctx = ExecutionContext(conn=duckdb.connect(), full_run=True)
        CopyDataNode({"sink_table": f"dbo.{db.table}_v", "enable_staging": True})._write_to_sink(
            ctx, ctx.conn.sql("SELECT 7 AS id"), "c")
        assert db.rows("id") == [(7,)]
    finally:
        db.sql(f"DROP VIEW {db.table}_v")


@_on("postgresql")
def test_a_staged_append_keeps_binary_data(db):
    db.sql(f"CREATE TABLE {db.table} (v bytea)")
    ctx = ExecutionContext(conn=duckdb.connect(), full_run=True)
    CopyDataNode({"sink_table": db.table, "enable_staging": True})._write_to_sink(
        ctx, ctx.conn.sql("SELECT 'ab'::BLOB AS v"), "c")
    assert [bytes(r[0]) for r in db.rows()] == [b"ab"]


@_on("postgresql", "mssql")
def test_a_staged_merge_finds_a_date_key_that_comes_as_text(db):
    kind = "timestamptz(0)" if db.engine == "postgresql" else "datetimeoffset(0)"
    db.sql(f"CREATE TABLE {db.table} (seen {kind} NOT NULL PRIMARY KEY, note varchar(9))")
    for note in ("a", "b"):
        db.staged("warehouse", f"SELECT '{SEEN}+00:00' AS seen, '{note}' AS note", "seen")
    assert db.rows("note") == [("b",)]


@_on("postgresql", "mssql")
def test_a_staged_merge_still_refuses_text_that_is_no_date(db):
    kind = "timestamptz" if db.engine == "postgresql" else "datetimeoffset"
    db.sql(f"CREATE TABLE {db.table} (id int NOT NULL PRIMARY KEY, seen {kind} NULL)")
    with pytest.raises(Exception, match="(?i)n/a|conver"):
        db.staged("warehouse", "SELECT 1 AS id, 'n/a' AS seen", "id")
    assert db.rows("id") == []


# ── A time of day in SQL Server ─────────────────────────────────────

TOD = "TIME '10:11:12.654321'"
TODS = f"SELECT * FROM (VALUES (1, {TOD}), (2, TIME '10:11:12'), (3, NULL)) AS t(id, seen)"


@pytest.mark.parametrize("kind, held", [
    ("time", ["10:11:12.6543210", "10:11:12.0000000"]), ("time(3)", ["10:11:12.654", "10:11:12.000"]),
    ("time(0)", ["10:11:13", "10:11:12"]), ("datetime2(6)", ["1900-01-01 10:11:12.654321", "1900-01-01 10:11:12.000000"]),
    ("datetime", ["1900-01-01 10:11:12.653", "1900-01-01 10:11:12.000"]),
    ("smalldatetime", ["1900-01-01 10:11:00.000"] * 2),
    ("datetimeoffset(6)", ["1900-01-01 10:11:12.654321 +00:00", "1900-01-01 10:11:12.000000 +00:00"])])
@pytest.mark.parametrize("writer", ["database", "warehouse", "jdbc", "staged", "staged merge"])
@_on("mssql")
def test_a_time_of_day_keeps_its_fraction_in_sql_server(db, writer, kind, held):
    """pyodbc dropped it, in every column, without an error. In a date with a
    time, a staged load also added today's date, with or without a fraction."""
    db.sql(f"CREATE TABLE {db.table} (id int NOT NULL PRIMARY KEY, seen {kind} NULL)")
    if writer == "database":
        db.write(DbSinkNode, TODS, mode="append")
    elif writer == "warehouse":
        db.append(TODS)
    elif writer == "jdbc":
        _basic_insert("mssql", db.config, db.table, ["id", "seen"], duckdb.sql(TODS).fetchall())
    elif writer == "staged":
        _staged_copy(db, TODS, "dbo")
    else:
        db.staged("copy", TODS, "id")
    assert db.sql(f"SELECT CONVERT(varchar(40), seen, 121) FROM {db.table} ORDER BY id") == [
        (held[0],), (held[1],), (None,)]


@pytest.mark.parametrize("kind", ["datetime", "datetime2", "smalldatetime", "datetimeoffset"])
@pytest.mark.parametrize("writer", ["database", "warehouse", "staged"])
@_on("mssql")
def test_a_time_of_day_without_a_fraction_gets_no_other_date(db, writer, kind):
    db.sql(f"CREATE TABLE {db.table} (seen {kind} NULL)")
    query = "SELECT TIME '10:11:00' AS seen"
    if writer == "database":
        for _ in range(2):
            db.write(DbSinkNode, query, mode="merge", merge_on=["seen"])
    elif writer == "warehouse":
        db.append(query)
    else:
        _staged_copy(db, query, "dbo")
    assert db.sql(f"SELECT CONVERT(varchar(19), seen, 120) FROM {db.table}") == [("1900-01-01 10:11:00",)]


@pytest.mark.parametrize("writer", ["database", "staged"])
@_on("mssql")
def test_a_merge_tells_two_times_in_one_second_apart(db, writer):
    db.sql(f"CREATE TABLE {db.table} (seen time NOT NULL PRIMARY KEY, note varchar(9))")
    for note in ("a", "b"):
        query = f"SELECT * FROM (VALUES ({TOD}, '{note}'), (TIME '10:11:12.7', '{note}'), (TIME '10:11:12', '{note}')) AS t(seen, note)"
        if writer == "database":
            db.write(DbSinkNode, query, mode="merge", merge_on=["seen"])
        else:
            db.staged("copy", query, "seen")
    assert [(str(seen), note) for seen, note in db.rows("seen, note")] == [
        ("10:11:12", "b"), ("10:11:12.654321", "b"), ("10:11:12.700000", "b")]


@pytest.mark.parametrize("writer", ["database", "staged"])
@_on("mssql")
def test_a_time_of_day_in_a_text_column_keeps_its_fraction(db, writer):
    db.sql(f"CREATE TABLE {db.table} (id int, seen varchar(40))")
    if writer == "database":
        db.write(DbSinkNode, TODS, mode="append")
    else:
        _staged_copy(db, TODS, "dbo")
    assert [r[0] and r[0][:15] for r in db.sql(f"SELECT seen FROM {db.table} ORDER BY id")] == [
        "10:11:12.654321", "10:11:12.000000" if writer == "database" else "10:11:12", None]


@pytest.mark.parametrize("writer", ["database", "warehouse"])
@_on("mssql")
def test_a_time_of_day_is_still_refused_by_a_date_column(db, writer):
    db.sql(f"CREATE TABLE {db.table} (seen date)")
    with pytest.raises(Exception, match="(?i)clash|incompatible"):
        if writer == "database":
            db.write(DbSinkNode, f"SELECT {TOD} AS seen", mode="append")
        else:
            db.append(f"SELECT {TOD} AS seen")
    assert db.rows() == []


# ── The Warehouse destination on MySQL and SQLite ───────────────────

EACH = ("SELECT 1 AS id, 1.25::DECIMAL(10,2) AS amount, TIME '10:11:12.654321' AS tod, DATE '2026-11-04' AS \"order\", "
        f"TIMESTAMP '{SEEN}' AS seen, true AS ok, 'a' AS note, [1, 2] AS list, "
        "'6f1b1f0e-0000-4000-8000-000000000001'::UUID AS code")


@_on("mysql", "sqlite")
@pytest.mark.parametrize("params", [{}, {"schema": ""}], ids=["default schema", "no schema"])
@pytest.mark.parametrize("mode", ["create", "append", "truncate"])
def test_the_warehouse_destination_writes_each_type(db, mode, params):
    """In MySQL every statement was a syntax error. SQLite refused a decimal and a time of day."""
    def write(query):
        db.write(WarehouseSinkNode, query, mode=mode, **params)

    write(EACH)
    write(EACH)
    rows = db.rows("id, amount, tod, seen, ok, note, list, code")
    assert len(rows) == (2 if mode == "append" else 1)
    for id_, amount, tod, seen, ok, note, items, code in rows:
        assert (id_, Decimal(str(amount)), bool(ok), note) == (1, Decimal("1.25"), True, "a")
        assert (str(tod), str(seen), items, code) == (
            "10:11:12.654321", str(SEEN), "[1, 2]", "6f1b1f0e-0000-4000-8000-000000000001")
    if mode == "append":
        write(EACH + ", 7 AS \"group\"")
        assert len(db.rows("id")) == 3


@_on("mysql")
def test_the_warehouse_destination_finds_a_mysql_table_in_another_database(db):
    other = f"d_{db.table}"
    db.sql(f"CREATE DATABASE {other}")
    try:
        db.sql(f"CREATE TABLE {other}.{db.table} (id int, amount decimal(10,2))")
        db.write(WarehouseSinkNode, "SELECT 1 AS id, 2.5::DECIMAL(10,2) AS amount", mode="append", schema=other)
        assert db.sql(f"SELECT * FROM {other}.{db.table}") == [(1, Decimal("2.50"))]
        with pytest.raises(SchemaDriftError):
            db.write(WarehouseSinkNode, "SELECT 1 AS id, 2.555::DECIMAL(10,3) AS amount", mode="append", schema=other)
    finally:
        db.sql(f"DROP DATABASE {other}")


@_on("mysql")
@pytest.mark.parametrize("mode", ["append", "truncate"])
def test_the_warehouse_destination_keeps_the_moment_in_a_mysql_timestamp(db, mode):
    db.sql(f"CREATE TABLE {db.table} (seen timestamp NULL)")
    db.write(WarehouseSinkNode, "SELECT TIMESTAMPTZ '2026-11-04 01:02:03+00' AS seen", mode=mode)
    assert db.sql(f"SELECT UNIX_TIMESTAMP(seen) FROM {db.table}") == [(1793754123,)]


@_on("sqlite")
def test_the_database_destination_writes_a_time_of_day_to_sqlite(db):
    for _ in range(2):
        db.merge("SELECT 1 AS id, TIME '10:11:12.654321' AS tod", "tod")
    assert db.rows() == [(1, "10:11:12.654321")]


@_on("postgresql")
def test_the_warehouse_destination_still_fills_an_array_column(db):
    db.sql(f"CREATE TABLE {db.table} (id int, list int[])")
    db.append("SELECT 1 AS id, [1, 2] AS list")
    assert db.rows() == [(1, [1, 2])]


@_on("mssql")
def test_the_default_schema_in_sql_server(db):
    """It stopped, because SQL Server has no schema called public, and lets nobody make one."""
    for mode, count in (("create", 1), ("append", 2), ("truncate", 1), ("append", 2)):
        db.write(WarehouseSinkNode, "SELECT 1 AS id", mode=mode)
        assert db.sql(f"SELECT COUNT(*) FROM dbo.{db.table}") == [(count,)]
    db.write(WarehouseSinkNode, "SELECT 1 AS id, 'a' AS note", mode="append")
    assert len(db.rows("id, note")) == 3
