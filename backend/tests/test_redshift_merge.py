"""The Redshift loader, run on stand-ins (2026-12-25). Never run on a real Redshift.

The statements run on DuckDB, and on PostgreSQL when REVOLUZEN_FLOW_TEST_DBS has
one (Redshift comes from it). Only COPY is replaced: it puts the file's columns
in the table's columns by position, and refuses another number of columns, as
Redshift documents for Parquet.
"""

import json
import os
import re
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal

import duckdb
import pytest

from revoluzen_flow.engine.bulk_load.dialects.redshift import RedshiftBulkLoader
from revoluzen_flow.engine.bulk_load.types import BulkLoadRequest

PG = json.loads(os.environ.get("REVOLUZEN_FLOW_TEST_DBS") or "{}").get("postgresql")


class _Cursor:
    def __init__(self, cur, files, mark, said):
        self._cur, self._files, self._mark, self._said = cur, files, mark, said

    def __getattr__(self, name):
        return getattr(self._cur, name)

    def close(self):
        if self._mark == "%s":
            self._cur.close()

    def execute(self, sql):
        self._said.append(sql)
        copy = re.match(r"COPY (\S+) FROM 's3://[^/]+/([^']+)'", sql)
        if not copy:
            return self._cur.execute(sql)
        rows = duckdb.sql(f"SELECT * FROM read_parquet('{self._files[copy[2]]}')").fetchall()
        self._cur.execute(f"SELECT * FROM {copy[1]} WHERE 1 = 0")
        width = len(self._cur.description)
        self._cur.fetchall()
        for row in rows:
            if len(row) != width:
                raise RuntimeError(f"COPY: the file has {len(row)} columns, the table {width}")
            self._cur.execute(f"INSERT INTO {copy[1]} VALUES ({', '.join([self._mark] * width)})", row)


class _Connection:
    def __init__(self, conn, *more):
        self._conn, self._more = conn, more

    def cursor(self):
        # DuckDB's own cursor() would be a second connection.
        return _Cursor(self._conn.cursor() if self._more[1] == "%s" else self._conn, *self._more)

    def commit(self):
        self._conn.commit()
        self._done = True

    def close(self):
        if self._more[1] == "%s":
            self._conn.close()
        elif not getattr(self, "_done", False):
            self._conn.rollback()


class _S3:
    def __init__(self):
        self.files = {}

    def upload_file(self, path, bucket, key):
        self.files[key] = path.replace("\\", "/")

    def delete_object(self, Bucket, Key):  # noqa: N803
        self.files.pop(Key)


@pytest.fixture(params=["duckdb", "postgresql"])
def redshift(request, tmp_path, monkeypatch):
    if request.param == "postgresql" and not PG:
        pytest.skip("no postgresql server given")
    table, s3, said, home = f"some_{uuid.uuid4().hex[:10]}", _S3(), [], duckdb.connect()
    home.execute("CREATE SCHEMA IF NOT EXISTS public")

    def connect(*_):
        if request.param == "duckdb":
            home.execute("BEGIN")
            return _Connection(home, s3.files, "?", said)
        import psycopg2
        return _Connection(psycopg2.connect(host=PG["host"], port=PG["port"], dbname=PG["database"],
                                            user=PG["user"], password=PG["password"]), s3.files, "%s", said)

    monkeypatch.setattr(RedshiftBulkLoader, "_connect", connect)
    monkeypatch.setattr(RedshiftBulkLoader, "_s3_client", lambda *_: s3)

    class Target:
        statements = said

        def sql(self, *statements):
            conn = connect()
            cur, rows = conn.cursor(), []
            for statement in statements:
                cur.execute(statement.replace("{t}", f"public.{table}"))
                rows = cur.fetchall() if statement.startswith("SELECT") else []
            conn.commit()
            conn.close()
            said.clear()
            return rows

        def merge(self, query, keys=("id",), mode="merge"):
            own = duckdb.connect()
            relation = own.sql(query)
            RedshiftBulkLoader().load(BulkLoadRequest(
                conn_type="redshift", config={"staging_bucket": "b", "iam_role_arn": "r"}, table=table,
                schema_name="public", mode=mode, primary_key=list(keys), relation=relation, duckdb_conn=own,
                columns=list(relation.columns), staging_dir=str(tmp_path)))

        def rows(self, columns="id, a, b"):
            return self.sql(f"SELECT {columns} FROM {{t}} ORDER BY 1, 2")

    target = Target()
    yield target
    target.sql("DROP TABLE IF EXISTS {t}")


PLAIN = "CREATE TABLE {t} (id INT, a VARCHAR(20), b VARCHAR(20) DEFAULT 'new')"
OLD = "INSERT INTO {t} VALUES (1, 'one', 'open'), (2, 'two', 'closed')"


def test_columns_the_input_does_not_have_keep_their_values(redshift):
    redshift.sql(PLAIN, OLD)
    redshift.merge("SELECT * FROM (VALUES (1, 'ONE'), (3, 'three')) t(id, a)")
    assert redshift.rows() == [(1, "ONE", "open"), (2, "two", "closed"), (3, "three", "new")]


def test_a_required_column_the_input_does_not_have(redshift):
    redshift.sql("CREATE TABLE {t} (id INT, a VARCHAR(20), must INT NOT NULL)", "INSERT INTO {t} VALUES (1, 'one', 7)")
    redshift.merge("SELECT 1 AS id, 'ONE' AS a")
    assert redshift.rows("id, a, must") == [(1, "ONE", 7)]


def test_only_the_keys_adds_the_rows_that_are_missing(redshift):
    redshift.sql(PLAIN, OLD)
    redshift.merge("SELECT * FROM (VALUES (1), (3)) t(id)")
    assert redshift.rows() == [(1, "one", "open"), (2, "two", "closed"), (3, None, "new")]


