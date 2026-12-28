"""The Warehouse destination, saved the way its form saves it.

Until 2026-12-23 it could not run: the form saved `table_name`, `write_mode` and
`primary_keys` while the step read `table`, `mode` and `merge_key`, and the form
offered Snowflake, BigQuery, Redshift, Databricks and ClickHouse while the step
connected only to SQLite, PostgreSQL, MySQL and SQL Server.

The warehouses are stand-ins: a recorder in place of the shared warehouse
writer (tested in test_destination_sql_and_replace.py) and of the merge loaders.
"""

from __future__ import annotations

import types

import duckdb
import pytest

from revoluzen_flow.connectors import jdbc
from revoluzen_flow.engine.bulk_load import registry
from revoluzen_flow.nodes import db_source
from revoluzen_flow.nodes.base import ExecutionContext
from revoluzen_flow.nodes.generic import GenericDestinationNode

ROWS = "SELECT 1 AS id, 'a' AS v"


def _run(sql=ROWS, **params):
    ctx = ExecutionContext(conn=duckdb.connect(), full_run=True)
    ctx.set_result("a", ctx.conn.sql(sql))
    GenericDestinationNode({"_input_step_ids": ["a"], "connector_type": "warehouse", **params}).execute(ctx)
    return ctx


@pytest.fixture
def warehouse(monkeypatch):
    wrote, merged = [], []

    def use(kind, **config):
        config = {"username": "u", **config}
        monkeypatch.setattr(db_source, "_get_connection_config", lambda *a, **k: (dict(config), kind))
        monkeypatch.setattr(jdbc, "_get_connection_config", lambda cid: (dict(config), kind))

    def insert(dialect, cfg, table, cols, rows, **extra):
        wrote.append((dialect, cfg.get("dataset"), table, list(cols), rows, extra))

    loader = types.SimpleNamespace(is_available=lambda: True, load=merged.append)
    monkeypatch.setattr(jdbc, "_basic_insert", insert)
    monkeypatch.setattr(registry, "get", lambda d: loader if d in ("snowflake", "bigquery", "redshift") else None)
    return types.SimpleNamespace(use=use, wrote=wrote, merged=merged)


def _step(**params):
    return {"connection_id": "c", "table_name": "orders", **params}


ALL = ["snowflake", "bigquery", "redshift", "databricks", "clickhouse"]


@pytest.mark.parametrize("kind", ALL)
def test_every_warehouse_the_form_offers_can_append(warehouse, kind):
    warehouse.use(kind)
    _run(**_step())  # the form shows Append when no mode is saved
    _run(**_step(write_mode="append"))
    _run(connection_id="c", table="orders")
    assert warehouse.wrote == [(kind, None, "orders", ["id", "v"], [(1, "a")], {})] * 3


@pytest.mark.parametrize("params", [
    {"write_mode": "overwrite"},
    {"table_name": "", "table": "orders", "mode": "truncate"},
])
@pytest.mark.parametrize("kind", ["snowflake", "redshift"])
def test_overwrite_replaces_the_rows(warehouse, kind, params):
    warehouse.use(kind)
    _run(**_step(**params))
    assert warehouse.wrote == [(kind, None, "orders", ["id", "v"], [(1, "a")], {"replace": True})]


@pytest.mark.parametrize("kind, params", [
    ("bigquery", {"write_mode": "overwrite"}),
    ("databricks", {"write_mode": "overwrite"}),
    ("clickhouse", {"write_mode": "overwrite"}),
    ("snowflake", {"table_name": "", "table": "orders", "mode": "create"}),
    ("snowflake", {"write_mode": "no_such_mode"}),
])
def test_a_mode_the_warehouse_does_not_have_is_refused(warehouse, kind, params):
    warehouse.use(kind)
    with pytest.raises(ValueError, match="write mode"):
        _run(**_step(**params))
    assert not warehouse.wrote and not warehouse.merged


def test_schema_mapping_and_sql_reach_the_writer(warehouse):
    warehouse.use("snowflake")
    _run(**_step(schema="sales", column_mappings={"id": "order_id"}, skipped_columns=["v"], pre_sql="DELETE FROM x;"))
    assert warehouse.wrote == [("snowflake", None, "sales.orders", ["order_id"], [(1,)], {"pre_sql": "DELETE FROM x"})]


@pytest.mark.parametrize("schema, dataset", [("public", "main"), ("sales", "sales")])
def test_the_postgres_default_schema_is_not_a_bigquery_dataset(warehouse, schema, dataset):
    """`public` is this step's default, which BigQuery does not have."""
    warehouse.use("bigquery", dataset="main")
    _run(**_step(schema=schema))
    assert warehouse.wrote[0][1:3] == (dataset, "orders")


