"""Keep the moment of a date with a time zone on its way to a database (2026-12-23).

DuckDB hands a TIMESTAMP WITH TIME ZONE to Python in the Flow server's own time
zone. PyMySQL and pyodbc then drop the offset, so MySQL and SQL Server were given
the server's local time and the result depended on where Flow ran.

Such a value is now written in UTC: into a MySQL DATETIME as it is, and into a
SQL Server DATETIMEOFFSET with the offset +00:00. A MySQL TIMESTAMP column is
different, because MySQL reads what it is given in the session's time zone.
"""
from __future__ import annotations

from datetime import datetime, time, timezone
from typing import Any

ZONED = "TIMESTAMP WITH TIME ZONE"
# Their Python drivers write a datetime without its offset.
OFFSET_DROPPED = ("mysql", "mssql", "synapse")


def has_zone(value: Any) -> bool:
    return isinstance(value, datetime) and value.tzinfo is not None


def utc_without_offset(value: datetime) -> datetime:
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def utc_rows(rows: list[tuple], conn_type: str) -> list[tuple]:
    """Rows with each date that has a time zone in UTC, for a driver that drops the offset."""
    if conn_type not in OFFSET_DROPPED or not any(has_zone(v) for row in rows for v in row):
        return rows
    return [tuple(utc_without_offset(v) if has_zone(v) else v for v in row) for row in rows]


def fetch_rows(relation: Any, conn: Any) -> list[tuple]:
    """``relation.fetchall()``, also for a date Python can't hold in local time.

    9999-12-31 23:59:59+00, a common "no end date", is already year 10000 on a
    server east of UTC, and fetching it failed with "date value out of range".
    That value comes in UTC, and the others in the server's time zone as always.
    DuckDB 2.0.1 and later return it as text instead of failing.
    """
    zoned = [str(t) == ZONED for t in relation.types]
    try:
        rows = relation.fetchall()
    except OverflowError:
        if not any(zoned):
            raise
    else:
        places = [i for i, is_zoned in enumerate(zoned) if is_zoned]
        if not places:
            return rows
        if not any(isinstance(row[i], str) for row in rows for i in places):
            return _fixed_offsets(rows, zoned)

    def column(name: str, is_zoned: bool) -> str:
        col = '"' + str(name).replace('"', '""') + '"'
        if not is_zoned:
            return col
        # make_timestamp gives NULL for an infinite date, so those are named here.
        return (f"CASE WHEN {col} IS NULL THEN NULL WHEN isfinite({col}) THEN make_timestamp(epoch_us({col})) "
                f"WHEN {col} > TIMESTAMPTZ '2000-01-01 00:00:00+00' THEN TIMESTAMP 'infinity' "
                f"ELSE TIMESTAMP '-infinity' END AS {col}")

    rows = relation.project(", ".join(map(column, relation.columns, zoned))).fetchall()
    try:
        import pytz
        local = pytz.timezone(conn.execute("SELECT current_setting('TimeZone')").fetchone()[0])
    except Exception:  # noqa: BLE001 — UTC is the same moment
        local = timezone.utc

    def value(v: Any, is_zoned: bool) -> Any:
        if not is_zoned or not isinstance(v, datetime):
            return v
        v = v.replace(tzinfo=timezone.utc)
        try:
            return v.astimezone(local)
        except OverflowError:
            return v

    return _fixed_offsets([tuple(map(value, row, zoned)) for row in rows], zoned)


def _fixed_offsets(rows: list[tuple], zoned: list[bool]) -> list[tuple]:
    """Rows whose dates with a time zone carry their offset, not the zone's name.

    DuckDB 2.0.1 and later use ``zoneinfo``. Python calls two dates of one such
    zone equal when their clocks show the same, so 05:30 and 06:30 UTC on the
    night the clocks go back in New York were one key, and a merge stopped.
    """
    def fixed(value: Any) -> Any:
        if not has_zone(value) or isinstance(value.tzinfo, timezone):
            return value
        return value.replace(tzinfo=timezone(value.utcoffset()), fold=0)

    return [tuple(fixed(v) if z else v for v, z in zip(row, zoned)) for row in rows]


