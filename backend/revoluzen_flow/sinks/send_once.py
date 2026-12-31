"""Send each row only once: the ``idempotency_key`` setting of the destinations
that send messages (2026-12-31).

A destination that sends a message cannot take it back, so a second run used
to send every row again. With a key such as ``{order_id}``, the step leaves out
the rows whose key it already sent, and remembers the rest once they are sent.

The memory is per pipeline and step (``dedupe_store.py``). It is written after
the send, so a run that stops between the two sends those rows again: this
avoids repeats, it cannot rule them out.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from revoluzen_flow.sinks.dedupe_store import get_dedupe_store
from revoluzen_flow.sinks.idempotency_helper import _PLACEHOLDER_RE, compute_row_hash

logger = logging.getLogger(__name__)

DEFAULT_DAYS = 30
#: Rows sent before they are remembered. A failure part-way repeats at most these.
CHUNK = 1000

SEND_ONCE_PARAMS = [
    {
        "name": "idempotency_key", "type": "text", "label": "Send Each Row Once, by Key",
        "tier": "optional", "placeholder": "{order_id}",
        "description": (
            "Optional. Column names in braces that identify a row, such as {order_id} or "
            "{customer_id}|{day}. A row whose key this step already sent is left out, also in a "
            "retry or a backfill. Empty: every run sends every row."
        ),
    },
    {
        "name": "idempotency_ttl_days", "type": "number", "label": "Remember Sent Rows (days)",
        "tier": "optional", "default": DEFAULT_DAYS,
        "description": "After this many days a row with the same key is sent again.",
    },
]


class SendOnce:
    """What one run of a destination may still send."""

    def __init__(self, ctx: Any, params: dict, columns: list[str], who: str):
        self.key = str(params.get("idempotency_key") or "").strip()
        self.who = who
        self._pipeline = getattr(ctx, "workflow_id", None) or ""
        self._step = str(params.get("_step_id") or "")
        self._columns: list[str] = []
        if not self.key:
            return
        self._columns = _PLACEHOLDER_RE.findall(self.key)
        if not self._columns:
            # One fixed text is the same key for every row: only one would be sent.
            raise ValueError(
                f"{who}: 'Send Each Row Once, by Key' names no column, so nothing was sent. "
                "Put a column name in braces, such as {order_id}.")
        missing = [c for c in self._columns if c not in columns]
        if missing:
            raise ValueError(
                f"{who}: 'Send Each Row Once, by Key' names {', '.join(missing)}, which is not in this "
                f"step's input, so nothing was sent. Columns: {', '.join(columns)}.")
        days = params.get("idempotency_ttl_days")
        try:
            self._ttl = int(float(DEFAULT_DAYS if days in (None, "") else days) * 86400)
        except (TypeError, ValueError):
            self._ttl = 0
        if self._ttl <= 0:
            raise ValueError(f"{who}: 'Remember Sent Rows (days)' must be a number above 0. Nothing was sent.")

    @property
    def active(self) -> bool:
        return bool(self.key)

    def _hash(self, row: dict) -> str:
        """The row's key, or "" for a row whose key columns are all empty: it
        has nothing to be recognised by, so it is always sent."""
        if all(row.get(c) in (None, "") for c in self._columns):
            return ""
        return compute_row_hash(row, self.key)

    def unsent(self, records: list[dict]) -> list[int]:
        """Positions of the rows to send: not sent before, and one for each key."""
        if not self.active:
            return list(range(len(records)))
        store, seen, out = get_dedupe_store(), set(), []
        for i, row in enumerate(records):
            key = self._hash(row)
            if key:
                if key in seen or store.seen(self._pipeline, self._step, key):
                    continue
                seen.add(key)
            out.append(i)
        if len(out) < len(records):
            logger.info("%s: %d of %d rows were sent before and are left out (pipeline=%s step=%s)",
                        self.who, len(records) - len(out), len(records), self._pipeline, self._step)
        return out

    def remember(self, records: list[dict]) -> None:
        """Call this once these rows are sent."""
        if self.active:
            get_dedupe_store().record_many(
                self._pipeline, self._step, [k for k in map(self._hash, records) if k], self._ttl)

    def send(self, records: list[dict], send: Callable[[list[dict]], Any]) -> None:
        """Send the rows that were not sent before. With a key they go in
        chunks, so a failure part-way does not forget what already went out."""
        if not self.active:
            send(records)
            return
        rows = [records[i] for i in self.unsent(records)]
        for start in range(0, len(rows), CHUNK):
            chunk = rows[start:start + CHUNK]
            send(chunk)
            self.remember(chunk)
