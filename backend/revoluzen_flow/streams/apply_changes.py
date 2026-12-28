"""Apply change rows to a database table by key (Database destination, 2026-11-13).

The Change Data Capture step (and a Kafka Source reading Debezium events)
gives rows with ``_op``: insert, update, delete, truncate or snapshot. The
Database destination's "Apply changes" mode makes the target table match:

* only the last change of each key counts, in the order the changes were made
  (``_seq``, else ``_lsn``, else ``_position``, else the order of the rows);
* an insert, update or snapshot row is written as Merge writes it, so it needs
  no unique index and means the same on every database. Table columns that the
  change rows do not have keep their values;
* a delete removes the key's row. A row inserted after its delete starts fresh:
  it takes nothing from the deleted one;
* a truncate empties the table; only changes after it count;
* columns PostgreSQL did not send because their large value did not change
  (``_unchanged``) are taken from an earlier change of the same row in the same
  batch when there is one, else left as they are in the table;
* the change columns themselves (``_op``, ``_table``, ``_seq`` ...) are not
  written to the table.

One destination writes one table, so the input may hold one source table's
changes only; with several, put a Filter on ``_table`` before each destination.
Running the same changes twice leaves the same table, which is what lets the
sources deliver a change twice after a failure.
"""

from __future__ import annotations

from typing import Any, Callable

CHANGE_COLUMNS = frozenset({
    "_op", "_table", "_lsn", "_seq", "_position", "_committed_at", "_txid", "_unchanged",
    "_kafka_topic", "_kafka_partition", "_kafka_offset", "_kafka_key", "_kafka_headers", "_kafka_timestamp",
})
_UPSERT = {"insert", "update", "snapshot", "read", "c", "u", "r"}
_DELETE = {"delete", "d"}
_TRUNCATE = {"truncate", "t"}


def data_columns(columns: list[str]) -> list[str]:
    return [c for c in columns if c not in CHANGE_COLUMNS]


def _with_earlier_values(row: tuple, earlier: tuple, index: dict[str, int], unchanged_at: int) -> tuple:
    """``row`` with the values it did not send taken from the row's earlier change."""
    unsent = [c for c in str(row[unchanged_at] or "").split(",") if c]
    if not unsent:
        return row
    still_unsent = set(str(earlier[unchanged_at] or "").split(","))
    out = list(row)
    for column in unsent:
        if column in index and column not in still_unsent:
            out[index[column]] = earlier[index[column]]
    out[unchanged_at] = ",".join(c for c in unsent if c in still_unsent)
    return tuple(out)


def apply_changes(
    cur: Any,
    quote: Callable[[str], str],
    qtable: str,
    columns: list[str],
    rows: list[tuple],
    keys: list[str],
    placeholder: str,
    ensure_table: Callable[[list[str]], None],
) -> dict:
    """Apply ``rows`` (with the change columns) to ``qtable``; returns counts."""
    if "_op" not in columns:
        raise ValueError(
            "DB Sink: Apply changes needs change rows, with an _op column (insert, update, "
            "delete). Put a Change Data Capture step, or a Kafka Source reading Debezium "
            "events, before this destination, or choose Merge."
        )
    if not keys:
        raise ValueError("DB Sink: Apply changes needs the key column(s) that identify a row (Merge Keys).")
    missing = [k for k in keys if k not in columns]
    if missing:
        raise ValueError(f"DB Sink: the key column(s) {missing} are not in this step's input.")
    index = {c: i for i, c in enumerate(columns)}
    if "_table" in index:
        tables = {r[index["_table"]] for r in rows if r[index["_table"]] is not None}
        if len(tables) > 1:
            raise ValueError(
                f"DB Sink: Apply changes writes one table, but the input holds changes for "
                f"{len(tables)} tables ({', '.join(sorted(map(str, tables))[:4])}). Add a Filter on "
                f"_table before this destination, one destination per table."
            )
    order = next((c for c in ("_seq", "_lsn", "_position") if c in index), None)
    numbered = list(enumerate(rows))
    if order is not None:
        numbered.sort(key=lambda item: (item[1][index[order]] is None, item[1][index[order]], item[0]))
    ops = [(str(r[index["_op"]] or "").lower(), r) for _n, r in numbered]

    # Only what follows the last truncate counts.
    last_truncate = max((i for i, (op, _r) in enumerate(ops) if op in _TRUNCATE), default=-1)
    emptied = last_truncate >= 0
    ops = ops[last_truncate + 1:]

    unknown = sorted({op for op, _r in ops if op not in _UPSERT | _DELETE | _TRUNCATE})
    if unknown:
        raise ValueError(f"DB Sink: Apply changes does not know the change kind(s) {unknown}.")

    unchanged_at = index.get("_unchanged")
    final: dict[tuple, tuple[str, tuple]] = {}
    was_deleted: set[tuple] = set()
    for op, row in ops:
        key = tuple(row[index[k]] for k in keys)
        if op in _DELETE:
            was_deleted.add(key)
        earlier = final.get(key)
        if unchanged_at is not None and op not in _DELETE and earlier and earlier[0] not in _DELETE:
            row = _with_earlier_values(row, earlier[1], index, unchanged_at)
        final[key] = (op, row)

    from revoluzen_flow.nodes.activities import _has_other_columns, _update_or_insert

    data = data_columns(columns)
    ensure_table(data)
    if emptied:
        cur.execute(f"DELETE FROM {qtable}")
    where = " AND ".join(f"{quote(k)} = {placeholder}" for k in keys)

    # A whole row is updated in place only when the table has more columns.
    in_place = bool(final) and _has_other_columns(cur, qtable, data)
    remove: list[tuple] = []           # keys whose row goes, also when it is inserted again
    whole: list[tuple] = []            # rows with a value for every column of the input
    partial: dict[tuple, list[tuple]] = {}  # columns sent -> rows
    for key, (op, row) in final.items():
        if op in _DELETE:
            remove.append(key)
            continue
        skip = set(str(row[unchanged_at] or "").split(",")) - {"", *keys} if unchanged_at is not None else set()
        if skip:
            kept = tuple(c for c in data if c not in skip)
            partial.setdefault(kept, []).append(tuple(row[index[c]] for c in kept))
            continue
        if key in was_deleted or not in_place:
            remove.append(key)
        whole.append(tuple(row[index[c]] for c in data))
    if remove:
        cur.executemany(f"DELETE FROM {qtable} WHERE {where}", remove)
    if whole and in_place:
        _update_or_insert(cur, quote, qtable, data, whole, keys, placeholder)
    elif whole:
        names = ", ".join(quote(c) for c in data)
        cur.executemany(
            f"INSERT INTO {qtable} ({names}) VALUES ({', '.join([placeholder] * len(data))})", whole,
        )
    # Rows PostgreSQL sent without some large values: update the row in place
    # so those values stay as the table holds them. Such a change is always an
    # update of a row that existed; if the table lacks it, it is inserted with
    # what was sent. Whether it is there is looked up: MySQL reports 0 updated
    # rows when the values were already the same, and the row was then inserted
    # a second time (2026-12-25).
    for kept, sent in partial.items():
        _update_or_insert(cur, quote, qtable, list(kept), sent, keys, placeholder)
    return {"deleted": sum(1 for op, _r in final.values() if op in _DELETE),
            "written": len(whole) + sum(map(len, partial.values())), "emptied": emptied}