def test_several_keys(redshift):
    redshift.sql(PLAIN, OLD)
    redshift.merge("SELECT * FROM (VALUES (1, 'one'), (1, 'two')) t(id, a)", ["a", "id"])
    assert redshift.rows() == [(1, "one", "open"), (1, "two", "new"), (2, "two", "closed")]


def test_every_column_in_another_order(redshift):
    # COPY goes by position, and the staging table had the table's order.
    redshift.sql(PLAIN, OLD)
    redshift.merge("SELECT 'B' AS b, 'ONE' AS a, 1 AS id")
    assert redshift.rows() == [(1, "ONE", "B"), (2, "two", "closed")]


def test_the_staging_table_has_no_schema(redshift):
    # Redshift: "you can't specify a schema name" for a temporary table.
    redshift.sql(PLAIN, OLD)
    redshift.merge("SELECT 1 AS id, 'ONE' AS a, 'B' AS b")
    [made] = [s for s in redshift.statements if s.startswith("CREATE TEMP TABLE")]
    assert "." not in made.split()[3]


# ── Append and overwrite: COPY goes by position too ─────────────────────────

@pytest.mark.parametrize("mode, kept", [("append", [(1, "one", "open"), (2, "two", "closed")]), ("truncate", [])])
@pytest.mark.parametrize("query, row", [
    ("SELECT 'B' AS b, 'three' AS a, 3 AS id", (3, "three", "B")),
    ("SELECT 'three' AS a, 3 AS id", (3, "three", "new"))], ids=["other_order", "some_columns"])
def test_a_load_puts_each_value_in_its_own_column(redshift, mode, kept, query, row):
    redshift.sql(PLAIN, OLD)
    redshift.merge(query, keys=(), mode=mode)
    assert redshift.rows() == [*kept, row]


@pytest.mark.parametrize("mode", ["append", "truncate"])
def test_the_same_columns_are_still_copied_straight_into_the_table(redshift, mode):
    redshift.sql(PLAIN, OLD)
    redshift.merge('SELECT 3 AS "ID", \'three\' AS a, \'B\' AS b', keys=(), mode=mode)  # Redshift ignores case
    assert not [s for s in redshift.statements if "TEMP TABLE" in s]
    assert redshift.rows()[-1] == (3, "three", "B")


@pytest.mark.parametrize("mode", ["append", "truncate"])
def test_a_column_the_table_does_not_have_stops_the_load_before_anything_is_removed(redshift, mode):
    redshift.sql(PLAIN, OLD)
    with pytest.raises(Exception, match="extra"):
        redshift.merge("SELECT 3 AS id, 'three' AS a, 5 AS extra", keys=(), mode=mode)
    # In Redshift a TRUNCATE commits by itself, so it must come after the check.
    assert not [s for s in redshift.statements if s.startswith("TRUNCATE")]
    assert len(redshift.rows()) == 2


# ── Create: Overwrite and Recreate in Copy Data ─────────────────────────────

def test_create_replaces_the_table_and_its_columns(redshift):
    redshift.sql(PLAIN, OLD)
    redshift.merge("SELECT 9 AS id, 'nine' AS name", keys=(), mode="create")
    said = [s.split(" ")[0] for s in redshift.statements]
    assert said.index("COPY") < said.index("DROP")  # the old table goes only once the new rows are staged
    assert redshift.rows("*") == [(9, "nine")]


@pytest.mark.parametrize("mode", ["create", "append"])
def test_a_missing_table_is_made_with_the_types_of_the_input(redshift, mode):
    redshift.merge("""SELECT sum(i)::HUGEINT AS id, 1.50::DECIMAL(9,2) AS amount, 200::UTINYINT AS small, 2.5::DOUBLE AS f,
        true AS yes, DATE '2026-12-25' AS d, TIMESTAMP '2026-12-25 10:11:12.123456' AS ts, TIME '10:11:12.5' AS t,
        TIMESTAMPTZ '2026-12-25 10:00:00+02' AS tz, repeat('x', 300) AS long, [1, 2] AS list, [1.5] AS amounts,
        '6f1e2c1a-0000-4000-8000-000000000001'::UUID AS u, NULL::DATE AS none FROM range(4) r(i)""", keys=(), mode=mode)
    row = redshift.rows("*")[0]
    assert row[:7] == (6, Decimal("1.50"), 200, 2.5, True, date(2026, 12, 25), datetime(2026, 12, 25, 10, 11, 12, 123456))
    assert row[7] == time(10, 11, 12, 500000)
    assert row[8] == datetime(2026, 12, 25, 8, tzinfo=timezone.utc)
    assert row[9] == "x" * 300  # TEXT is only 256 characters in Redshift
    assert row[10:12] == ("[1,2]", "[1.5]")
    assert row[12:] == ("6f1e2c1a-0000-4000-8000-000000000001", None)


def test_append_does_not_drop_or_make_a_table_that_is_there(redshift):
    redshift.sql(PLAIN, OLD)
    redshift.merge("SELECT 3 AS id, 'three' AS a, 'B' AS b", keys=(), mode="append")
    assert not [s for s in redshift.statements if s.startswith(("DROP", "CREATE"))]
    assert len(redshift.rows()) == 3


def test_a_text_too_long_for_redshift_stops_create_before_the_table_is_touched(redshift):
    redshift.sql(PLAIN, OLD)
    with pytest.raises(ValueError, match="note.*65,535 bytes"):
        redshift.merge("SELECT 1 AS id, repeat('é', 40000) AS note", keys=(), mode="create")
    assert redshift.statements == []
    assert len(redshift.rows()) == 2