def time_rows(cur: Any, conn_type: str, qtable: str | None, columns: list[str], rows: list[tuple],
              fast: bool = False) -> list[tuple]:
    """Rows whose times of day arrive whole in SQL Server (2026-12-23).

    pyodbc sends a ``time`` without its fraction, so 10:11:12.654321 was stored
    as 10:11:12. SQL Server reads it in full from text. In a column for a date
    with a time, the driver could add today's date. It is given 1900-01-01, which
    SQL Server itself uses.

    ``qtable`` is the quoted name, or None for a table that is about to be made.
    ``fast``: the rows go through fast_executemany, which wants one type for all
    of a column, and which writes no fraction for a whole second.
    """
    if conn_type != "mssql":
        return rows
    times = {i for i in range(len(columns)) if any(isinstance(row[i], time) for row in rows)}
    if not times:
        return rows
    kinds: dict[str, str] = {}
    if qtable:
        cur.execute("SELECT name, system_type_name FROM sys.dm_exec_describe_first_result_set(?, NULL, 0)",
                    (f"SELECT * FROM {qtable}",))
        kinds = {str(name).lower(): str(kind).lower().split("(")[0] for name, kind in cur.fetchall()}

    def fix(value: Any, kind: str) -> Any:
        # A time does not belong in a DATE. As text, SQL Server would store 1900-01-01.
        if not isinstance(value, time) or kind == "date":
            return value
        value = value.replace(tzinfo=None)
        if kind in ("datetime", "datetime2", "smalldatetime", "datetimeoffset"):
            moment = datetime.combine(datetime(1900, 1, 1), value)
            # DATETIME counts in 1/300 of a second, and finds a key again only as text.
            return moment.isoformat(timespec="milliseconds") if kind == "datetime" and not fast else moment
        if kind.endswith(("char", "text")) and not (value.microsecond or fast):
            return value  # as such columns already hold it
        return value.isoformat()

    given = {i: kinds.get(str(columns[i]).lower(), "") for i in times}
    return [tuple(fix(v, given[i]) if i in given else v for i, v in enumerate(row)) for row in rows]


def mysql_timestamp_rows(cur: Any, table_parts: list[str], columns: list[str], rows: list[tuple]) -> list[tuple]:
    """Rows whose dates with a time zone land right in MySQL TIMESTAMP columns.

    MySQL turns what such a column is given from the session's time zone into
    UTC, so UTC would be stored hours off on a server set to another zone.
    MySQL 8.0.19 and later take the offset with the value. Older ones and
    MariaDB don't, so the server itself puts the value into its session's time.
    Other columns are left for ``utc_rows``.
    """
    zoned = {i for i in range(len(columns)) if any(has_zone(row[i]) for row in rows)}
    if not zoned:
        return rows
    cur.execute(
        "SELECT column_name FROM information_schema.columns WHERE data_type = 'timestamp' "
        "AND table_name = %s AND table_schema = " + ("%s" if len(table_parts) > 1 else "DATABASE()"),
        (table_parts[-1], *table_parts[-2:-1]),
    )
    names = {str(r[0]).lower() for r in cur.fetchall()}
    targets = {i for i in zoned if str(columns[i]).lower() in names}
    if not targets:
        return rows

    moments = list({utc_without_offset(row[i]) for row in rows for i in targets if has_zone(row[i])})
    cur.execute("SELECT VERSION()")
    if _takes_offsets(str(cur.fetchone()[0])):
        given: dict[datetime, Any] = {m: m.isoformat(" ") + "+00:00" for m in moments}
    else:
        given = {}
        for start in range(0, len(moments), 500):
            part = moments[start:start + 500]
            cur.execute("SELECT " + ", ".join(["CONVERT_TZ(%s, '+00:00', @@session.time_zone)"] * len(part)), part)
            given.update(zip(part, cur.fetchone()))
    return [
        tuple(given[utc_without_offset(v)] if i in targets and has_zone(v) else v for i, v in enumerate(row))
        for row in rows
    ]


def _takes_offsets(version: str) -> bool:
    """Whether this server reads '2026-11-04 01:00:00+00:00' as a date with an offset."""
    if "mariadb" in version.lower():
        return False
    try:
        return tuple(int(p) for p in version.split("-")[0].split(".")[:3]) >= (8, 0, 19)
    except ValueError:
        return False
