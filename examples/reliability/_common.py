"""Shared setup for the reliability scripts.

Each script builds a throwaway Flow home in a temporary folder: a fresh
metadata database, a data folder and the same engine (WorkflowExecutor) the
server uses for a Run-button run. Nothing is sent anywhere and nothing
outside the temporary folder is touched.

The scripts drive the engine directly rather than through the web server, so
they need no account, no port and no browser. The server's Run button,
scheduler and backfill API all call this same executor.
"""

from __future__ import annotations

import csv
import hashlib
import os
import random
import sys
from dataclasses import dataclass
from datetime import date, timedelta

# Allow running from a source checkout without installing the package.
_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "backend"))
if os.path.isdir(os.path.join(_BACKEND, "revoluzen_flow")) and _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import duckdb  # noqa: E402

from revoluzen_flow.datastore.store import DataStore  # noqa: E402
from revoluzen_flow.engine.checkpoint_store import checkpoint_store  # noqa: E402
from revoluzen_flow.engine.executor import WorkflowExecutor  # noqa: E402
from revoluzen_flow.intelligence.schema_history import SchemaHistoryStore  # noqa: E402
from revoluzen_flow.storage.database import Database  # noqa: E402


@dataclass
class FlowHome:
    root: str
    data_dir: str
    db: Database
    datastore: DataStore

    def executor(self) -> WorkflowExecutor:
        return WorkflowExecutor(
            data_dir=self.data_dir,
            app_state={
                "data_dir": self.data_dir,
                "datastore": self.datastore,
                "schema_history_store": SchemaHistoryStore(db=self.db),
            },
        )

    def table_dir(self, name: str, schema: str = "default") -> str:
        return os.path.join(self.data_dir, "tables", "default", schema, name)


def open_home(root: str) -> FlowHome:
    """Open (or create) a Flow home under ``root``.

    Opening the same folder again from a new process gives that process the
    same metadata database and data folder, which is what a restart is.
    """
    data_dir = os.path.join(root, "data")
    os.makedirs(data_dir, exist_ok=True)
    db = Database(os.path.join(root, "flow.db"))
    checkpoint_store.set_db(db)
    return FlowHome(root=root, data_dir=data_dir, db=db, datastore=DataStore(db=db))


def write_orders_csv(path: str, rows: int, days: int = 7, seed: int = 7) -> None:
    """A deterministic orders file: same seed, same file, on any machine."""
    rnd = random.Random(seed)
    start = date(2026, 12, 1)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["order_id", "order_date", "customer", "amount"])
        for i in range(1, rows + 1):
            d = start + timedelta(days=(i - 1) % days)
            w.writerow([i, d.isoformat(), f"C{rnd.randint(1, 500):04d}", f"{rnd.uniform(5, 500):.2f}"])


def table_facts(table_dir: str, key: str = "order_id") -> dict:
    """Row count, distinct keys and a content hash of a managed table.

    Reads the Parquet parts the same way any reader would (``part-*``), so
    staging files left by an interrupted write are not counted.
    """
    parts = sorted(f for f in os.listdir(table_dir) if f.startswith("part-") and f.endswith(".parquet")) \
        if os.path.isdir(table_dir) else []
    if not parts:
        return {"rows": 0, "distinct_keys": 0, "hash": "", "parts": [], "other_files": []}
    glob = os.path.join(table_dir, "part-*.parquet").replace("\\", "/")
    con = duckdb.connect()
    try:
        rows, distinct = con.execute(
            f'SELECT COUNT(*), COUNT(DISTINCT "{key}") FROM read_parquet(\'{glob}\')'
        ).fetchone()
        # Order-independent content hash: hash every row, then hash the sorted list.
        digests = con.execute(
            f"SELECT md5(CAST(t AS VARCHAR)) AS h FROM read_parquet('{glob}') t ORDER BY h"
        ).fetchall()
    finally:
        con.close()
    h = hashlib.sha256("".join(d[0] for d in digests).encode()).hexdigest()[:16]
    others = sorted(f for f in os.listdir(table_dir) if f not in parts)
    return {"rows": rows, "distinct_keys": distinct, "hash": h, "parts": parts, "other_files": others}


class Checks:
    """Collects PASS/FAIL lines and sets the exit code."""

    def __init__(self) -> None:
        self.failed = 0

    def check(self, ok: bool, what: str, detail: str = "") -> None:
        mark = "PASS" if ok else "FAIL"
        if not ok:
            self.failed += 1
        print(f"  [{mark}] {what}" + (f"  ({detail})" if detail else ""))

    def finish(self) -> int:
        print()
        if self.failed:
            print(f"{self.failed} check(s) failed.")
            return 1
        print("All checks passed.")
        return 0
