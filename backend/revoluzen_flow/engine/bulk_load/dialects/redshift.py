"""Redshift bulk-load via S3 staging + COPY FROM.

Why Redshift:
  * Redshift's recommended bulk-load path is COPY from S3 (or other
    cloud storage). Row-by-row INSERT is 100-1000× slower at >10k rows.
  * The COPY command supports Parquet directly with column projection +
    type inference, no manual schema mapping.

Pipeline:
  1. Write rows to a local Parquet under `<staging_dir>/<uuid>.parquet`.
  2. Upload to `s3://<staging_bucket>/<staging_prefix>/<uuid>.parquet`
     using boto3.
  3. `COPY <target> FROM 's3://...' IAM_ROLE '<arn>' FORMAT AS PARQUET`
     OR `CREDENTIALS 'aws_access_key_id=...;aws_secret_access_key=...'`
     for non-IAM-role environments.
  4. Mode='merge' loads into a staging table, then runs a transactional
     DELETE + INSERT (Redshift has no native MERGE pre-RA3.14). When the
     input lacks some of the table's columns, UPDATE + INSERT. The other
     modes use the staging table too when the input's columns are not the
     table's columns in the table's order: COPY of Parquet goes by position.
     Mode='create' replaces the table with one that has the input's columns
     and types; an append makes the table when there is none.
  5. `DELETE FROM s3://<staging_bucket>/<key>` after success.

Optional dependencies: `redshift-connector` (or `psycopg2-binary` —
Redshift speaks the Postgres wire protocol) + `boto3` for the S3
upload + `pyarrow` for the Parquet writer.

Connection config keys (from Revoluzen Flow `connections` store):
  host, port (default 5439), database, username (or user), password, ssl,
  staging_bucket (required), staging_prefix (default 'revoluzen_flow_bulk/'),
  iam_role_arn (required: COPY of Parquet takes no other sign-in),
  region, aws_access_key_id, aws_secret_access_key (for the upload; without
  them boto3 uses the AWS sign-in of the computer Flow runs on).
"""

from __future__ import annotations

from revoluzen_flow.common.duckdb_compat import fetch_scalar
import logging
import os
import tempfile
import time
import uuid
from typing import Any, Optional

from ..registry import register
from ..types import (
    BulkLoaderNotAvailable,
    BulkLoadRequest,
    BulkLoadResult,
)

logger = logging.getLogger(__name__)


def _try_import_drivers():
    """Need a Redshift wire driver, boto3, and pyarrow. Returns
    (db_driver_module, boto3_module) or (None, None)."""
    try:
        import boto3  # type: ignore[import-not-found]
        import pyarrow  # noqa: F401
    except ImportError:
        return None, None
    # Prefer redshift-connector; fall back to psycopg2 (Redshift speaks PG wire).
    try:
        import redshift_connector  # type: ignore[import-not-found]
        return redshift_connector, boto3
    except ImportError:
        pass
    try:
        import psycopg2  # type: ignore[import-not-found]
        return psycopg2, boto3
    except ImportError:
        return None, None


def _quote_ident(name: str) -> str:
    """Redshift identifier: double-quoted, internal quotes doubled."""
    return '"' + str(name).replace('"', '""') + '"'


def _qualified_table(schema_name: str, table: str) -> str:
    parts = table.split(".")
    if len(parts) == 1:
        return f"{_quote_ident(schema_name)}.{_quote_ident(parts[0])}"
    return ".".join(_quote_ident(p) for p in parts)


def _same_columns(cur, target: str, columns: list[str]) -> bool:
    """Whether the table has these columns, in this order. Redshift ignores the
    case of names unless told otherwise."""
    cur.execute(f"SELECT * FROM {target} WHERE 1 = 0")
    held = [d[0].decode() if isinstance(d[0], bytes) else str(d[0]) for d in cur.description]
    cur.fetchall()
    return [c.casefold() for c in held] == [c.casefold() for c in columns]