@pytest.mark.parametrize("params", [
    {"write_mode": "upsert", "primary_keys": ["id"]},
    {"write_mode": "merge", "primary_keys": "id"},
    {"table_name": "", "table": "orders", "mode": "merge", "merge_key": "id"},
    {"table_name": "", "table": "orders", "mode": "merge", "merge_on": ["id"]},
])
@pytest.mark.parametrize("kind, schema", [("snowflake", "PUBLIC"), ("bigquery", ""), ("redshift", "public")])
def test_merge_uses_the_keys_picked_in_the_form(warehouse, params, kind, schema):
    warehouse.use(kind)
    _run(**_step(**params))
    [request] = warehouse.merged
    assert (request.conn_type, request.table, request.schema_name) == (kind, "orders", schema)
    assert (request.mode, request.primary_key, request.config["user"]) == ("merge", ["id"], "u")
    assert not warehouse.wrote


@pytest.mark.parametrize("sql, params, message", [
    (ROWS, {}, "requires Merge Key"),
    (ROWS, {"primary_keys": ["nope"]}, "not in"),
    ("SELECT NULL::INT AS id", {"primary_keys": ["id"]}, "empty merge key"),
    ("SELECT 1 AS id FROM range(2)", {"primary_keys": ["id"]}, "not unique"),
    (ROWS, {"primary_keys": ["id"], "pre_sql": "DELETE FROM t"}, "Pre-SQL"),
])
def test_a_merge_that_cannot_be_right_is_refused(warehouse, sql, params, message):
    warehouse.use("snowflake")
    with pytest.raises(ValueError, match=message):
        _run(sql, **_step(write_mode="merge", **params))
    assert not warehouse.merged


@pytest.mark.parametrize("kind", ["databricks", "clickhouse"])
def test_merge_without_a_loader_is_refused(warehouse, kind):
    warehouse.use(kind)
    with pytest.raises(ValueError, match="merge"):
        _run(**_step(write_mode="merge", primary_keys=["id"]))
    assert not warehouse.wrote


@pytest.mark.parametrize("params", [
    {"table_name": "t"},
    {"table": "t", "connection_string": "host:443/db"},
    {"table": "t", "credentials": {"user": "u"}},
])
def test_a_step_without_a_saved_connection_does_not_pretend_to_write(params):
    with pytest.raises(ValueError, match="saved connection"):
        _run(**params)


def test_the_templates_still_run_in_memory():
    ctx = _run(table="t", mode="append")
    assert ctx.conn.execute("SELECT id, v FROM t").fetchall() == [(1, "a")]


@pytest.mark.parametrize("mode", ["merge", "no_such_mode"])
def test_an_in_memory_mode_that_wrote_nothing_is_refused(mode):
    with pytest.raises(ValueError, match="write mode|needs a saved connection"):
        _run(table="t", mode=mode, merge_key="id")


@pytest.mark.parametrize("kind, wanted, append, merge", [
    ("snowflake", "", "orders", "SALES"), ("snowflake", "public", "public.orders", "PUBLIC"),
    ("redshift", "", "orders", "sales"), ("redshift", "public", "public.orders", "public"),
])
def test_append_and_merge_write_to_the_same_schema(warehouse, kind, wanted, append, merge):
    """Merge took `public` for "not set", and used the connection's schema."""
    warehouse.use(kind, schema="sales")
    _run(**_step(schema=wanted))
    _run(**_step(schema=wanted, write_mode="merge", primary_keys=["id"]))
    assert (warehouse.wrote[0][2], warehouse.merged[0].schema_name) == (append, merge)


@pytest.mark.parametrize("connector, keys, accepted", [
    ("warehouse", {"primary_keys": ["id"]}, True),
    ("warehouse", {"merge_key": "id"}, True),
    ("warehouse", {}, False),
    ("database", {"merge_on": ["id"]}, True),
    ("database", {"primary_keys": ["id"]}, False),  # the database step does not read it
])
def test_the_check_before_a_run_knows_the_forms_key_columns(connector, keys, accepted):
    from revoluzen_flow.ir.schema import Step, StepType, Workflow
    from revoluzen_flow.ir.validator import validate_workflow

    step = Step(id="out", type=StepType.DESTINATION,
                params={"connector_type": connector, "connection_id": "c", "table": "t", "mode": "merge", **keys})
    found = [e.message for e in validate_workflow(Workflow(steps=[step])) if "merge" in e.message.lower()]
    assert (found == []) is accepted


def test_bigquery_takes_dates_and_decimals(monkeypatch):
    """Its client sends JSON, which has neither: such a row stopped the write."""
    import datetime as dt
    import decimal
    import json

    from revoluzen_flow.connections import warehouse_clients

    said = []
    monkeypatch.setattr(warehouse_clients, "bigquery_client", lambda cfg: types.SimpleNamespace(
        project="p", insert_rows_json=lambda ref, rows: said.append((ref, json.loads(json.dumps(rows)))) or []))
    row = (1, dt.date(2026, 1, 2), dt.datetime(2026, 1, 2, 3, 4), decimal.Decimal("1.10"), b"a",
           [{"d": dt.date(2026, 1, 2)}])
    jdbc._basic_insert("bigquery", {"dataset": "d"}, "t", list("abcdef"), [row])
    assert said == [("p.d.t", [{"a": 1, "b": "2026-01-02", "c": "2026-01-02T03:04:00", "d": "1.10",
                                "e": "YQ==", "f": [{"d": "2026-01-02"}]}])]
