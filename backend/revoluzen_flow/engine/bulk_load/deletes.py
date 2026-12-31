"""Deletes for a merge with a Tombstone Column (2026-12-31).

The merge writes the rows that are not flagged. The flagged ones are then
deleted by key, in a second transaction. A run that stops between the two
fails, and running it again finishes the work: both parts can be repeated.
"""

from __future__ import annotations

from typing import Any

#: Dialects whose loader connects through Python's database interface.
_CAN_DELETE = ("postgresql", "mssql", "snowflake", "redshift")
_KEYS_PER_STATEMENT = 1000  # SQL Server takes at most 2,100 values in one


def check_can_delete(dialect: str) -> None:
    if dialect not in _CAN_DELETE:
        raise ValueError(
            f"Warehouse Sink: Tombstone Column is not available for {dialect} connections, so nothing was "
            "written. Clear it, and delete those rows with an Execute SQL step.")


def split_deleted(ctx: Any, source: Any, flag: str, keys: list[str], *, keep_flag: bool) -> tuple[Any, list[dict]]:
    """The rows to write, and the keys of the rows to delete."""
    from revoluzen_flow.sinks.tombstone import tombstone_condition

    # One copy, so both parts see the same rows.
    table = ctx.scoped_name("__wh_sink_flagged")
    ctx.conn.register("__wh_sink_flagged_input", source)
    ctx.conn.execute(f'CREATE OR REPLACE TEMP TABLE "{table}" AS SELECT * FROM __wh_sink_flagged_input')
    rows = ctx.conn.sql(f'SELECT * FROM "{table}"')
    deleted = tombstone_condition(flag, str(rows.types[rows.columns.index(flag)]))

    def quoted(name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    gone = rows.filter(deleted).project(", ".join(map(quoted, keys))).fetchall()
    live = rows.filter(f"NOT {deleted}")
    if not keep_flag:
        live = live.project(", ".join(quoted(c) for c in rows.columns if c != flag))
    return live, [dict(zip(keys, row)) for row in gone]


def _parameter(value: Any, dialect: str) -> Any:
    """A key as the database compares it with a column of any type. As text,
    PostgreSQL reads it in the column's own type; a number would not compare
    with a text column."""
    if value is None or isinstance(value, (bytes, bytearray)):
        return value
    if dialect in ("postgresql", "redshift"):
        return str(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return value


def delete_rows(loader: Any, request: Any, keys: list[dict]) -> None:
    """Delete the rows with these keys from the table the merge wrote."""
    from importlib import import_module

    from revoluzen_flow.sinks.tombstone import build_delete_sql, flatten_delete_params

    dialect = request.conn_type
    columns = list(request.primary_key)
    conn = loader._connect(request.config)
    try:
        if hasattr(loader, "_target"):
            target = loader._target(conn, request)
        else:
            schema = request.schema_name or {"mssql": "dbo"}.get(dialect, "public")
            target = import_module(type(loader).__module__)._qualified_table(schema, request.table)
        cur = conn.cursor()
        size = max(1, _KEYS_PER_STATEMENT // len(columns))
        for start in range(0, len(keys), size):
            part = keys[start:start + size]
            params = [_parameter(v, dialect) for v in flatten_delete_params(part, columns)]
            cur.execute(build_delete_sql(dialect, "", columns, len(part), quoted_table=target), params)
        conn.commit()
    finally:
        conn.close()
