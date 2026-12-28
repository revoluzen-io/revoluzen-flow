"""Values from a database keep their types, on the way in and on the way out.

Reading: anything but a plain int or float used to be quoted as text, so a money
column arrived as VARCHAR and SUM(amount) failed. Writing: a bare DECIMAL column
rounded every amount to a whole number in MySQL and SQL Server.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import duckdb
import pytest

from revoluzen_flow.common.duckdb_compat import fetch_one, fetch_scalar
from revoluzen_flow.nodes import db_source
from revoluzen_flow.nodes.activities import DbSinkNode
from revoluzen_flow.nodes.db_source import DbSourceNode


def _read(*row):
    columns = [f"c{i}" for i in range(len(row))]
    node = DbSourceNode(params={})
    values = node._rows_to_values([tuple(row)], columns)
    con = duckdb.connect(":memory:")
    rel = con.sql(f"SELECT * FROM (VALUES {values}) AS v ({', '.join(columns)})")
    return [str(t) for t in rel.types], fetch_one(rel)


def test_decimals_stay_numbers_and_can_be_added_up():
    node = DbSourceNode(params={})
    values = node._rows_to_values([(Decimal("1299.50"),), (Decimal("849.25"),)], ["amount"])
    con = duckdb.connect(":memory:")
    total = fetch_scalar(con.sql(f"SELECT SUM(amount) FROM (VALUES {values}) AS v (amount)"))
    assert total == Decimal("2148.75")


def test_decimal_in_exponent_form_is_written_in_full():
    types, row = _read(Decimal("2E+3"))
    assert types[0].startswith("DECIMAL") or types[0] in ("INTEGER", "BIGINT")
    assert row[0] == 2000


def test_dates_stay_dates():
    types, row = _read(date(2026, 11, 4))
    assert types == ["DATE"]
    assert row == (date(2026, 11, 4),)


def test_timestamps_stay_timestamps():
    types, row = _read(datetime(2026, 11, 4, 6, 30, 5))
    assert types == ["TIMESTAMP"]
    assert row == (datetime(2026, 11, 4, 6, 30, 5),)


def test_timestamps_with_a_zone_keep_it():
    types, _ = _read(datetime(2026, 11, 4, 6, 30, tzinfo=timezone.utc))
    assert types == ["TIMESTAMP WITH TIME ZONE"]


def _column(*values):
    """One column of a query result: its DuckDB type and its values in order."""
    sql = DbSourceNode(params={})._rows_to_values([(v,) for v in values], ["c"])
    rel = duckdb.connect(":memory:").sql(f"SELECT * FROM (VALUES {sql}) AS v (c)")
    return str(rel.types[0]), [r[0] for r in rel.fetchall()]


IST = timezone(timedelta(hours=5, minutes=30))


def test_without_pytz_a_time_with_a_zone_is_text_with_its_offset(monkeypatch):
    """DuckDB cannot hand a TIMESTAMPTZ to Python without pytz. In UTC, the text
    sorts in time order, so an incremental read saves the right newest value."""
    monkeypatch.setattr(db_source, "_has_pytz", lambda: False)
    later = datetime(2026, 11, 1, 1, 15, tzinfo=timezone(timedelta(hours=-5)))
    earlier = datetime(2026, 11, 1, 1, 45, tzinfo=timezone(timedelta(hours=-4)))
    kind, values = _column(later, None, earlier)
    assert kind == "VARCHAR"
    assert values == ["2026-11-01 06:15:00+00:00", None, "2026-11-01 05:45:00+00:00"]
    assert max(v for v in values if v) == values[0]


def test_the_last_moment_python_can_hold_is_still_written(monkeypatch):
    monkeypatch.setattr(db_source, "_has_pytz", lambda: False)
    last = datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone(timedelta(hours=-5)))
    assert _column(last) == ("VARCHAR", ["9999-12-31 23:59:59-05:00"])


def test_a_time_of_day_keeps_its_offset():
    """DuckDB's TIME dropped it without a word."""
    assert _column(time(6, 30, tzinfo=IST)) == ("VARCHAR", ["06:30:00+05:30"])


def test_times_with_and_without_a_zone_in_one_column_are_left_as_they_are():
    """As one type, the time without a zone would be read in this computer's zone."""
    assert _column(datetime(2026, 1, 1, 10), datetime(2026, 1, 1, 10, tzinfo=IST)) == (
        "VARCHAR", ["2026-01-01 10:00:00", "2026-01-01 04:30:00+00:00"])


def test_dates_and_timestamps_in_one_column_become_timestamps():
    assert _column(date(2026, 1, 1), None, datetime(2026, 1, 2, 10)) == (
        "TIMESTAMP", [datetime(2026, 1, 1), None, datetime(2026, 1, 2, 10)])


@pytest.mark.parametrize("values, expected", [
    ((date(2026, 1, 1), "n/a", None), ["2026-01-01", "n/a", None]),
    (("it's open", datetime(2026, 1, 1, 10)), ["it's open", "2026-01-01 10:00:00"]),
    ((date(2026, 1, 1), 5, Decimal("1.50")), ["2026-01-01", "5", "1.50"]),
    ((time(6, 30), date(2026, 1, 1)), ["06:30:00", "2026-01-01"]),
])
def test_a_column_that_mixes_dates_with_other_values_is_text(values, expected):
    """DuckDB refuses such a column, and the whole read failed."""
    assert _column(*values) == ("VARCHAR", expected)


def test_times_stay_times():
    types, row = _read(time(6, 30))
    assert types == ["TIME"]
    assert row == (time(6, 30),)


def test_booleans_stay_booleans():
    types, row = _read(True)
    assert types == ["BOOLEAN"]
    assert row == (True,)


def test_text_is_still_escaped():
    _, row = _read("O'Brien")
    assert row == ("O'Brien",)


def test_missing_values_are_null():
    _, row = _read(None, Decimal("1.5"))
    assert row == (None, Decimal("1.5"))


def test_a_float_that_is_not_a_number_does_not_break_the_load():
    types, row = _read(float("nan"))
    assert types == ["DOUBLE"]
    assert row[0] != row[0]


@pytest.mark.parametrize("target", ["mysql", "mssql", "postgresql"])
def test_writing_keeps_a_decimals_width(target):
    assert DbSinkNode._map_type("DECIMAL(38,2)", target) == "DECIMAL(38,2)"


def test_sqlite_has_no_decimal_type():
    assert DbSinkNode._map_type("DECIMAL(38,2)", "sqlite") == "REAL"


def test_a_decimal_with_no_width_is_left_alone():
    assert DbSinkNode._map_type("DECIMAL", "mysql") == "DECIMAL"