_TEXT_BYTES = 65535
_TEXT = f"VARCHAR({_TEXT_BYTES})"  # Redshift makes TEXT 256 characters
_NEW_TYPES = {
    "BOOLEAN": "BOOLEAN", "TINYINT": "SMALLINT", "UTINYINT": "SMALLINT", "SMALLINT": "SMALLINT",
    "USMALLINT": "INTEGER", "INTEGER": "INTEGER", "UINTEGER": "BIGINT", "BIGINT": "BIGINT",
    "UBIGINT": "DECIMAL(20,0)", "HUGEINT": "DECIMAL(38,0)", "UHUGEINT": "DECIMAL(38,0)",
    "FLOAT": "REAL", "DOUBLE": "DOUBLE PRECISION", "DATE": "DATE",
    "TIMESTAMP": "TIMESTAMP", "TIMESTAMP_S": "TIMESTAMP", "TIMESTAMP_MS": "TIMESTAMP", "TIMESTAMP_NS": "TIMESTAMP",
}


def _new_column(name: str, duck_type: str) -> tuple[str, str, str]:
    """For a column of a table that is made here: what goes into the Parquet
    file, the staging table's type, and what goes into the new table. COPY of
    Parquet has no type for a time, or for a timestamp with a time zone."""
    col, kind = _quote_ident(name), str(duck_type).upper()
    base = kind.split("(")[0]
    if kind.endswith("]") or base in ("STRUCT", "MAP", "UNION"):
        return f"CAST(to_json({col}) AS VARCHAR)", _TEXT, col
    if base == "DECIMAL":
        return col, kind, col
    if base in _NEW_TYPES:
        return f"CAST({col} AS {_NEW_TYPES[base]})", _NEW_TYPES[base], col
    if kind == "TIMESTAMP WITH TIME ZONE":
        utc = f"{col} AT TIME ZONE 'UTC'"
        return utc, "TIMESTAMP", utc
    if kind == "TIME":
        return f"CAST({col} AS VARCHAR)", "VARCHAR(16)", f"CAST({col} AS TIME)"
    if kind == "BLOB":
        return col, "VARBYTE(1024000)", col
    return f"CAST({col} AS VARCHAR)", _TEXT, col


