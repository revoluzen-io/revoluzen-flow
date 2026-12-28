"""Apply changes on a table with more columns than the change rows (2026-12-25).

Inserts and updates deleted the key's row and inserted it again, so every column
the change rows do not have went back to its default or to empty. An update now
keeps them; a row that was deleted and inserted again starts fresh.

SQLite always runs. The other databases run when REVOLUZEN_FLOW_TEST_DBS is set
(see test_merge_some_columns.py).
"""

import duckdb
import pytest
from tests.test_merge_some_columns import PLAIN, STRICT, _values, db, every  # noqa: F401

from revoluzen_flow.nodes.activities import DbSinkNode
from revoluzen_flow.nodes.base import ExecutionContext

COLUMNS = "id, a, _op, _seq"
OLD = "INSERT INTO {t} VALUES (1, 'one', 'open')"


def _apply(database, *rows, columns=COLUMNS, keys=("id",)):
    database.merge(_values(*rows, columns=columns), keys, mode="apply_changes")


@every
@pytest.mark.parametrize("op", ["update", "snapshot", "insert"])
def test_columns_the_changes_do_not_have_keep_their_values(db, op):  # noqa: F811
    # An insert of a row that is there is one delivered twice, not a new row.
    db.sql(PLAIN, OLD, "INSERT INTO {t} VALUES (2, 'two', 'closed')")
    _apply(db, f"(1, 'ONE', '{op}', 0)", "(3, 'three', 'insert', 1)")
    assert db.rows() == [(1, "ONE", "open"), (2, "two", "closed"), (3, "three", "new")]


@every
def test_a_required_column_the_changes_do_not_have(db):  # noqa: F811
    db.sql(STRICT, "INSERT INTO {t} VALUES (1, 'one', 'open', 7)")
    _apply(db, "(1, 'ONE', 'update', 0)")
    assert db.rows("id, a, b, must") == [(1, "ONE", "open", 7)]


@every
@pytest.mark.parametrize("after", [[], ["(1, 'last', 'update', 3)"]], ids=["insert", "insert_update"])
def test_an_insert_after_a_delete_starts_fresh(db, after):  # noqa: F811
    db.sql(PLAIN, OLD)
    _apply(db, "(1, 'x', 'update', 0)", "(1, NULL, 'delete', 1)", "(1, 'last', 'insert', 2)", *after)
    assert db.rows() == [(1, "last", "new")]


@every
def test_a_delete_in_an_earlier_run_starts_fresh_too(db):  # noqa: F811
    db.sql(PLAIN, OLD)
    _apply(db, "(1, NULL, 'delete', 0)")
    assert db.rows() == []
    _apply(db, "(1, 'again', 'insert', 1)")
    assert db.rows() == [(1, "again", "new")]


@every
def test_after_a_truncate_every_row_starts_fresh(db):  # noqa: F811
    db.sql(PLAIN, OLD, "INSERT INTO {t} VALUES (2, 'two', 'closed')")
    _apply(db, "(2, 'x', 'update', 0)", "(NULL, NULL, 'truncate', 1)", "(1, 'ONE', 'insert', 2)")
    assert db.rows() == [(1, "ONE", "new")]


@every
def test_the_last_change_wins_and_the_same_changes_again_change_nothing(db):  # noqa: F811
    db.sql(PLAIN, OLD, "INSERT INTO {t} VALUES (2, 'two', 'closed')")
    for _ in range(2):
        _apply(db, "(1, 'last', 'update', 5)", "(1, 'first', 'update', 1)", "(2, 'x', 'delete', 6)",
               "(3, 'three', 'insert', 7)")
        assert db.rows() == [(1, "last", "open"), (3, "three", "new")]


@every
def test_a_unique_value_moves_from_one_row_to_another(db):  # noqa: F811
    db.sql(PLAIN.replace("a VARCHAR(20)", "a VARCHAR(20) UNIQUE"),
           OLD, "INSERT INTO {t} VALUES (2, 'two', 'closed')", "INSERT INTO {t} VALUES (3, 'three', 'closed')")
    _apply(db, "(1, 'free', 'update', 0)", "(2, 'one', 'update', 1)", "(3, NULL, 'delete', 2)",
           "(4, 'three', 'insert', 3)")
    assert db.rows() == [(1, "free", "open"), (2, "one", "closed"), (4, "three", "new")]


