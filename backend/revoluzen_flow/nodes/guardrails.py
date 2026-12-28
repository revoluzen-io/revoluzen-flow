"""Source-node guardrails — file size and row count limits.

These checks run BEFORE DuckDB opens a file (size guard) and AFTER a
relation is produced (row guard).  The limits come from
``revoluzen_flow.runtime_config`` so they are mode-aware (dev is permissive,
prod enforces caps).

Why here and not in middleware?  Middleware sees HTTP request size, not
data-file size.  A node that reads from the local filesystem or a remote
object store bypasses request size entirely.  These guardrails sit at the
data boundary, right where the damage happens.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

# Stage 2.5b: duckdb only used for type annotations on cap_rows.
if TYPE_CHECKING:
    import duckdb

from revoluzen_flow import runtime_config

logger = logging.getLogger(__name__)


class SourceGuardrailError(Exception):
    """Raised when a source exceeds a configured limit."""


def check_file_size(file_path: str) -> None:
    """Raise if the file exceeds ``MAX_UPLOAD_MB``.

    Only enforced when the limit is > 0.  A limit of 0 means "no cap"
    (useful for dev boxes processing large sample data).
    """
    cap = runtime_config.MAX_UPLOAD_MB
    if cap <= 0:
        return
    try:
        size_mb = os.path.getsize(file_path) / (1024 * 1024)
    except OSError:
        return  # file missing → let DuckDB report the real error
    if size_mb > cap:
        raise SourceGuardrailError(
            f"File {os.path.basename(file_path)} is {size_mb:.1f} MB which "
            f"exceeds the {cap} MB limit. Reduce the file or raise "
            f"REVOLUZEN_FLOW_MAX_UPLOAD_MB (current: {cap})."
        )


def cap_rows(
    relation: duckdb.DuckDBPyRelation,
    *,
    label: str = "source",
    full_run: bool = False,
    limit: int | None = None,
) -> duckdb.DuckDBPyRelation:
    """Sample the relation in a preview; refuse one over the row limit.

    Two limits are checked in order:

    1. **Sample mode** (dev only, ``full_run=False``):
       Limits to ``DEV_SAMPLE_ROWS`` (default 1 M) for fast iteration.
       Skipped when ``full_run=True`` (explicit "Run Full" click) or
       when ``DEV_SAMPLE_ROWS`` is 0.

    2. **Row limit** (``MAX_SOURCE_ROWS``, off unless an administrator sets
       it): a source with more rows raises ``SourceGuardrailError``. It used
       to be a LIMIT, so a larger source lost its remaining rows while the run
       reported success (fixed 2026-12-23).
    """
    # ── Explicit preview cap ──────────────────────────────────────
    # An explicit `limit` is a Sample run asking for N rows and means it
    # literally: no IS_DEV gate, no 1,000,000 default. Without this the
    # block below never fired for a file source of ordinary size, so a
    # Sample run read the whole file and differed from a full run by
    # nothing at all.
    if limit is not None and limit > 0 and not full_run:
        try:
            logger.info("guardrails: %s — preview cap, limiting to %s rows", label, f"{limit:,}")
            return relation.limit(limit)
        except Exception:  # noqa: BLE001
            logger.warning("guardrails: could not apply preview cap to %s", label)

    # ── Sample mode (dev preview) ─────────────────────────────────
    sample = runtime_config.DEV_SAMPLE_ROWS
    if sample > 0 and runtime_config.IS_DEV and not full_run:
        try:
            logger.info(
                "guardrails: %s — dev sample mode, limiting to %s rows",
                label, f"{sample:,}",
            )
            relation = relation.limit(sample)
        except Exception:
            logger.warning(
                "guardrails: could not apply dev sample to %s", label,
            )

    # ── Row limit: refuse, never cut ──────────────────────────────
    cap = runtime_config.MAX_SOURCE_ROWS
    if cap > 0:
        # Counts no further than one row past the limit.
        found = relation.limit(cap + 1).aggregate("count(*)").fetchall()[0][0]
        if found > cap:
            raise SourceGuardrailError(
                f"{label}: this source has more than {cap:,} rows, the limit set on this install. "
                f"The run stopped so that no rows are left out. Read less data, or raise "
                f"REVOLUZEN_FLOW_MAX_SOURCE_ROWS (0 = no limit)."
            )
    return relation


def is_sample(ctx) -> bool:
    """True for a run that may stop reading early: a preview, or not a full run.

    Any other run must read everything or fail."""
    return bool(getattr(ctx, "preview_mode", False)) or not getattr(ctx, "full_run", True)


def check_merge_keys(relation, keys: list[str], *, label: str) -> None:
    """Refuse a merge whose keys cannot identify a row.

    `NULL = NULL` is never true in SQL, so a row with an empty key matches
    nothing and is added again by every run. Two rows with one key leave it
    to the database which of them stays."""
    missing = [k for k in keys if k not in relation.columns]
    if missing:
        raise ValueError(f"{label}: the key column(s) {missing} are not in this step's input.")
    quoted = ['"' + k.replace('"', '""') + '"' for k in keys]
    empty = relation.filter(" OR ".join(f"{q} IS NULL" for q in quoted)).aggregate("count(*)").fetchall()[0][0]
    if empty:
        raise ValueError(
            f"{label}: {empty:,} row(s) have an empty merge key {keys}, so they can't be matched to the rows "
            f"already in the table. Fill or filter them before the write."
        )
    total = relation.aggregate("count(*)").fetchall()[0][0]
    if relation.project(", ".join(quoted)).distinct().aggregate("count(*)").fetchall()[0][0] != total:
        raise ValueError(f"{label}: merge keys {keys} are not unique in this batch; deduplicate before the write.")


def file_size_info(file_path: str) -> dict:
    """Return file-size metadata + volume tier for UX display.

    Called by source-node config panels (and the pre-execution check API)
    to show the user what they're about to process — before execution
    starts.  Returns a dict safe for JSON serialisation::

        {
            "file_path": "/data/sales.csv",
            "size_bytes": 2_147_483_648,
            "size_label": "2.0 GB",
            "tier": "caution",
            "tier_label": "Large — spill-to-disk active",
            "tier_color": "amber",
            "warning": "...",            # only present for caution+
            "scale_up_hint": "..."       # only present for warn/exceeds
        }
    """
    try:
        size_bytes = os.path.getsize(file_path)
    except OSError:
        return {"file_path": file_path, "size_bytes": 0, "size_label": "unknown"}

    # Human-readable size
    if size_bytes < 1024 * 1024:
        size_label = f"{size_bytes / 1024:.1f} KB"
    elif size_bytes < 1024 * 1024 * 1024:
        size_label = f"{size_bytes / (1024 * 1024):.1f} MB"
    else:
        size_label = f"{size_bytes / (1024 * 1024 * 1024):.1f} GB"

    tier = runtime_config.volume_tier(size_bytes)
    result: dict = {
        "file_path": file_path,
        "size_bytes": size_bytes,
        "size_label": size_label,
        "tier": tier["tier"],
        "tier_label": tier["label"],
        "tier_color": tier["color"],
    }
    if "warning" in tier:
        result["warning"] = tier["warning"]

    # Scale-up hint for large workloads
    if tier["tier"] in ("warn", "exceeds"):
        result["scale_up_hint"] = (
            "This workload exceeds Revoluzen Flow's single-node comfort zone. "
            "Consider a distributed execution engine for this volume."
        )
    return result