class RedshiftBulkLoader:
    """Redshift COPY-from-S3 bulk loader."""

    dialect = "redshift"
    method = "COPY FROM s3 (Parquet)"

    def is_available(self) -> bool:
        db, s3 = _try_import_drivers()
        return db is not None and s3 is not None

    def _connect(self, config: dict[str, Any]):
        # The saved connection's sign-in, the same as for every other Redshift
        # step (2026-12-25). No time limit: a COPY can take long.
        from revoluzen_flow.connections.warehouse_clients import redshift_connect
        return redshift_connect(config, timeout=None)

    def _s3_client(self, config: dict[str, Any]):
        _, boto3 = _try_import_drivers()
        if boto3 is None:
            raise BulkLoaderNotAvailable("redshift dialect requires boto3")
        s3_kwargs: dict[str, Any] = {}
        if config.get("region"):
            s3_kwargs["region_name"] = config["region"]
        if config.get("aws_access_key_id") and config.get("aws_secret_access_key"):
            s3_kwargs["aws_access_key_id"] = config["aws_access_key_id"]
            s3_kwargs["aws_secret_access_key"] = config["aws_secret_access_key"]
        return boto3.client("s3", **s3_kwargs)

    def _is_missing(self, config: dict[str, Any], request: BulkLoadRequest) -> bool:
        parts = request.table.split(".")
        if len(parts) > 2:
            return False  # a table of another database: not listed here
        schema = parts[0] if len(parts) == 2 else request.schema_name or "public"
        name, schema = (p.replace("'", "''") for p in (parts[-1], schema))
        conn = self._connect(config)
        try:
            cur = conn.cursor()
            cur.execute("SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                        f"WHERE lower(c.relname) = lower('{name}') AND lower(n.nspname) = lower('{schema}')")
            missing = not cur.fetchall()
            cur.close()
            return missing
        finally:
            conn.close()

    def _make_table(self, cur, target: str, s3_url: str, config: dict[str, Any], new: list, *, replace: bool) -> None:
        """Make the table from the staged rows. All in one transaction: when a
        statement fails, a table that was there stays as it was."""
        stage_q = _quote_ident(f"revoluzen_flow_stage_{uuid.uuid4().hex[:8]}")
        defs = ", ".join(f"{_quote_ident(name)} {kind}" for name, (_, kind, _) in new)
        cols = ", ".join(f"{final} AS {_quote_ident(name)}" for name, (_, _, final) in new)
        cur.execute(f"CREATE TEMP TABLE {stage_q} ({defs})")
        cur.execute(self._build_copy_sql(stage_q, s3_url, config))
        if replace:
            cur.execute(f"DROP TABLE IF EXISTS {target}")
        cur.execute(f"CREATE TABLE {target} AS SELECT {cols} FROM {stage_q}")
        cur.execute(f"DROP TABLE {stage_q}")

    def _write_parquet(self, request: BulkLoadRequest, staging_dir: str, new: list | None = None) -> tuple[str, int, int]:
        """Write rows to a Parquet file. Returns (path, row_count, bytes)."""
        rel = request.relation
        if rel is None:
            raise ValueError("redshift: BulkLoadRequest.relation is required")
        if new:
            rel = rel.project(", ".join(f"{value} AS {_quote_ident(name)}" for name, (value, _, _) in new))
            texts = [name for name, (_, kind, _) in new if kind == _TEXT]
            if texts:
                sizes = rel.aggregate(", ".join(f"max(strlen({_quote_ident(name)}))" for name in texts)).fetchall()[0]
                for name, size in zip(texts, sizes):
                    if (size or 0) > _TEXT_BYTES:
                        raise ValueError(f"Column '{name}' has a value of {size:,} bytes. A text column that Flow makes "
                                         f"in Redshift holds {_TEXT_BYTES:,} bytes. Shorten the value, or make the "
                                         "table yourself.")
        path = os.path.join(staging_dir, f"{uuid.uuid4().hex}.parquet")
        rel.write_parquet(path, compression=request.compression or "zstd")
        try:
            rc = fetch_scalar(rel.count("*"))
        except Exception:
            rc = 0
        size = os.path.getsize(path) if os.path.exists(path) else 0
        return path, int(rc), int(size)

    def _build_copy_sql(self, target: str, s3_url: str, config: dict[str, Any]) -> str:
        """Compose the COPY statement. For Parquet, Redshift takes a role only."""
        def text(value: str) -> str:
            return "'" + value.replace("'", "''") + "'"
        return (f"COPY {target} FROM {text(s3_url)} "
                f"IAM_ROLE {text(str(config['iam_role_arn']).strip())} FORMAT AS PARQUET")

    # ── Public load() ───────────────────────────────────────────────

    def load(self, request: BulkLoadRequest) -> BulkLoadResult:
        config = request.config
        bucket = str(config.get("staging_bucket") or "").strip().removeprefix("s3://").strip("/")
        if not bucket:
            raise ValueError("Redshift is loaded through an S3 bucket. Fill in S3 Staging Bucket on the connection.")
        if not str(config.get("iam_role_arn") or "").strip():
            raise ValueError("Redshift reads the S3 bucket with a role. Fill in IAM Role ARN on the connection.")
        if bool(config.get("aws_access_key_id")) != bool(config.get("aws_secret_access_key")):
            raise ValueError("Fill in both AWS Access Key ID and AWS Secret Access Key on the Redshift "
                             "connection, or neither.")
        prefix = (str(config.get("staging_prefix") or "").strip().strip("/") or "revoluzen_flow_bulk") + "/"

        staging_dir = request.staging_dir or tempfile.gettempdir()
        os.makedirs(staging_dir, exist_ok=True)

        target = _qualified_table(request.schema_name or "public", request.table)
        start = time.monotonic()

        replace = request.mode == "create"
        new = None
        if replace or request.mode == "append" and self._is_missing(config, request):
            # Create used to add the rows to the table that was there (2026-12-25).
            new = [(str(c), _new_column(str(c), t)) for c, t in zip(request.relation.columns, request.relation.types)]

        parquet_path, row_count, bytes_written = self._write_parquet(request, staging_dir, new)
        s3_key = f"{prefix}{os.path.basename(parquet_path)}"
        s3_url = f"s3://{bucket}/{s3_key}"

        s3 = self._s3_client(config)
        s3.upload_file(parquet_path, bucket, s3_key)

        conn = self._connect(config)
        try:
            cur = conn.cursor()
            try:
                if request.mode == "merge" and not request.primary_key:
                    raise ValueError("redshift: mode='merge' requires primary_key")
                columns = [str(c) for c in request.relation.columns]
                if new:
                    self._make_table(cur, target, s3_url, config, new, replace=replace)
                elif request.mode == "merge" or not _same_columns(cur, target, columns):
                    from revoluzen_flow.nodes.activities import _has_other_columns

                    # Redshift refuses a schema name on a temporary table. The staging
                    # table has the input's columns, in its order: COPY of Parquet goes
                    # by position and needs the same number of columns (2026-12-25).
                    stage_q = _quote_ident(f"revoluzen_flow_stage_{uuid.uuid4().hex[:8]}")
                    cols = ", ".join(_quote_ident(c) for c in columns)
                    try:
                        cur.execute(f"CREATE TEMP TABLE {stage_q} AS SELECT {cols} FROM {target} WHERE 1 = 0")
                        cur.execute(self._build_copy_sql(stage_q, s3_url, config))
                        if request.mode == "merge":
                            on_clause = " AND ".join(
                                f"{target}.{_quote_ident(k)} = {stage_q}.{_quote_ident(k)}"
                                for k in request.primary_key
                            )
                            if _has_other_columns(cur, target, columns):
                                # DELETE + INSERT would reset the columns that are not in the input.
                                sets = ", ".join(f"{_quote_ident(c)} = {stage_q}.{_quote_ident(c)}"
                                                 for c in columns if c not in request.primary_key)
                                if sets:
                                    cur.execute(f"UPDATE {target} SET {sets} FROM {stage_q} WHERE {on_clause}")
                                cur.execute(f"DELETE FROM {stage_q} USING {target} WHERE {on_clause}")
                            else:
                                cur.execute(f"DELETE FROM {target} USING {stage_q} WHERE {on_clause}")
                        elif request.mode == "truncate":
                            # It commits by itself in Redshift, so only once the rows are staged.
                            cur.execute(f"TRUNCATE TABLE {target}")
                        cur.execute(f"INSERT INTO {target} ({cols}) SELECT {cols} FROM {stage_q}")
                    finally:
                        try:
                            cur.execute(f"DROP TABLE IF EXISTS {stage_q}")
                        except Exception as exc:
                            logger.warning("redshift: failed to drop stage %s: %s", stage_q, exc)
                else:
                    if request.mode == "truncate":
                        cur.execute(f"TRUNCATE TABLE {target}")
                    cur.execute(self._build_copy_sql(target, s3_url, config))

                conn.commit()
            finally:
                cur.close()
        finally:
            conn.close()

        # Cleanup S3 staging file + local Parquet. Best-effort.
        try:
            s3.delete_object(Bucket=bucket, Key=s3_key)
        except Exception as exc:
            logger.warning("redshift: failed to remove staging object %s: %s", s3_url, exc)
        try:
            os.remove(parquet_path)
        except OSError:
            pass

        elapsed = int((time.monotonic() - start) * 1000)
        return BulkLoadResult(
            rows_loaded=row_count,
            duration_ms=elapsed,
            dialect=self.dialect,
            method=self.method,
            bytes_written=bytes_written,
            staged_files=[s3_url],
        )


register(RedshiftBulkLoader())