# ── Values PostgreSQL did not send (_unchanged) ─────────────────────────────

PARTIAL = "id, a, big, _op, _seq, _unchanged"


@every
@pytest.mark.parametrize("key", ["", " PRIMARY KEY"], ids=["no_index", "primary_key"])
def test_a_partial_update_delivered_twice_is_written_once(db, key):  # noqa: F811
    # MySQL reports 0 updated rows when the row already has the values. That was
    # read as "no such row", and the row was inserted again.
    db.sql(f"CREATE TABLE {{t}} (id INT NOT NULL{key}, a VARCHAR(20), big VARCHAR(20), b VARCHAR(20) DEFAULT 'new')",
           "INSERT INTO {t} VALUES (1, 'one', 'large', 'open')")
    for _ in range(2):
        _apply(db, "(1, 'ONE', NULL, 'update', 0, 'big')", columns=PARTIAL)
        assert db.rows("id, a, big, b") == [(1, "ONE", "large", "open")]


@every
def test_whole_and_partial_updates_together(db):  # noqa: F811
    db.sql("CREATE TABLE {t} (id INT, a VARCHAR(20), big VARCHAR(20), b VARCHAR(20) DEFAULT 'new')",
           "INSERT INTO {t} VALUES (1, 'one', 'large', 'open')", "INSERT INTO {t} VALUES (2, 'two', 'large', 'open')",
           "INSERT INTO {t} VALUES (3, 'three', 'large', 'open')")
    _apply(db, "(1, 'ONE', NULL, 'update', 0, 'big')", "(2, NULL, 'LARGE', 'update', 1, 'a')",
           "(3, 'THREE', 'LARGE', 'update', 2, '')", "(4, 'four', NULL, 'update', 3, 'big')", columns=PARTIAL)
    assert db.rows("id, a, big, b") == [(1, "ONE", "large", "open"), (2, "two", "LARGE", "open"),
                                        (3, "THREE", "LARGE", "open"), (4, "four", None, "new")]

@every
def test_an_insert_and_a_partial_update_in_one_run_keep_the_large_value(db):  # noqa: F811
    # The insert's value was lost: only the update, which lacks it, was written.
    db.sql("CREATE TABLE {t} (id INT, a VARCHAR(20), big VARCHAR(20), b VARCHAR(20) DEFAULT 'new')")
    _apply(db, "(1, 'one', 'large', 'insert', 0, '')", "(1, 'ONE', NULL, 'update', 1, 'big')",
           "(2, 'x', 'old', 'insert', 2, '')", "(2, NULL, NULL, 'delete', 3, '')",
           "(2, 'y', NULL, 'insert', 4, '')", columns=PARTIAL)
    assert db.rows("id, a, big, b") == [(1, "ONE", "large", "new"), (2, "y", None, "new")]


def test_apply_changes_inside_the_run():
    ctx = ExecutionContext(duckdb.connect())
    ctx.conn.execute("CREATE TABLE t (id INT, a VARCHAR, b VARCHAR DEFAULT 'new')")
    ctx.conn.execute("INSERT INTO t VALUES (1, 'one', 'open'), (2, 'two', 'open'), (3, 'three', 'open')")
    ctx.set_result("a", ctx.conn.sql(_values(
        "(1, 'ONE', 'update', 0)", "(2, NULL, 'delete', 1)", "(2, 'TWO', 'insert', 2)", "(3, NULL, 'delete', 3)",
        columns=COLUMNS)))
    DbSinkNode({"_input_step_ids": ["a"], "table": "t", "mode": "apply_changes", "merge_on": ["id"]}).execute(ctx)
    assert ctx.conn.execute("SELECT * FROM t ORDER BY id").fetchall() == [(1, "ONE", "open"), (2, "TWO", "new")]
