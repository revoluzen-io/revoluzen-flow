"""
Extended sink/output nodes for Revoluzen Flow.

Covers: CSV, JSON, Excel, S3/MinIO, Kafka, REST API, Webhook, Email, Delta, Warehouse.
All sink nodes return the input data as-is for downstream preview.
"""

from __future__ import annotations

import json
import os
import smtplib
import tempfile
import urllib.request
import urllib.error
from email.message import EmailMessage
from typing import Any, TYPE_CHECKING

# Stage 2.5b: duckdb only used for type annotations (execute() returns,
# helper signatures). Runtime data flow is through ctx.conn.
if TYPE_CHECKING:
    import duckdb


from revoluzen_flow.ir.schema import StepType
from revoluzen_flow.intelligence.schema_policy import (
    DEFAULT_POLICY,
    SchemaPolicy,
    evaluate_policy,
    schema_policy_param,
)
from revoluzen_flow.nodes import _s3_settings
from revoluzen_flow.nodes.base import BaseNode, ExecutionContext
from revoluzen_flow.nodes.registry import register
from revoluzen_flow.sinks.send_once import SEND_ONCE_PARAMS, SendOnce
from revoluzen_flow.security.ssrf import (
    check_url as _ssrf_check_url,
    SsrfBlockedError as _SsrfBlockedError,
)


# SSRF + redirect hardening for sink HTTP calls. An API/webhook sink POSTs the
# dataset OUT, so an unvalidated or redirected target is a data-exfiltration
# vector. Validate the URL up front, then refuse to auto-follow 3xx — plain
# urlopen follows a redirect to an unvalidated Location and re-resolves DNS,
# defeating the up-front check (redirect-to-internal / DNS-rebinding bypass).
# Env escape hatch mirrors the API Source / HTTP Request nodes.
_HTTP_ALLOW_PRIVATE_ENV = "REVOLUZEN_FLOW_HTTP_ALLOW_PRIVATE"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise _SsrfBlockedError(
            f"Refusing to follow redirect ({code}) to {newurl!r} — "
            f"redirects are blocked to prevent SSRF/DNS-rebinding bypass."
        )


def _no_redirect_opener(context: Any = None) -> "urllib.request.OpenerDirector":
    """``context``: for a connection saved with Verify SSL turned off."""
    handlers: list[Any] = [_NoRedirectHandler()]
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers)


# ── Helpers ──

def _get_input(ctx: ExecutionContext, params: dict) -> duckdb.DuckDBPyRelation:
    """Get the first input relation or raise."""
    inputs = ctx.get_inputs(params.get("_input_step_ids", []))
    if not inputs:
        raise ValueError("Sink node has no input data")
    return inputs[0]


def _resolve_output_path(file_path: str, data_dir: str, default_name: str) -> str:
    """Resolve output file path, creating directories as needed."""
    if not file_path:
        file_path = os.path.join(data_dir, default_name)
    elif not os.path.isabs(file_path):
        file_path = os.path.join(data_dir, file_path)
    os.makedirs(os.path.dirname(file_path) or ".", exist_ok=True)
    return file_path


def _register_output_in_storage_index(
    ctx: ExecutionContext,
    absolute_path: str,
    file_format: str,
) -> None:
    """Insert a storage_objects row for a sink-produced file (P0 Day 4, 2026-05-23).

    Previously the index was back-filled by the reconciler on the NEXT
    boot, so the Storage page's Pipeline Outputs tab would show stale
    data immediately after a run. This helper inserts the row at write
    time so the file appears the moment the sink finishes.

    Idempotent: if a row already exists for the same path, the size +
    updated_at are refreshed instead of duplicating. Reconciler stays
    as fallback for files written by external processes or older
    builds that don't carry this hook.

    Best-effort — any failure (workspace_id unresolvable, datastore
    not initialised in this process, path outside data_dir) is swallowed
    so a registration glitch can never break a successful sink write.
    """
    try:
        import os as _os
        from datetime import datetime, timezone

        # data_dir-relative path. If the sink wrote outside data_dir
        # (custom file_path the user set), skip — only sandboxed outputs
        # belong in the workspace index.
        data_dir = ctx.data_dir
        abs_dir = _os.path.abspath(data_dir)
        abs_path = _os.path.abspath(absolute_path)
        if not abs_path.startswith(abs_dir + _os.sep):
            return
        rel_path = _os.path.relpath(abs_path, abs_dir).replace("\\", "/")

        # Workspace + workflow context come from ctx. The workflow_ref
        # is stamped by the executor before the run; workspace_id lives
        # on the workflow IR.
        workflow = getattr(ctx, "_workflow_ref", None)
        workspace_id = (
            (getattr(workflow, "workspace_id", None) if workflow else None)
            or "default"
        )
        pipeline_id = getattr(workflow, "id", None) if workflow else None
        run_id = getattr(ctx, "run_id", None)

        # Datastore is in app_state. If app_state isn't wired (some test
        # paths instantiate ExecutionContext directly), skip — reconciler
        # picks it up later.
        from revoluzen_flow.datastore.store import get_store as get_datastore
        from revoluzen_flow.datastore.models import StorageObject, OBJECT_KIND_OUTPUT

        store = get_datastore()
        if store is None:
            return

        try:
            size_bytes = _os.path.getsize(abs_path)
        except OSError:
            size_bytes = 0
        name = _os.path.basename(abs_path)

        # Idempotent upsert by path + workspace. If a row already exists
        # for this path, refresh size + updated_at (this run overwrote
        # the file).
        existing = None
        try:
            for obj in store.list_objects(workspace_id, include_deleted=False):
                if obj.path == rel_path:
                    existing = obj
                    break
        except Exception:
            existing = None

        now = datetime.now(timezone.utc)
        if existing:
            existing.size_bytes = size_bytes
            existing.updated_at = now
            if pipeline_id and not existing.pipeline_id:
                existing.pipeline_id = pipeline_id
            if run_id and not existing.run_id:
                existing.run_id = run_id
            store.save_object(existing)
        else:
            row = StorageObject(
                workspace_id=workspace_id,
                kind=OBJECT_KIND_OUTPUT,
                name=name,
                path=rel_path,
                format=(file_format or "").lower() or None,
                size_bytes=size_bytes,
                pipeline_id=pipeline_id,
                run_id=run_id,
                created_at=now,
                updated_at=now,
            )
            store.save_object(row)
    except Exception:
        # Never raise — sink write already succeeded; index registration
        # is a best-effort enrichment, reconciler is the fallback.
        import logging
        logging.getLogger(__name__).debug(
            "register_output_in_storage_index: best-effort path failed",
            exc_info=True,
        )


def _relation_to_dicts(conn: duckdb.DuckDBPyConnection,
                        relation: duckdb.DuckDBPyRelation,
                        table_alias: str = "__sink_export") -> list[dict]:
    """Convert a DuckDB relation to a list of dicts."""
    conn.register(table_alias, relation)
    columns = relation.columns
    rows = conn.sql(f"SELECT * FROM {table_alias}").fetchall()
    return [dict(zip(columns, row)) for row in rows]


# ── Schema-policy helpers (2026-05-27) ───────────────────────────────────
#
# WarehouseSink uses these to consult schema_policy.evaluate_policy()
# before issuing ALTER DDL. The helpers live here rather than in
# schema_policy.py because they're sink-side concerns (relation +
# information_schema introspection); the policy module stays pure.

def _resolve_schema_policy(params: dict) -> str:
    """Map ``schema_policy`` + legacy ``auto_evolve`` to a single value.

    Existing pipelines have ``auto_evolve=True`` (the previous default
    that wired the add-column path) or ``auto_evolve=False`` (which
    didn't quite mean "strict" — the column-add branch just didn't
    run, leaving INSERT to fail noisily on a column count mismatch).
    We treat that legacy combination as the new explicit policies:

        auto_evolve=True   → add_columns   (functionally identical)
        auto_evolve=False  → strict        (cleaner failure mode)

    A workflow that ALREADY sets ``schema_policy`` wins over the
    legacy flag — that's how the migration story works: edit the
    pipeline once, the legacy flag becomes a no-op.
    """
    explicit = params.get("schema_policy")
    if explicit:
        return str(explicit)
    legacy = params.get("auto_evolve")
    if legacy is None:
        return DEFAULT_POLICY.value
    return (
        SchemaPolicy.ADD_COLUMNS.value if legacy
        else SchemaPolicy.STRICT.value
    )


def _cuts_values(conn_type: str, held: str, given: str) -> bool:
    """Whether a column of type ``held`` rounds or cuts ``given`` values without an error.

    Decimals into whole numbers or fewer decimals, and a date with a time into a
    date. ``given`` is a DuckDB type. SQLite keeps any value as it is.
    """
    from revoluzen_flow.intelligence.type_normalization import canonicalize_type

    column, value = canonicalize_type(conn_type, held), canonicalize_type("duckdb", given)
    if value.startswith("timestamp"):
        return column == "date"
    if not value.startswith(("float", "decimal")):
        return False
    scale = int(value.rstrip(")").split(",")[1]) if value.startswith("decimal") else None
    if column.startswith("int"):
        return scale != 0
    if column.startswith("decimal") and "(" in held:  # PostgreSQL's plain numeric keeps every digit
        return scale is not None and scale > int(column.rstrip(")").split(",")[1])
    return False


def _publish_warehouse_drift_event(
    ctx: ExecutionContext,
    *,
    step_id: str,
    table_name: str,
    decision,
    applied: bool,
    rejection_reason: str = "",
) -> None:
    """Best-effort publish of SchemaDriftDetected for a warehouse-sink write.

    Warehouse sinks don't write to a managed table, so the event
    carries an empty ``table_id`` and the display name only. The
    schema_history append is skipped (history is per-managed-table);
    the event is the only audit trail for warehouse drift.
    """
    try:
        from revoluzen_flow.events import SchemaDriftDetected, get_event_bus
        bus = get_event_bus()
        if bus is None:
            return
        summary = decision.to_summary()
        bus.publish(SchemaDriftDetected(
            run_id=getattr(ctx, "run_id", "") or "",
            step_id=step_id or "",
            workspace_id=getattr(ctx, "workspace_id", "default") or "default",
            table_id="",
            table_name=table_name,
            policy=decision.policy.value,
            severity=decision.severity if applied else "critical",
            applied=applied,
            schema_version=0,
            added_columns=summary.get("added") or [],
            dropped_columns=summary.get("dropped") or [],
            type_changes=summary.get("type_changed") or [],
            rejection_reason=rejection_reason,
        ))
    except Exception:
        import logging
        logging.getLogger(__name__).debug(
            "warehouse drift event publish skipped", exc_info=True,
        )


# ── CSV Sink ──

@register(StepType.CSV_SINK)
class CsvSinkNode(BaseNode):
    """Write data to a CSV file using DuckDB COPY."""
    display_name = "CSV Sink"
    category = "output"
    description = "Write data to a CSV file"

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        source = _get_input(ctx, self.params)
        file_path = _resolve_output_path(
            self.params.get("file_path", ""), ctx.data_dir, "output.csv"
        )
        delimiter = self.params.get("delimiter", ",")
        header = self.params.get("header", True)
        quote_all = self.params.get("quote_all", False)

        ctx.conn.register("__csv_sink_data", source)

        header_opt = "HEADER" if header else "HEADER false"
        quote_opt = ", FORCE_QUOTE *" if quote_all else ""
        ctx.conn.sql(
            f"COPY __csv_sink_data TO '{file_path}' "
            f"(FORMAT CSV, DELIMITER '{delimiter}', {header_opt}{quote_opt})"
        )

        # P0 Day 4 (2026-05-23) — register the output in the storage
        # index immediately so the Storage → Pipeline Outputs tab shows
        # this row without waiting for the next-boot reconciler sweep.
        _register_output_in_storage_index(ctx, file_path, "csv")

        return source

    @staticmethod
    def default_params() -> dict[str, Any]:
        return {"file_path": "", "delimiter": ",", "header": True, "quote_all": False}

    @staticmethod
    def preview_message(params, row_count):
        # X4 (2026-05-30) — observability-only override of the generic
        # "side effect skipped" message. Tells the operator what file
        # the dry-run WOULD have written.
        target = params.get("file_path") or "(default output path)"
        return f"would write {row_count} row{'s' if row_count != 1 else ''} to {target}"

    @staticmethod
    def param_schema() -> list[dict]:
        return [
            {"name": "file_path", "type": "text", "label": "File Path",
             "placeholder": "output/results.csv",
             "description": "Leave empty for default output path."},
            {"name": "delimiter", "type": "select", "label": "Delimiter",
             "options": [",", ";", "\\t", "|"], "default": ","},
            {"name": "header", "type": "boolean", "label": "Include Header", "default": True},
            {"name": "quote_all", "type": "boolean", "label": "Quote All Fields", "default": False},
        ]


# ── JSON Sink ──

@register(StepType.JSON_SINK)
class JsonSinkNode(BaseNode):
    """Write data to a JSON file using DuckDB COPY."""
    display_name = "JSON Sink"
    category = "output"
    description = "Write data to a JSON file"

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        source = _get_input(ctx, self.params)
        file_path = _resolve_output_path(
            self.params.get("file_path", ""), ctx.data_dir, "output.json"
        )
        json_format = self.params.get("format", "array")

        ctx.conn.register("__json_sink_data", source)

        if json_format == "lines":
            # Newline-delimited JSON (each row is a JSON object on its own line)
            ctx.conn.sql(
                f"COPY __json_sink_data TO '{file_path}' (FORMAT JSON, ARRAY false)"
            )
        else:
            # JSON array (default)
            ctx.conn.sql(
                f"COPY __json_sink_data TO '{file_path}' (FORMAT JSON, ARRAY true)"
            )

        # P0 Day 4 — immediate output registration. Same pattern as
        # CSV/Excel sinks; see _register_output_in_storage_index.
        _register_output_in_storage_index(ctx, file_path, "json")

        return source

    @staticmethod
    def default_params() -> dict[str, Any]:
        return {"file_path": "", "format": "array"}

    @staticmethod
    def param_schema() -> list[dict]:
        return [
            {"name": "file_path", "type": "text", "label": "File Path",
             "placeholder": "output/results.json"},
            {"name": "format", "type": "select", "label": "JSON Format",
             "options": ["array", "lines"], "default": "array",
             "description": "array = JSON array, lines = newline-delimited JSON"},
        ]


# ── Excel Sink ──

@register(StepType.EXCEL_SINK)
class ExcelSinkNode(BaseNode):
    """Write data to an Excel (.xlsx) file using openpyxl."""
    display_name = "Excel Sink"
    category = "output"
    description = "Write data to an Excel spreadsheet"

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        source = _get_input(ctx, self.params)
        file_path = _resolve_output_path(
            self.params.get("file_path", ""), ctx.data_dir, "output.xlsx"
        )
        sheet_name = self.params.get("sheet_name", "Sheet1")
        freeze_header = self.params.get("freeze_header", True)

        try:
            import openpyxl
        except ImportError:
            raise ValueError(
                "Excel Sink: openpyxl is required. Install it: pip install openpyxl"
            )

        # Extract data from relation
        ctx.conn.register("__excel_sink_data", source)
        columns = source.columns
        rows = ctx.conn.sql("SELECT * FROM __excel_sink_data").fetchall()

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = sheet_name

        # Write header
        for col_idx, col_name in enumerate(columns, 1):
            cell = ws.cell(row=1, column=col_idx, value=col_name)
            cell.font = openpyxl.styles.Font(bold=True)

        # Write data rows
        for row_idx, row in enumerate(rows, 2):
            for col_idx, value in enumerate(row, 1):
                ws.cell(row=row_idx, column=col_idx, value=value)

        # Auto-size columns (approximate)
        for col_idx, col_name in enumerate(columns, 1):
            max_len = len(str(col_name))
            for row in rows[:100]:  # Sample first 100 rows for width
                val_len = len(str(row[col_idx - 1])) if row[col_idx - 1] is not None else 0
                max_len = max(max_len, val_len)
            ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = min(max_len + 2, 50)

        # Freeze header row
        if freeze_header:
            ws.freeze_panes = "A2"

        wb.save(file_path)
        wb.close()

        # P0 Day 4 — register the .xlsx in the storage index immediately.
        _register_output_in_storage_index(ctx, file_path, "xlsx")

        return source

    @staticmethod
    def default_params() -> dict[str, Any]:
        return {"file_path": "", "sheet_name": "Sheet1", "freeze_header": True}

    @staticmethod
    def param_schema() -> list[dict]:
        return [
            {"name": "file_path", "type": "text", "label": "File Path",
             "placeholder": "output/report.xlsx"},
            {"name": "sheet_name", "type": "text", "label": "Sheet Name", "default": "Sheet1"},
            {"name": "freeze_header", "type": "boolean", "label": "Freeze Header Row",
             "default": True},
        ]


# ── S3/MinIO Sink ──

@register(StepType.S3_SINK)
class S3SinkNode(BaseNode):
    """Upload data to S3 or MinIO object storage."""
    display_name = "S3 / MinIO Sink"
    category = "output"
    description = "Upload data to S3 or MinIO object storage"

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        source = _get_input(ctx, self.params)

        bucket = self.params.get("bucket", "")
        key = self.params.get("key", "")
        endpoint, access_key, secret_key = _s3_settings.own_sign_in(self.params)
        region = self.params.get("region", "us-east-1")
        # The step's settings save `file_format`, and a connection saves `endpoint_url`.
        # Reading only the older names wrote Parquet whatever was chosen, and sent data
        # for MinIO or any other S3-compatible store to Amazon instead.
        file_format = self.params.get("file_format") or self.params.get("format", "parquet")
        connection_id = self.params.get("connection_id", "")

        # Load connection config
        if connection_id:
            from revoluzen_flow.nodes.db_source import _get_connection_config
            result = _get_connection_config(connection_id)
            if result:
                config, _ = result
                endpoint = config.get("endpoint_url") or config.get("endpoint", endpoint)
                access_key = config.get("access_key", access_key)
                secret_key = config.get("secret_key", secret_key)
                region = config.get("region", region)
                bucket = config.get("bucket") or bucket

        if not bucket or not key:
            raise ValueError("S3 Sink: bucket and key are required")
        if str(self.params.get("write_mode") or "").strip().lower() == "append":
            # Offered by the form until 2026-12-29, never done: S3 cannot add to a file.
            import logging
            logging.getLogger(__name__).warning(
                "S3 Sink: this step was saved with Write Mode append, but an S3 file cannot be added to. "
                "s3://%s/%s is replaced.", bucket, key)

        # Write to temp file first
        file_format = str(file_format or "").strip().lower()
        file_format = {"": "parquet", "auto": "parquet", "xlsx": "excel"}.get(file_format, file_format)
        suffix_map = {"parquet": ".parquet", "csv": ".csv", "json": ".json", "jsonl": ".jsonl",
                      "excel": ".xlsx", "xml": ".xml"}
        suffix = suffix_map.get(file_format)
        if suffix is None:
            # Any other choice used to be written as Parquet without a word.
            raise ValueError(f"S3 Sink: the file format '{file_format}' is not one this step writes. Choose "
                             "parquet, csv, json, jsonl, excel or xml.")

        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp_path = tmp.name

        try:
            ctx.conn.register("__s3_sink_data", source)
            if file_format == "csv":
                ctx.conn.sql(f"COPY __s3_sink_data TO '{tmp_path}' (FORMAT CSV, HEADER)")
            elif file_format == "json":
                ctx.conn.sql(f"COPY __s3_sink_data TO '{tmp_path}' (FORMAT JSON, ARRAY true)")
            elif file_format == "jsonl":
                ctx.conn.sql(f"COPY __s3_sink_data TO '{tmp_path}' (FORMAT JSON)")
            elif file_format in ("excel", "xml"):
                from revoluzen_flow.nodes.file_node import FileSinkNode
                FileSinkNode(dict(self.params))._write(ctx, source, tmp_path, file_format)
            else:
                ctx.conn.sql(f"COPY __s3_sink_data TO '{tmp_path}' (FORMAT PARQUET)")

            # Upload to S3
            self._upload(tmp_path, bucket, key, endpoint, access_key, secret_key, region)
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

        return source

    @staticmethod
    def _upload(local_path: str, bucket: str, key: str, endpoint: str,
                access_key: str, secret_key: str, region: str):
        """Upload file to S3/MinIO."""
        try:
            s3 = _s3_settings.client(endpoint, access_key, secret_key, region)
        except ImportError:
            raise ValueError(
                "S3 Sink: boto3 is required for upload. Install it: pip install boto3"
            )
        s3.upload_file(local_path, bucket, key)

    @staticmethod
    def default_params() -> dict[str, Any]:
        return {
            "connection_id": "", "bucket": "", "key": "", "endpoint": "",
            "access_key": "", "secret_key": "", "region": "us-east-1", "format": "parquet",
        }

    @staticmethod
    def param_schema() -> list[dict]:
        return [
            {"name": "connection_id", "type": "connection_picker", "label": "Connection",
             "description": "Select a saved S3/MinIO connection, or fill fields below."},
            {"name": "bucket", "type": "text", "label": "Bucket", "required": True,
             "placeholder": "my-output-bucket"},
            {"name": "key", "type": "text", "label": "Object Key", "required": True,
             "placeholder": "processed/2024/results.parquet"},
            {"name": "endpoint", "type": "text", "label": "Endpoint URL",
             "placeholder": "http://localhost:9000",
             "description": "Required for MinIO. Leave empty for AWS S3."},
            {"name": "access_key", "type": "text", "label": "Access Key"},
            {"name": "secret_key", "type": "password", "label": "Secret Key"},
            {"name": "region", "type": "text", "label": "Region", "default": "us-east-1"},
            {"name": "format", "type": "select", "label": "File Format",
             "options": ["parquet", "csv", "json", "jsonl", "excel", "xml"], "default": "parquet"},
        ]


# ── FTP / SFTP Sink ──

@register(StepType.FTP_SINK)
class FtpSinkNode(BaseNode):
    """Upload the upstream rows as a file to an FTP, FTPS, or SFTP server.

    Writes the relation to a temp file (csv/json/parquet via DuckDB COPY) then
    uploads it. FTP/FTPS use ``ftplib`` (stdlib); SFTP uses ``paramiko``
    (lazy-imported, clear install hint). The remote directory must already
    exist. Passes the input through unchanged (like every other sink)."""
    display_name = "FTP / SFTP Sink"
    category = "output"
    description = "Upload data as a file to an FTP, FTPS, or SFTP server"

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        source = _get_input(ctx, self.params)

        host = self.params.get("host", "")
        port = self.params.get("port")
        username = self.params.get("username", "anonymous")
        password = self.params.get("password", "")
        private_key = self.params.get("private_key", "")
        remote_path = self.params.get("remote_path", "")
        file_format = self.params.get("format", "csv")
        connection_id = self.params.get("connection_id", "")

        # Reuse the source node's protocol resolver so ftp/ftps/sftp + the
        # generic connector_type inference behave identically on read + write.
        from revoluzen_flow.nodes.sources import FtpSourceNode
        protocol = FtpSourceNode._resolve_protocol(self.params)

        host_key_config: dict[str, Any] = dict(self.params)
        if connection_id:
            from revoluzen_flow.nodes.db_source import _get_connection_config
            result = _get_connection_config(connection_id)
            if result:
                config, conn_type = result
                host_key_config.update(config)
                host = config.get("host", host)
                port = config.get("port", port)
                username = config.get("username", username)
                password = config.get("password", password)
                private_key = config.get("private_key", private_key)
                if config.get("protocol"):
                    protocol = str(config["protocol"]).strip().lower()
                elif conn_type == "sftp":
                    protocol = "sftp"

        if not host:
            raise ValueError("FTP/SFTP Sink: host is required")
        if not remote_path:
            raise ValueError("FTP/SFTP Sink: remote_path is required")

        try:
            eff_port = int(port) if port not in (None, "", 0) else 0
        except (TypeError, ValueError):
            eff_port = 0
        if eff_port == 0:
            eff_port = 22 if protocol == "sftp" else 21
        elif protocol == "sftp" and eff_port == 21:
            eff_port = 22

        suffix_map = {"parquet": ".parquet", "csv": ".csv", "json": ".json"}
        suffix = suffix_map.get(file_format, ".csv")
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp_path = tmp.name

        try:
            ctx.conn.register("__ftp_sink_data", source)
            if file_format == "parquet":
                ctx.conn.sql(f"COPY __ftp_sink_data TO '{tmp_path}' (FORMAT PARQUET)")
            elif file_format == "json":
                ctx.conn.sql(f"COPY __ftp_sink_data TO '{tmp_path}' (FORMAT JSON, ARRAY true)")
            else:
                ctx.conn.sql(f"COPY __ftp_sink_data TO '{tmp_path}' (FORMAT CSV, HEADER)")

            if protocol == "sftp":
                try:
                    import paramiko
                except ImportError as exc:
                    raise ValueError(
                        "SFTP requires the 'paramiko' package — install it with "
                        "`pip install paramiko`, then retry."
                    ) from exc
                from revoluzen_flow.nodes._sftp import build_ssh_client
                ssh = build_ssh_client(host_key_config)
                ckwargs: dict[str, Any] = {
                    "hostname": host, "port": eff_port, "username": username, "timeout": 30,
                }
                pkey = None
                if private_key:
                    from io import StringIO
                    for kcls in (paramiko.RSAKey, paramiko.Ed25519Key, paramiko.ECDSAKey):
                        try:
                            pkey = kcls.from_private_key(StringIO(str(private_key)))
                            break
                        except Exception:  # noqa: BLE001
                            continue
                if pkey is not None:
                    ckwargs["pkey"] = pkey
                elif password:
                    ckwargs["password"] = password
                ssh.connect(**ckwargs)
                try:
                    ssh.open_sftp().put(tmp_path, remote_path)
                finally:
                    ssh.close()
            else:
                import ftplib
                ftp_class = ftplib.FTP_TLS if protocol == "ftps" else ftplib.FTP
                ftp = ftp_class()
                ftp.connect(host, eff_port, timeout=30)
                ftp.login(username, password)
                if protocol == "ftps" and isinstance(ftp, ftplib.FTP_TLS):
                    ftp.prot_p()
                with open(tmp_path, "rb") as fh:
                    ftp.storbinary(f"STOR {remote_path}", fh)
                ftp.quit()
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

        return source

    @staticmethod
    def default_params() -> dict[str, Any]:
        return {
            "connection_id": "", "host": "", "protocol": "ftp", "port": 21,
            "username": "anonymous", "password": "", "private_key": "",
            "remote_path": "", "format": "csv",
        }

    @staticmethod
    def param_schema() -> list[dict]:
        return [
            {"name": "connection_id", "type": "connection_picker", "label": "Connection",
             "description": "Select a saved FTP/SFTP connection, or fill fields below."},
            {"name": "host", "type": "text", "label": "Host", "required": True,
             "placeholder": "sftp.example.com"},
            {"name": "protocol", "type": "select", "label": "Protocol",
             "options": ["ftp", "ftps", "sftp"], "default": "ftp",
             "description": "sftp = SSH File Transfer (needs paramiko); ftps = FTP over TLS."},
            {"name": "port", "type": "number", "label": "Port", "default": 21,
             "description": "FTP/FTPS = 21, SFTP = 22 (auto-corrected if left at 21)."},
            {"name": "username", "type": "text", "label": "Username", "default": "anonymous"},
            {"name": "password", "type": "password", "label": "Password"},
            {"name": "private_key", "type": "password", "label": "Private Key (SFTP, optional)",
             "description": "PEM private key for SFTP key-based auth — alternative to password."},
            {"name": "remote_path", "type": "text", "label": "Remote File Path", "required": True,
             "placeholder": "/uploads/results.csv  (remote directory must exist)"},
            {"name": "format", "type": "select", "label": "File Format",
             "options": ["csv", "json", "parquet"], "default": "csv"},
        ]


# ── Kafka Sink ──

def _kafka_batch_size(value: Any) -> int:
    """How many messages go out before the step waits for Kafka to confirm them."""
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return 500
    return number if number > 0 else 500


_KAFKA_COMPRESSION = ("none", "gzip", "snappy", "lz4", "zstd")


def _kafka_compression(value: Any) -> str:
    """The Compression setting, checked: none, gzip, snappy, lz4 or zstd."""
    chosen = str(value or "none").strip().lower()
    if chosen not in _KAFKA_COMPRESSION:
        raise ValueError(
            f"Kafka Sink: compression '{chosen}' is not one Kafka offers. "
            "Choose none, gzip, snappy, lz4 or zstd."
        )
    return chosen


@register(StepType.KAFKA_SINK)
class KafkaSinkNode(BaseNode):
    """Send rows to a Kafka topic (Kafka, Redpanda, Confluent Cloud, Amazon MSK,
    Azure Event Hubs' Kafka endpoint) as JSON or Avro messages.

    The writing itself is ``streams/kafka.py`` and how a row becomes a message
    ``streams/kafka_formats.py``. Every delivery is checked: a message Kafka
    did not take fails the run.
    """
    display_name = "Kafka Sink"
    category = "output"
    description = "Send data to a Kafka topic"

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        from revoluzen_flow.connections.kafka_settings import kafka_settings
        from revoluzen_flow.streams import kafka as kafka_client
        from revoluzen_flow.streams.kafka_formats import WRITE_FORMATS, MessageWriter, check_format

        who = "Kafka Sink"
        source = _get_input(ctx, self.params)

        topic = str(self.params.get("topic") or "").strip()
        key_column = str(self.params.get("key_column") or "").strip()
        headers_column = str(self.params.get("headers_column") or "").strip()
        batch_size = _kafka_batch_size(self.params.get("batch_size"))
        compression = _kafka_compression(self.params.get("compression"))
        fmt = check_format(self.params.get("message_format"), who, WRITE_FORMATS)
        connection_id = self.params.get("connection_id", "")

        if not topic:
            raise ValueError("Kafka Sink: topic is required")

        connection = None
        if connection_id:
            from revoluzen_flow.streams.connection import saved_connection

            connection, _type = saved_connection(ctx, connection_id, who)
        # The brokers and the sign-in: the connection's when the step has one.
        # The Connections page saves the broker list as `brokers`; reading only
        # the older `bootstrap_servers` sent every run to localhost:9092.
        settings = kafka_settings(connection, self.params, who=who)

        records = _relation_to_dicts(ctx.conn, source, "__kafka_sink_export")
        if not records:
            return source
        registry = None
        if fmt == "avro" and settings.registry_url:
            from revoluzen_flow.streams.schema_registry import SchemaRegistry

            registry = SchemaRegistry.from_settings(settings, who)
        writer = MessageWriter(fmt, topic, list(source.columns), [str(t) for t in source.types],
                               key_column, headers_column, registry, who=who)
        SendOnce(ctx, self.params, list(source.columns), who).send(
            records, lambda rows: kafka_client.write(settings, topic, [writer.message(r) for r in rows],
                                                     batch_size, compression, who=who))
        return source

    @staticmethod
    def default_params() -> dict[str, Any]:
        return {
            "connection_id": "", "topic": "", "message_format": "json", "key_column": "",
            "headers_column": "", "compression": "none", "batch_size": 500,
        }

    @staticmethod
    def param_schema() -> list[dict]:
        # Only settings a run uses. The broker list, the sign-in and the Schema
        # Registry come from the saved connection.
        return [
            {"name": "connection_id", "type": "connection_picker", "label": "Connection",
             "required": True,
             "description": "A saved Kafka connection. Its brokers and sign-in are used."},
            {"name": "topic", "type": "text", "label": "Topic", "required": True,
             "placeholder": "events.processed"},
            {"name": "message_format", "type": "select", "label": "Message Format",
             "options": list(("json", "avro")), "default": "json",
             "description": "json: each row as a JSON object. avro: Avro, with the rows' schema "
                            "registered in the connection's Schema Registry as <topic>-value."},
            {"name": "key_column", "type": "text", "label": "Key Column",
             "description": "Column to use as Kafka message key. Leave empty for no key. "
                            "Messages with the same key stay in order."},
            {"name": "headers_column", "type": "text", "label": "Headers Column",
             "description": "Optional. A column holding a JSON object; each of its fields "
                            "becomes a message header. The column is not part of the message."},
            {"name": "compression", "type": "select", "label": "Compression",
             "options": list(_KAFKA_COMPRESSION), "default": "none",
             "description": "How messages are compressed on the way to Kafka."},
            {"name": "batch_size", "type": "number", "label": "Batch Size", "default": 500,
             "description": "Messages sent before the step waits for Kafka to confirm them."},
            *SEND_ONCE_PARAMS,
        ]


# ── API Sink ──

def _step_sign_in(params: dict) -> dict[str, str]:
    """The headers of the sign-in chosen in the step's own form (Auth Type)."""
    from revoluzen_flow.connections.http_auth import request_auth

    kind = str(params.get("auth_type") or "none").strip().lower()
    # The webhook form has no sign-in fields, so what is there is left over.
    if kind == "none" or params.get("connector_type") == "webhook":
        return {}
    if kind not in ("bearer", "basic", "api_key"):
        raise ValueError(f"API Sink: the auth type '{kind}' is not one this step has. Choose none, bearer, "
                         "basic or api_key.")
    headers, _ = request_auth({
        "auth_type": kind, "token": params.get("api_key_value" if kind == "api_key" else "bearer_token"),
        "username": params.get("username"), "password": params.get("password"),
        "api_key_header": params.get("api_key_header") or "X-API-Key",
    })
    return headers


#: The ways to sign in that connections/http_auth.py knows.
_CONNECTION_SIGN_INS = frozenset({
    "none", "bearer", "api_key", "api_key_query", "basic", "oauth2_cc", "custom_header",
})


def _connection_sign_in(config: dict, replaced: bool) -> tuple[dict[str, str], dict[str, str]]:
    """The headers and query values of a saved connection's sign-in, as its Test
    sends them. ``replaced``: the step has its own sign-in, so only the
    connection's Custom Headers are used."""
    from revoluzen_flow.connections.http_auth import request_auth

    config = dict(config)
    if replaced:
        config["auth_type"] = "none"
    elif str(config.get("auth_type") or "").strip().lower() not in _CONNECTION_SIGN_INS:
        config.pop("auth_type", None)  # a token still goes as Bearer, as before
    return request_auth(config, allow_private_env=_HTTP_ALLOW_PRIVATE_ENV)


_WEBHOOK_CONTENT_TYPES = ("application/json", "application/x-www-form-urlencoded", "text/plain")


def _webhook_body(params: dict, records: list[dict]) -> tuple[bytes, str]:
    """The body and Content-Type a webhook step sends for these rows.

    ``{row_count}`` and ``{data}`` (the rows as JSON) are filled in in the
    Payload Template. Without one the body is the rows, or for a form one
    field named ``data`` that holds them.
    """
    kind = str(params.get("content_type") or "application/json").strip().lower()
    if kind not in _WEBHOOK_CONTENT_TYPES:
        raise ValueError(f"Webhook: the content type '{kind}' is not one this step sends. Choose "
                         f"{', '.join(_WEBHOOK_CONTENT_TYPES)}.")
    template = str(params.get("payload_template") or "").strip()
    values = {"row_count": str(len(records)), "data": json.dumps(records, default=str)}
    if kind == "application/x-www-form-urlencoded":
        from revoluzen_flow.nodes.flow_control import HttpRequestNode
        try:
            text = HttpRequestNode._form_body(template or "data={data}", values)
        except ValueError:
            raise ValueError("Webhook: the Payload Template of a form is name=value&name=value, or a JSON "
                             "object of names and values. Nothing was sent.") from None
        return text.encode("utf-8"), kind
    text = template or "{data}"
    for name, value in values.items():  # the rows last, so nothing in them is filled in
        text = text.replace(f"{{{name}}}", value)
    return text.encode("utf-8"), "text/plain; charset=utf-8" if kind == "text/plain" else kind


def _webhook_signature(secret: str, body: bytes) -> dict[str, str]:
    """The Standard Webhooks headers for one message; none without a key."""
    if not secret.strip():
        return {}
    import time
    import uuid

    from revoluzen_flow.triggers.webhook_signing import ID_HEADER, SIGNATURE_HEADER, TIMESTAMP_HEADER, sign

    message_id, now = f"msg_{uuid.uuid4().hex}", int(time.time())
    try:
        signature = sign(secret, message_id, now, body)
    except ValueError:
        raise ValueError("Webhook: the Signing Key cannot be used, so nothing was sent. It is base64 text of at "
                         "least 16 bytes, usually after whsec_, as the receiver shows it.") from None
    return {ID_HEADER: message_id, TIMESTAMP_HEADER: str(now), SIGNATURE_HEADER: signature}


def _rows_per_request(params: dict) -> int:
    """Batch Size. 0 or empty: all rows in one request, as before the setting worked."""
    value = params.get("batch_size")
    if value in (None, "") or params.get("connector_type") == "webhook":
        return 0
    try:
        size = int(value)
    except (TypeError, ValueError):
        size = -1
    if size < 0:
        raise ValueError(f"API Sink: Batch Size must be a whole number of rows, not '{value}'. "
                         "Nothing was sent.")
    return size


@register(StepType.API_SINK)
class ApiSinkNode(BaseNode):
    """POST data to a REST API endpoint."""
    display_name = "API Sink"
    category = "output"
    description = "POST data to a REST API endpoint"

    # Set from the step's saved connection when it runs.
    _ssl_context: Any = None

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        source = _get_input(ctx, self.params)

        webhook = self.params.get("connector_type") == "webhook"
        # Steps from the older Webhook Sink hold their address as webhook_url.
        url = self.params.get("url") or (self.params.get("webhook_url") if webhook else "") or ""
        method = self.params.get("method", "POST").upper()
        typed_headers = self.params.get("headers") or {}
        step_headers = _step_sign_in(self.params)
        connection_headers: dict[str, str] = {}
        query: dict[str, str] = {}
        batch_mode = self.params.get("batch_mode", "bulk")
        batch_size = _rows_per_request(self.params)
        connection_id = self.params.get("connection_id", "")

        if connection_id:
            from revoluzen_flow.nodes.db_source import _get_connection_config
            result = _get_connection_config(connection_id)
            if result:
                from revoluzen_flow.connections.http_auth import (
                    connection_base_url, connection_url, ssl_context_for, with_query,
                )
                config, _ = result
                # A Slack connection holds its address as webhook_url.
                base_url = connection_base_url(config) or str(config.get("webhook_url") or "").strip()
                path = str(self.params.get("path") or "")
                connection_headers, query = _connection_sign_in(config, bool(step_headers))
                full = url.strip().lower().startswith(("http://", "https://"))
                if path:
                    url = f"{base_url.rstrip('/')}/{path.lstrip('/')}"
                elif base_url and (not full or connection_headers or query):
                    # Refuses another site, so the sign-in does not go there.
                    url = connection_url(base_url, url)
                self._ssl_context = ssl_context_for(config)
                if url:
                    url = with_query(url, query)

        if not url:
            raise ValueError("API Sink: URL is required")

        records = _relation_to_dicts(ctx.conn, source, "__api_sink_export")

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "Revoluzen Flow/0.6.0",
            # As in HTTP Request: the step's sign-in wins over the
            # connection's, and a typed header wins over both.
            **connection_headers,
            **step_headers,
            **typed_headers,
        }

        def send(rows: Any) -> None:
            if not webhook:
                self._send_request(url, method, headers, json.dumps(rows, default=str).encode("utf-8"))
                return
            body, content_type = _webhook_body(self.params, rows if isinstance(rows, list) else [rows])
            self._send_request(url, method, {
                **headers, "Content-Type": content_type,
                **{k: v for k, v in typed_headers.items() if k.lower() == "content-type"},
                **_webhook_signature(str(self.params.get("secret") or ""), body),
            }, body)

        once = SendOnce(ctx, self.params, list(source.columns), "API Sink")
        if once.active:
            records = [records[i] for i in once.unsent(records)]
            if not records:
                return source  # every row was sent before

        if batch_mode == "bulk":
            # A list of rows in each request; with no rows, one empty list.
            size = batch_size or len(records) or 1
            for start in range(0, len(records) or 1, size):
                batch = records[start:start + size]
                send(batch)
                once.remember(batch)
        else:
            # Send one request per record
            for record in records:
                send(record)
                once.remember([record])

        return source

    def _send_request(self, url: str, method: str, headers: dict, body: bytes) -> dict:
        """Send HTTP request with retry and rate limit handling. Returns response info."""
        import time as _time
        max_retries = int(self.params.get("max_retries", 3))
        retry_delay = float(self.params.get("retry_delay", 1))
        timeout = int(self.params.get("timeout", 30))

        # API Sink POSTs the dataset out — validate the target, then refuse
        # redirects so a 3xx can't bounce it into an internal host after the
        # check (SSRF / data-exfiltration guard).
        try:
            _ssrf_check_url(url, allow_private_env=_HTTP_ALLOW_PRIVATE_ENV)
        except _SsrfBlockedError as exc:
            raise ValueError(f"API Sink: URL blocked by SSRF policy: {exc}") from exc

        opener = _no_redirect_opener(self._ssl_context)
        # A run keeps its errors. The path of a webhook address is often the
        # secret, and a key can travel in a query string.
        from http.client import HTTPException, InvalidURL
        from urllib.parse import urlsplit

        from revoluzen_flow.connections.http_auth import without_query
        webhook = self.params.get("connector_type") == "webhook"
        shown = (urlsplit(url).hostname or "the webhook address") if webhook else without_query(url)
        last_error = None
        for attempt in range(max_retries + 1):
            try:
                req = urllib.request.Request(url, method=method, headers=headers, data=body)
                with opener.open(req, timeout=timeout) as resp:
                    resp_body = resp.read().decode("utf-8", errors="replace")
                    return {"status": resp.status, "body": resp_body}
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code == 429 or exc.code >= 500:
                    if attempt < max_retries:
                        retry_after = exc.headers.get("Retry-After")
                        wait = float(retry_after) if retry_after else retry_delay * (2 ** attempt)
                        _time.sleep(min(wait, 60))
                        continue
                raise ValueError(f"API Sink: HTTP {exc.code} from {shown}: {exc.reason}") from exc
            except urllib.error.URLError as exc:
                last_error = exc
                if attempt < max_retries:
                    _time.sleep(retry_delay * (2 ** attempt))
                    continue
                raise ValueError(f"API Sink: cannot reach {shown}: {exc.reason}") from exc
            except (ValueError, HTTPException) as exc:
                if isinstance(exc, HTTPException) and not isinstance(exc, InvalidURL):
                    raise  # a broken reply; it names nothing we sent
                # Python's own message quotes the header or the address,
                # so a key would end up in the run's error.
                raise ValueError(
                    f"API Sink: the request to {shown.split()[0]} could not be made, so nothing was sent. Look for "
                    "a space or a line break in the address, a header, or the key, token or password."
                ) from None

        raise ValueError(f"API Sink: failed after {max_retries} retries: {last_error}")

    @staticmethod
    def default_params() -> dict[str, Any]:
        return {
            "connection_id": "", "url": "", "path": "", "method": "POST",
            "headers": {}, "auth_type": "none", "batch_mode": "bulk", "batch_size": 0,
            "max_retries": 3, "retry_delay": 1, "timeout": 30,
        }

    @staticmethod
    def param_schema() -> list[dict]:
        return [
            {"name": "connection_id", "type": "connection_picker", "label": "Connection",
             "tab": "Target",
             "description": "Select a saved REST API connection, or use URL below."},
            {"name": "url", "type": "text", "label": "URL",
             "tab": "Target",
             "placeholder": "https://api.example.com/ingest"},
            {"name": "path", "type": "text", "label": "API Path",
             "tab": "Target",
             "placeholder": "/v1/data",
             "description": "Appended to the connection's base_url."},
            {"name": "content_type", "type": "select", "label": "Content Type",
             "options": list(_WEBHOOK_CONTENT_TYPES), "default": "application/json", "tab": "Target",
             "show_when": {"connector_type": ["webhook"]}},
            {"name": "secret", "type": "password", "label": "Signing Key", "tab": "Target",
             "show_when": {"connector_type": ["webhook"]},
             "description": "Signs each request in the Standard Webhooks format (webhook-signature header)."},
            {"name": "payload_template", "type": "code", "label": "Payload Template", "tab": "Target",
             "show_when": {"connector_type": ["webhook"]},
             "description": "{row_count} and {data} (the rows as JSON) are filled in. Empty: the rows."},
            {"name": "method", "type": "select", "label": "HTTP Method",
             "options": ["POST", "PUT", "PATCH"], "default": "POST",
             "tab": "Target"},
            {"name": "headers", "type": "key_value", "label": "Extra Headers",
             "tab": "Target"},
            {"name": "auth_type", "type": "select", "label": "Auth Type",
             "options": ["none", "bearer", "basic", "api_key"], "default": "none", "tab": "Target",
             "description": "The step's own sign-in. It is used in place of the connection's."},
            {"name": "bearer_token", "type": "password", "label": "Bearer Token", "tab": "Target",
             "show_when": {"auth_type": ["bearer"]}},
            {"name": "username", "type": "text", "label": "Username", "tab": "Target",
             "show_when": {"auth_type": ["basic"]}},
            {"name": "password", "type": "password", "label": "Password", "tab": "Target",
             "show_when": {"auth_type": ["basic"]}},
            {"name": "api_key_header", "type": "text", "label": "API Key Header", "default": "X-API-Key",
             "tab": "Target", "show_when": {"auth_type": ["api_key"]}},
            {"name": "api_key_value", "type": "password", "label": "API Key Value", "tab": "Target",
             "show_when": {"auth_type": ["api_key"]}},
            {"name": "batch_mode", "type": "select", "label": "Batch Mode",
             "options": ["bulk", "per_record"], "default": "bulk",
             "tab": "Behavior",
             "description": "bulk = a list of rows in each request, per_record = one request per row."},
            {"name": "batch_size", "type": "number", "label": "Batch Size (rows per request)",
             "default": 0, "tab": "Behavior", "show_when": {"batch_mode": ["bulk"]},
             "description": "0 = all rows in one request."},
            {"name": "max_retries", "type": "number", "label": "Max Retries",
             "default": 3, "tab": "Reliability",
             "description": "Retry on 429/5xx errors with exponential backoff."},
            {"name": "retry_delay", "type": "number", "label": "Retry Delay (seconds)",
             "default": 1, "tab": "Reliability"},
            {"name": "timeout", "type": "number", "label": "Request Timeout (seconds)",
             "default": 30, "tab": "Reliability"},
            *({**p, "tab": "Reliability"} for p in SEND_ONCE_PARAMS),
        ]


# ── Webhook Sink ──

# WebhookSinkNode dropped from palette — POSTing data is covered by
# api_sink and the HTTP Request action. Class kept for legacy pipelines.
class WebhookSinkNode(BaseNode):
    """POST data to a webhook URL."""
    display_name = "Webhook Sink"
    category = "output"
    description = "POST data to a webhook URL"

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        source = _get_input(ctx, self.params)

        webhook_url = self.params.get("webhook_url", "")
        payload_template = self.params.get("payload_template", "")
        headers_extra = self.params.get("headers", {})
        include_metadata = self.params.get("include_metadata", True)

        if not webhook_url:
            raise ValueError("Webhook Sink: webhook_url is required")

        records = _relation_to_dicts(ctx.conn, source, "__webhook_sink_export")

        # Build payload
        if payload_template:
            # User-defined payload template — substitute {{row_count}} and {{data}}
            payload_str = payload_template.replace(
                "{{row_count}}", str(len(records))
            ).replace(
                "{{data}}", json.dumps(records, default=str)
            )
            body = payload_str.encode("utf-8")
        else:
            payload: dict[str, Any] = {"data": records}
            if include_metadata:
                payload["metadata"] = {
                    "source": "revoluzen-flow",
                    "row_count": len(records),
                    "columns": source.columns,
                }
            body = json.dumps(payload, default=str).encode("utf-8")

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "Revoluzen Flow/0.6.0",
        }
        headers.update(headers_extra)

        # Webhook Sink POSTs the dataset out — same SSRF + no-redirect guard.
        try:
            _ssrf_check_url(webhook_url, allow_private_env=_HTTP_ALLOW_PRIVATE_ENV)
        except _SsrfBlockedError as exc:
            raise ValueError(f"Webhook Sink: URL blocked by SSRF policy: {exc}") from exc

        req = urllib.request.Request(webhook_url, method="POST", headers=headers, data=body)
        # Only the host goes in an error, which is kept with the run: the rest
        # of a webhook URL is often the secret.
        from urllib.parse import urlsplit
        webhook_host = urlsplit(webhook_url).hostname or "the webhook URL"
        try:
            with _no_redirect_opener().open(req, timeout=30):
                pass
        except urllib.error.HTTPError as exc:
            raise ValueError(
                f"Webhook Sink: HTTP {exc.code} from {webhook_host}: {exc.reason}"
            ) from exc
        except urllib.error.URLError as exc:
            raise ValueError(
                f"Webhook Sink: cannot reach {webhook_host}: {exc.reason}"
            ) from exc

        return source

    @staticmethod
    def default_params() -> dict[str, Any]:
        return {
            "webhook_url": "", "payload_template": "", "headers": {},
            "include_metadata": True,
        }

    @staticmethod
    def param_schema() -> list[dict]:
        return [
            {"name": "webhook_url", "type": "text", "label": "Webhook URL", "required": True,
             "placeholder": "https://hooks.slack.com/services/..."},
            {"name": "headers", "type": "key_value", "label": "Extra Headers"},
            {"name": "include_metadata", "type": "boolean", "label": "Include Metadata",
             "default": True,
             "description": "Add row_count, columns, and source info to the payload."},
            {"name": "payload_template", "type": "code", "label": "Custom Payload Template",
             "description": "JSON template with {{data}} and {{row_count}} placeholders. "
                            "Leave empty for default payload structure."},
        ]


# ── Email Sink ──

# The names the step's form saves, and the names it read until 2026-12-31.
_OLDER_EMAIL_NAMES = {"username": "smtp_user", "password": "smtp_password", "body": "body_text",
                      "attachment_format": "attach_format"}
_EMAIL_ATTACHMENTS = {
    "csv": (".csv", "text/csv"),
    "json": (".json", "application/json"),
    "xlsx": (".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "parquet": (".parquet", "application/octet-stream"),
    "none": ("", ""),
}


def _email_setting(params: dict, name: str) -> str:
    """A setting by the name the form saves, or by its older name."""
    value = params.get(name)
    if value is None:
        value = params.get(_OLDER_EMAIL_NAMES[name])
    return "" if value is None else str(value)


@register(StepType.EMAIL_SINK)
class EmailSinkNode(BaseNode):
    """Send data via email using SMTP."""
    display_name = "Email Sink"
    category = "output"
    description = "Send data via email (SMTP)"

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        source = _get_input(ctx, self.params)

        # The mail server typed in the step. Older pipelines have one; the
        # form asks for a saved connection, which is used in place of it.
        smtp_port = int(self.params.get("smtp_port") or 587)
        smtp = {
            "host": self.params.get("smtp_host", ""), "port": smtp_port,
            "user": _email_setting(self.params, "username"),
            "password": _email_setting(self.params, "password"),
            "from": self.params.get("from_address", ""),
            "security": "ssl" if smtp_port == 465 else ("tls" if self.params.get("use_tls", True) else "none"),
        }
        to_addrs = self.params.get("to_addresses", [])
        subject = str(self.params.get("subject", "Revoluzen Flow Pipeline Output"))
        body_text = _email_setting(self.params, "body")
        attach_format = _email_setting(self.params, "attachment_format").strip().lower() or "csv"
        connection_id = self.params.get("connection_id", "")

        if connection_id:
            from revoluzen_flow.nodes.db_source import _get_connection_config
            result = _get_connection_config(connection_id)
            if result:
                from revoluzen_flow.nodes.flow_control import SendEmailNode
                own_sender = smtp["from"]
                smtp = SendEmailNode._smtp_from_connection(*result)
                smtp["from"] = smtp["from"] or own_sender

        if not smtp["host"]:
            raise ValueError("Email Sink: SMTP host is required")
        if not to_addrs:
            raise ValueError("Email Sink: at least one recipient address is required")
        if isinstance(to_addrs, str):
            to_addrs = [addr.strip() for addr in to_addrs.split(",") if addr.strip()]
        if attach_format not in _EMAIL_ATTACHMENTS:
            raise ValueError(f"Email Sink: the attachment format '{attach_format}' is not one this step makes. "
                             f"Choose {', '.join(_EMAIL_ATTACHMENTS)}. Nothing was sent.")

        # The email holds the rows as one attachment, so rows that were sent
        # before are taken out of it. With none left there is no email.
        given, once, rows = source, SendOnce(ctx, self.params, list(source.columns), "Email Sink"), []
        if once.active:
            table = ctx.scoped_name("__email_sink_rows")
            ctx.conn.register("__email_sink_input", source)
            ctx.conn.execute(f'CREATE OR REPLACE TEMP TABLE "{table}" AS '
                             "SELECT *, row_number() OVER () - 1 AS __row_no FROM __email_sink_input")
            source = ctx.conn.sql(f'SELECT * EXCLUDE (__row_no) FROM "{table}" ORDER BY __row_no')
            rows = _relation_to_dicts(ctx.conn, source, "__email_sink_export")
            keep = once.unsent(rows)
            if not keep:
                return given
            rows = [rows[i] for i in keep]
            wanted = ", ".join(map(str, keep))
            source = ctx.conn.sql(f'SELECT * EXCLUDE (__row_no) FROM "{table}" '
                                  f"WHERE __row_no IN ({wanted}) ORDER BY __row_no")

        # Build attachment
        suffix, mime_type = _EMAIL_ATTACHMENTS[attach_format]

        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp_path = tmp.name

        try:
            ctx.conn.register("__email_sink_data", source)
            if attach_format == "json":
                ctx.conn.sql(f"COPY __email_sink_data TO '{tmp_path}' (FORMAT JSON, ARRAY true)")
            elif attach_format == "parquet":
                ctx.conn.sql(f"COPY __email_sink_data TO '{tmp_path}' (FORMAT PARQUET)")
            elif attach_format == "xlsx":
                from revoluzen_flow.nodes.file_node import FileSinkNode
                FileSinkNode({})._write(ctx, source, tmp_path, "excel")
            elif attach_format == "csv":
                ctx.conn.sql(f"COPY __email_sink_data TO '{tmp_path}' (FORMAT CSV, HEADER)")

            row_count = ctx.conn.sql("SELECT count(*) FROM __email_sink_data").fetchall()[0][0]
            columns = source.columns

            def fill(text: str) -> str:
                from datetime import date
                return text.replace("{row_count}", str(row_count)).replace("{date}", date.today().isoformat())

            # Build email
            msg = EmailMessage()
            msg["Subject"] = fill(subject)
            msg["From"] = smtp["from"] or smtp["user"]
            msg["To"] = ", ".join(to_addrs)

            if body_text:
                msg.set_content(fill(body_text))
            else:
                attached = "" if attach_format == "none" else f"\n\nData is attached as {attach_format.upper()}."
                msg.set_content(
                    f"Revoluzen Flow Pipeline Output\n\n"
                    f"Rows: {row_count}\n"
                    f"Columns: {', '.join(columns)}{attached}"
                )

            if attach_format != "none":
                with open(tmp_path, "rb") as f:
                    attachment_data = f.read()

                maintype, subtype = mime_type.split("/")
                msg.add_attachment(
                    attachment_data,
                    maintype=maintype,
                    subtype=subtype,
                    filename=f"pipeline_output{suffix}",
                )

            # Send
            connect = smtplib.SMTP_SSL if smtp["security"] == "ssl" else smtplib.SMTP
            server = connect(smtp["host"], smtp["port"], timeout=30)
            if smtp["security"] == "tls":
                server.starttls()

            if smtp["user"] and smtp["password"]:
                server.login(smtp["user"], smtp["password"])

            server.send_message(msg)
            once.remember(rows)
            server.quit()
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

        return given

    @staticmethod
    def default_params() -> dict[str, Any]:
        return {
            "connection_id": "", "smtp_host": "", "smtp_port": 587,
            "username": "", "password": "", "use_tls": True,
            "from_address": "", "to_addresses": [], "subject": "Revoluzen Flow Pipeline Output",
            "body": "", "attachment_format": "csv",
        }

    @staticmethod
    def param_schema() -> list[dict]:
        return [
            {"name": "connection_id", "type": "connection_picker", "label": "Connection",
             "description": "Select a saved SMTP connection, or fill fields below."},
            {"name": "smtp_host", "type": "text", "label": "SMTP Host", "required": True,
             "placeholder": "smtp.gmail.com"},
            {"name": "smtp_port", "type": "number", "label": "SMTP Port", "default": 587},
            {"name": "username", "type": "text", "label": "Username",
             "placeholder": "user@example.com"},
            {"name": "password", "type": "password", "label": "Password"},
            {"name": "use_tls", "type": "boolean", "label": "Use TLS", "default": True},
            {"name": "from_address", "type": "text", "label": "From Address",
             "placeholder": "pipeline@example.com",
             "description": "Defaults to SMTP username if not set."},
            {"name": "to_addresses", "type": "text", "label": "To Addresses", "required": True,
             "placeholder": "user@example.com, team@example.com",
             "description": "Comma-separated email addresses."},
            {"name": "subject", "type": "text", "label": "Subject",
             "default": "Revoluzen Flow Pipeline Output"},
            {"name": "body", "type": "code", "label": "Email Body",
             "description": "Plain text. {row_count} and {date} are filled in, also in the subject. "
                            "Leave empty for a summary of the rows."},
            {"name": "attachment_format", "type": "select", "label": "Attachment Format",
             "options": list(_EMAIL_ATTACHMENTS), "default": "csv",
             "description": "none = an email without the rows."},
            *SEND_ONCE_PARAMS,
        ]


# ── Delta Sink ──

def _delta_partition_columns(value: Any) -> list[str]:
    """Partition columns from the step: a list, or a comma-separated string."""
    if not value:
        return []
    if isinstance(value, str):
        items: list[Any] = value.split(",")
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        items = [value]
    return [str(item).strip() for item in items if str(item).strip()]


def _delta_storage_options(value: Any) -> dict[str, str] | None:
    """Storage options as key/value text. Older steps saved them as JSON text."""
    if not value:
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise ValueError("Delta Sink: Storage Options must be key and value pairs.") from None
    if not isinstance(value, dict):
        raise ValueError("Delta Sink: Storage Options must be key and value pairs.")
    options = {
        str(key).strip(): str(val)
        for key, val in value.items()
        if str(key).strip() and val not in (None, "")
    }
    return options or None


def _delta_merge_predicate(keys: Any, predicate: Any) -> str:
    """The merge condition: the one typed on the step, or one built from the keys."""
    typed = str(predicate or "").strip()
    if typed:
        return typed
    columns = _delta_partition_columns(keys)
    if not columns:
        raise ValueError(
            "Delta Sink: Merge needs Merge Key Columns or a Merge Predicate, "
            "so it knows which rows are the same."
        )

    def quoted(name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    return " AND ".join(f"target.{quoted(c)} = source.{quoted(c)}" for c in columns)


@register(StepType.DELTA_SINK)
class DeltaSinkNode(BaseNode):
    """Write data as a Delta Lake table: Parquet files plus a `_delta_log`."""
    display_name = "Delta Lake Sink"
    category = "output"
    description = "Write data as a Delta Lake table"

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        source = _get_input(ctx, self.params)

        table_path = str(self.params.get("table_path") or "").strip()
        if not table_path:
            raise ValueError("Delta Sink: table_path is required")

        # A cloud address (s3://, abfss://, gs://) is used as typed. Only a
        # plain relative folder goes under the data folder.
        if "://" not in table_path and not os.path.isabs(table_path):
            table_path = os.path.join(ctx.data_dir, table_path)

        # The step form saves `write_mode`. `mode` is the older name, still read
        # so pipelines saved through the API keep their choice. Before
        # 2026-11-11 the form's choice was never read: every run overwrote,
        # even with Append picked.
        mode = str(
            self.params.get("write_mode") or self.params.get("mode") or "overwrite"
        ).strip().lower()
        if mode not in ("overwrite", "append", "merge"):
            raise ValueError(
                f"Delta Sink: Write Mode must be overwrite, append or merge, not '{mode}'."
            )
        partition_by = _delta_partition_columns(self.params.get("partition_by"))
        storage_options = _delta_storage_options(self.params.get("storage_options"))
        predicate = (
            _delta_merge_predicate(self.params.get("merge_keys"), self.params.get("merge_predicate"))
            if mode == "merge" else ""
        )
        # Schema Mode: the form shows "overwrite" until changed, meaning an
        # overwrite may change the columns. "merge" lets an append or merge add
        # new columns. Anything else keeps the table's columns as they are.
        schema_mode = str(self.params.get("schema_mode") or "overwrite").strip().lower()

        # 2026-11-11: without the deltalake package this used to write plain
        # Parquet files with no `_delta_log`. No Delta reader can open that
        # folder, yet the run reported success. Refuse instead.
        try:
            import deltalake  # type: ignore  # noqa: F401
        except ImportError:
            raise ValueError(
                "Delta Lake Sink needs an add-on that isn't included in this "
                "Revoluzen Flow install, so nothing was written. Ask whoever set "
                "up Revoluzen Flow to add the Delta Lake add-on."
            ) from None

        self._write_with_deltalake(
            ctx, source, table_path, mode, partition_by,
            storage_options=storage_options, schema_mode=schema_mode, predicate=predicate,
        )
        return source

    @staticmethod
    def _write_with_deltalake(ctx: ExecutionContext, source: duckdb.DuckDBPyRelation,
                               table_path: str, mode: str,
                               partition_by: list[str], *,
                               storage_options: dict[str, str] | None = None,
                               schema_mode: str = "",
                               predicate: str = ""):
        """Write using the deltalake Python library."""
        import deltalake  # type: ignore

        ctx.conn.register("__delta_sink_data", source)
        # DuckDB hands the rows over as a stream that keeps the run's
        # connection busy until it is read to the end. A write that fails part
        # way would leave every later step unable to query, so close it.
        data = ctx.conn.sql("SELECT * FROM __delta_sink_data").arrow()
        try:
            if mode == "merge":
                from deltalake.exceptions import TableNotFoundError  # type: ignore

                try:
                    table = deltalake.DeltaTable(table_path, storage_options=storage_options)
                except TableNotFoundError:
                    table = None
                if table is not None:
                    (
                        table.merge(
                            source=data, predicate=predicate,
                            source_alias="source", target_alias="target",
                            merge_schema=schema_mode == "merge",
                        )
                        .when_matched_update_all()
                        .when_not_matched_insert_all()
                        .execute()
                    )
                    return
                # First run: there is no table to merge into yet, so create it.
                mode = "overwrite"

            write_kwargs: dict[str, Any] = {"mode": mode}
            if partition_by:
                write_kwargs["partition_by"] = partition_by
            if storage_options:
                write_kwargs["storage_options"] = storage_options
            if schema_mode == "merge":
                write_kwargs["schema_mode"] = "merge"
            elif schema_mode == "overwrite" and mode == "overwrite":
                write_kwargs["schema_mode"] = "overwrite"
            deltalake.write_deltalake(table_path, data, **write_kwargs)
        finally:
            # duckdb 1.4+ returns a stream reader; older versions a table.
            close = getattr(data, "close", None)
            if close is not None:
                close()

    @staticmethod
    def default_params() -> dict[str, Any]:
        return {"table_path": "", "write_mode": "overwrite", "partition_by": []}

    @staticmethod
    def param_schema() -> list[dict]:
        return [
            {"name": "table_path", "type": "text", "label": "Table Path", "required": True,
             "placeholder": "lakehouse/silver/customers",
             "description": "Folder for the Delta Lake table: a path inside the data folder, "
                            "or a cloud address such as s3://bucket/customers."},
            {"name": "write_mode", "type": "select", "label": "Write Mode",
             "options": ["overwrite", "append", "merge"], "default": "overwrite",
             "description": "overwrite = replace the table, append = add rows, "
                            "merge = update rows whose keys match and add the rest."},
            {"name": "merge_keys", "type": "column_list", "label": "Merge Key Columns",
             "show_when": {"write_mode": ["merge"]},
             "description": "Columns that identify a row, e.g. id. Used when no Merge Predicate is given."},
            {"name": "merge_predicate", "type": "text", "label": "Merge Predicate",
             "show_when": {"write_mode": ["merge"]},
             "description": "Optional condition such as source.id = target.id. Wins over Merge Key Columns."},
            {"name": "partition_by", "type": "column_list", "label": "Partition By",
             "description": "Columns to partition the data by (e.g. date, region)."},
            {"name": "storage_options", "type": "key_value", "label": "Storage Options",
             "description": "Sign-in and settings for a cloud address, e.g. AWS_ACCESS_KEY_ID. Stored encrypted."},
            {"name": "schema_mode", "type": "select", "label": "Schema Mode",
             "options": ["overwrite", "merge"], "default": "overwrite",
             "description": "overwrite = an overwrite may change the columns; "
                            "merge = an append or merge may add new columns."},
        ]


# ── Warehouse Sink ──

@register(StepType.WAREHOUSE_SINK)
class WarehouseSinkNode(BaseNode):
    """Write data to a data warehouse with schema evolution support.

    Wraps DB_SINK with automatic CREATE TABLE or ALTER TABLE to handle
    new columns gracefully.
    """
    display_name = "Warehouse Sink"
    category = "output"
    description = "Write to a data warehouse with schema evolution"

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        source = _get_input(ctx, self.params)
        # Apply Mapping-tab settings (rename + skip) to the source
        # relation BEFORE any schema-evolution / table-create logic
        # below runs against its columns. No-op when the Mapping tab
        # hasn't been touched.
        from revoluzen_flow.nodes._column_mapping import apply_column_mapping
        flag = str(self.params.get("tombstone_column") or "").strip()
        skipped = list(self.params.get("skipped_columns") or [])
        self._flag, self._flag_skipped = "", False
        if flag and self._mode() == "merge":
            if flag not in source.columns:
                raise ValueError(
                    f"Warehouse Sink: the Tombstone Column '{flag}' is not in this step's input, so nothing was "
                    f"written. Columns: {', '.join(source.columns)}.")
            # A flag skipped on the Mapping tab still marks the deletes; it is
            # only not written.
            self._flag_skipped = flag.lower() in {str(c).lower() for c in skipped}
            self._flag = flag if self._flag_skipped else (self.params.get("column_mappings") or {}).get(flag, flag)
            skipped = [c for c in skipped if str(c).lower() != flag.lower()]
        source = apply_column_mapping(
            source, {**self.params, "skipped_columns": skipped,
                     "column_mappings": {k: v for k, v in (self.params.get("column_mappings") or {}).items()
                                         if not (self._flag_skipped and k == flag)}})

        table = self.params.get("table_name") or self.params.get("table") or ""
        schema_name = self.params.get("schema", "public")
        mode = self._mode()
        connection_id = self.params.get("connection_id", "")
        auto_evolve = self.params.get("auto_evolve", True)

        if not table:
            raise ValueError("Warehouse Sink: table name is required")
        if not connection_id and any(self.params.get(k) for k in ("table_name", "connection_string", "credentials")):
            # Saved for a real warehouse. In memory, its rows would be gone when
            # the run ends, with the run reported as a success.
            raise ValueError(
                "Warehouse Sink: pick a saved connection. Details typed on the step are not used, so nothing "
                "would reach the warehouse. Add it under Connections, then choose it here.")
        if not connection_id and mode == "merge":
            raise ValueError("Warehouse Sink: merge needs a saved connection. Nothing was written.")

        # If no connection, use DuckDB in-memory with schema evolution
        if not connection_id:
            return self._write_duckdb(ctx, source, table, schema_name, mode, auto_evolve)

        # Real database — delegate to DB Sink logic with schema evolution
        return self._write_real(ctx, source, table, schema_name, mode,
                                connection_id, auto_evolve)

    def _write_duckdb(self, ctx: ExecutionContext, source: duckdb.DuckDBPyRelation,
                       table: str, schema_name: str, mode: str,
                       auto_evolve: bool) -> duckdb.DuckDBPyRelation:
        """Write to DuckDB in-memory with schema-policy-driven evolution."""
        ctx.conn.register("__wh_sink_data", source)
        full_table = f'"{schema_name}"."{table}"' if schema_name != "public" else f'"{table}"'

        pre_sql = (self.params.get("pre_sql") or "").strip()
        post_sql = (self.params.get("post_sql") or "").strip()
        policy_value = _resolve_schema_policy(self.params)
        display_name = f"{schema_name}.{table}" if schema_name else table

        if pre_sql:
            ctx.conn.sql(pre_sql)

        if mode == "create":
            # Explicit "drop and recreate" — policy doesn't gate this
            # path (the user opted into wholesale replacement). We
            # still emit an event when the previous shape differed so
            # the audit trail captures the recreate.
            ctx.conn.sql(f"CREATE OR REPLACE TABLE {full_table} AS SELECT * FROM __wh_sink_data")
        elif mode == "append":
            # Read the existing column shape from DuckDB's information_schema.
            # Tuple is (name, data_type, is_nullable) — keep all three so the
            # policy can see nullability and type drift, not just adds/drops.
            try:
                existing_rows = ctx.conn.sql(
                    "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                    f"WHERE table_name = '{table}'"
                ).fetchall()
            except Exception:
                existing_rows = []

            existing_cols = [
                {"name": r[0], "type": r[1], "nullable": str(r[2]).upper() != "NO"}
                for r in existing_rows
            ]
            incoming_cols = [
                {"name": c, "type": str(t), "nullable": True}
                for c, t in zip(source.columns, source.types)
            ]

            if not existing_cols:
                # Table doesn't exist — first write, policy short-circuits to ok.
                ctx.conn.sql(
                    f"CREATE TABLE {full_table} AS SELECT * FROM __wh_sink_data"
                )
            else:
                decision = evaluate_policy(existing_cols, incoming_cols, policy_value)
                if not decision.ok:
                    _publish_warehouse_drift_event(
                        ctx,
                        step_id=self.params.get("_step_id", ""),
                        table_name=display_name,
                        decision=decision,
                        applied=False,
                        rejection_reason=decision.rejection_reason or "",
                    )
                    decision.raise_if_rejected()

                # Apply additive changes when the policy allows.
                for add in decision.adds:
                    ctx.conn.sql(
                        f'ALTER TABLE {full_table} ADD COLUMN "{add.column}" {add.to_type or "VARCHAR"}'
                    )
                # DuckDB ALTER TABLE doesn't widen types in-place generically;
                # widening is silently safe at INSERT time when DuckDB coerces
                # the narrower source into the wider destination. So the
                # widen + force passes are no-ops here — the INSERT below
                # carries the values across. The event still fires below.

                ctx.conn.sql(f"INSERT INTO {full_table} SELECT * FROM __wh_sink_data")

                if decision.has_drift:
                    _publish_warehouse_drift_event(
                        ctx,
                        step_id=self.params.get("_step_id", ""),
                        table_name=display_name,
                        decision=decision,
                        applied=True,
                    )
        elif mode == "truncate":
            try:
                ctx.conn.sql(f"DELETE FROM {full_table}")
            except Exception:
                ctx.conn.sql(
                    f"CREATE TABLE {full_table} AS SELECT * FROM __wh_sink_data WHERE false"
                )
            ctx.conn.sql(f"INSERT INTO {full_table} SELECT * FROM __wh_sink_data")

        if post_sql:
            ctx.conn.sql(post_sql)

        return source

    def _mode(self) -> str:
        """The write mode the form shows, in this step's words.

        The form saved `table_name`, `write_mode` and `primary_keys`; until
        2026-12-23 this step read only `table`, `mode` and `merge_key`, so a
        step made in the form never ran. The form shows Append for a step with
        its table name and no write mode."""
        from revoluzen_flow.nodes.activities import WRITE_MODE_WORDS
        saved = str(self.params.get("write_mode") or "").strip().lower()
        mode = WRITE_MODE_WORDS.get(saved, saved) or (
            "append" if self.params.get("table_name") else str(self.params.get("mode") or "create").strip().lower())
        if mode not in ("create", "append", "truncate", "merge"):
            # An unknown mode wrote nothing, and the run was reported as a success.
            raise ValueError(f"Warehouse Sink: unknown write mode {mode!r}. Nothing was written.")
        return mode

    def _write_warehouse(self, ctx: ExecutionContext, source: duckdb.DuckDBPyRelation,
                         table: str, mode: str, dialect: str) -> duckdb.DuckDBPyRelation:
        """Append to or replace a cloud warehouse table, through the writer the
        Database destination uses for the same connections (connectors/jdbc.py)."""
        from revoluzen_flow.connectors.jdbc import REPLACE_DIALECTS, JdbcSinkNode

        saved = str(self.params.get("write_mode") or "").strip().lower()
        if not saved and not self.params.get("mode"):
            mode = "append"  # as the Database destination does on these connections
        if mode == "create" and saved and dialect in REPLACE_DIALECTS:
            mode = "truncate"  # the form's Overwrite: delete the rows, then add the new ones
        if mode != "append" and not (mode == "truncate" and dialect in REPLACE_DIALECTS):
            choices = "append or truncate" if dialect in REPLACE_DIALECTS else "append"
            raise ValueError(
                f"Warehouse Sink: write mode '{saved or mode}' is not available for {dialect} connections, so "
                f"nothing was written. Choose {choices}.")
        schema = str(self.params.get("schema") or "").strip()
        if schema == "public" and dialect not in ("snowflake", "redshift"):
            schema = ""  # this step's default, which the others do not have
        JdbcSinkNode({**self.params, "dialect": dialect, "table": table, "schema": schema,
                      "mode": mode}).execute(ctx)
        return source

    def _parse_merge_key(self) -> list[str]:
        """B2.1 — the key columns as a clean list: the form's `primary_keys`,
        or a comma-separated `merge_key`. Empty list when unset."""
        raw = self.params.get("primary_keys") or self.params.get("merge_key") or self.params.get("merge_on") or ""
        if isinstance(raw, (list, tuple)):
            return [str(c).strip() for c in raw if str(c).strip()]
        raw = str(raw).strip()
        if not raw:
            return []
        return [c.strip() for c in raw.split(",") if c.strip()]

    @staticmethod
    def _normalize_dialect(conn_type: str) -> str:
        """Map a connection's conn_type onto the bulk-load registry's
        dialect key (the registry uses 'postgresql', not 'postgres')."""
        aliases = {
            "postgres": "postgresql", "postgresql": "postgresql",
            "mssql": "mssql", "sqlserver": "mssql",
            "snowflake": "snowflake", "redshift": "redshift",
            "bigquery": "bigquery", "duckdb": "duckdb",
        }
        c = (conn_type or "").lower()
        return aliases.get(c, c)

    def _write_merge(self, ctx: ExecutionContext, source: duckdb.DuckDBPyRelation,
                      table: str, schema_name: str, conn_type: str,
                      config: dict) -> duckdb.DuckDBPyRelation:
        """B2.1 — upsert via the bulk-load MERGE path. Maps the
        operator's merge_key onto BulkLoadRequest.primary_key so the
        existing per-dialect MERGE / ON CONFLICT generation runs. Returns
        the source relation unchanged (passthrough).

        [LIVE-SMOKE] the actual MERGE execution needs a live warehouse;
        this method's wiring (key mapping + loader selection + request
        construction) is unit-tested with a fake loader."""
        merge_key = self._parse_merge_key()
        if not merge_key:
            raise ValueError(
                "Warehouse Sink: merge mode requires Merge Key Column(s). "
                "Set the natural key column(s) used to match rows for upsert."
            )
        from revoluzen_flow.engine.bulk_load import registry as _bl_reg
        from revoluzen_flow.engine.bulk_load.types import BulkLoadRequest
        dialect = self._normalize_dialect(conn_type)
        loader = _bl_reg.get(dialect)
        if loader is None or not loader.is_available():
            raise ValueError(
                f"Warehouse Sink: merge mode needs an installed bulk loader "
                f"for '{conn_type}'. Install the driver, or use append mode."
            )
        rows, deleted = source, []
        flag = getattr(self, "_flag", "")
        if flag:
            from revoluzen_flow.engine.bulk_load.deletes import check_can_delete, split_deleted
            check_can_delete(dialect)
            rows, deleted = split_deleted(ctx, source, flag, keep_flag=not self._flag_skipped, keys=merge_key)
        req = BulkLoadRequest(
            conn_type=dialect,
            config=config,
            table=table,
            schema_name=schema_name if schema_name is not None else "public",
            mode="merge",
            primary_key=merge_key,
            relation=rows,
            duckdb_conn=ctx.conn,
            columns=list(rows.columns),
        )
        loader.load(req)
        if deleted:
            from revoluzen_flow.engine.bulk_load.deletes import delete_rows
            delete_rows(loader, req, deleted)
        return source

    def _write_real(self, ctx: ExecutionContext, source: duckdb.DuckDBPyRelation,
                     table: str, schema_name: str, mode: str,
                     connection_id: str, auto_evolve: bool) -> duckdb.DuckDBPyRelation:
        """Write to a real database with schema evolution and proper types."""
        from revoluzen_flow.nodes.db_source import _get_connection_config
        result = _get_connection_config(connection_id)
        if not result:
            raise ValueError(f"Warehouse Sink: connection '{connection_id}' not found")

        config, conn_type = result

        # B2.1 (2026-06-08, docs/design/backfill-ux-1.2.md) — merge
        # (upsert) mode delegates to the bulk-load MERGE path, which
        # already implements per-dialect upsert keyed on primary_key
        # (postgres ON CONFLICT, mssql / snowflake MERGE). We map the
        # operator's merge_key onto primary_key here. Handled BEFORE the
        # create/append/truncate connection block so the two write
        # paths' connection lifecycles don't interleave.
        # [LIVE-SMOKE] real-warehouse upsert correctness must be verified
        # against a live DB before relying on it.
        from revoluzen_flow.nodes.generic import _DIALECT_CONNECTION_TYPES
        if mode == "merge":
            if (self.params.get("pre_sql") or "").strip() or (self.params.get("post_sql") or "").strip():
                raise ValueError(
                    "Warehouse Sink: merge does not run Pre-SQL or Post-SQL, so nothing was written. "
                    "Clear them, and use Execute SQL steps around this one.")
            from revoluzen_flow.nodes.guardrails import check_merge_keys
            keys = self._parse_merge_key()
            if keys:  # _write_merge asks for them
                check_merge_keys(source, keys, label="Warehouse Sink")
            # The connection form saves `username`; a loader may read `user`.
            if config.get("username") and not config.get("user"):
                config = {**config, "user": config["username"]}
            if conn_type in _DIALECT_CONNECTION_TYPES and schema_name in ("", None, "public"):
                # The schema Append writes to: the step's, or else the connection's.
                # Snowflake calls it PUBLIC. BigQuery has none: its loader takes the
                # connection's dataset.
                schema_name = str(self.params.get("schema") or config.get("schema") or "public")
                schema_name = {"snowflake": schema_name.upper(), "redshift": schema_name}.get(conn_type, "")
            return self._write_merge(ctx, source, table, schema_name,
                                     conn_type, config)
        if conn_type in _DIALECT_CONNECTION_TYPES:
            return self._write_warehouse(ctx, source, table, mode, conn_type)

        batch_size = max(int(self.params.get("batch_size", 1000)), 1)
        pre_sql = (self.params.get("pre_sql") or "").strip()
        post_sql = (self.params.get("post_sql") or "").strip()

        # Extract data
        ctx.conn.register("__wh_sink_export", source)
        columns = source.columns
        types = source.types
        from revoluzen_flow.nodes._zoned_times import fetch_rows
        rows = fetch_rows(ctx.conn.sql("SELECT * FROM __wh_sink_export"), ctx.conn)
        if schema_name == "public" and conn_type in ("mysql", "sqlite"):
            schema_name = ""  # the setting's default, which these don't have
        elif schema_name == "public" and conn_type == "mssql":
            schema_name = "dbo"  # nor SQL Server, where the name is taken by a role

        # Get database connection
        db_conn = self._connect(conn_type, config)
        try:
            cur = db_conn.cursor()
            # Until 2026-12-23 every name was in double quotes, which MySQL reads as text.
            from revoluzen_flow.nodes.activities import _quote_ident
            parts = [p for p in (schema_name, table) if p]
            full_table = ".".join(_quote_ident(p, conn_type) for p in parts)

            # Pre-write SQL
            if pre_sql:
                cur.execute(pre_sql)

            if conn_type == "mysql" and mode != "create":
                from revoluzen_flow.nodes._zoned_times import mysql_timestamp_rows
                rows = mysql_timestamp_rows(cur, parts, list(columns), rows)

            if mode == "create":
                # Drop and recreate with proper types
                try:
                    cur.execute(f"DROP TABLE IF EXISTS {full_table}")
                except Exception:
                    pass

                col_defs = self._typed_col_defs(columns, types, conn_type)
                cur.execute(f"CREATE TABLE {full_table} ({col_defs})")
                self._insert_rows(cur, full_table, columns, rows, conn_type,
                                  batch_size)

            elif mode == "append":
                # Policy-driven schema evolution. See schema_policy.py
                # for the four-value enum + acceptance rules.
                policy_value = _resolve_schema_policy(self.params)
                display_name = f"{schema_name}.{table}" if schema_name else table

                existing_types = self._get_existing_columns(
                    cur, table, schema_name, conn_type
                )
                if existing_types is None:
                    # Table doesn't exist — first write. Policy short-
                    # circuits to ok and we create with proper types.
                    col_defs = self._typed_col_defs(columns, types, conn_type)
                    cur.execute(f"CREATE TABLE {full_table} ({col_defs})")
                else:
                    # The policy compares column names. A type counts as
                    # changed only where the database would round or cut
                    # the values without an error; it refuses any other
                    # value that doesn't fit by itself. Until 2026-12-23
                    # every existing column was called VARCHAR here, so a
                    # second append failed on any column that isn't text.
                    incoming_types = {c.lower(): str(t) for c, t in zip(columns, types)}
                    existing_for_policy = []
                    for c, held in existing_types.items():
                        given = incoming_types.get(c.lower(), held)
                        existing_for_policy.append({
                            "name": c, "nullable": True,
                            "type": held if _cuts_values(conn_type, held, given) else given,
                        })
                    incoming_for_policy = [
                        {"name": c, "type": str(t), "nullable": True}
                        for c, t in zip(columns, types)
                    ]
                    decision = evaluate_policy(
                        existing_for_policy, incoming_for_policy, policy_value,
                    )
                    if not decision.ok:
                        _publish_warehouse_drift_event(
                            ctx,
                            step_id=self.params.get("_step_id", ""),
                            table_name=display_name,
                            decision=decision,
                            applied=False,
                            rejection_reason=decision.rejection_reason or "",
                        )
                        decision.raise_if_rejected()

                    for add in decision.adds:
                        sql_type = self._map_type(add.to_type or "VARCHAR", conn_type)
                        add_column = "ADD" if conn_type == "mssql" else "ADD COLUMN"
                        cur.execute(
                            f'ALTER TABLE {full_table} {add_column} {_quote_ident(add.column, conn_type)} {sql_type}'
                        )

                    if decision.has_drift:
                        _publish_warehouse_drift_event(
                            ctx,
                            step_id=self.params.get("_step_id", ""),
                            table_name=display_name,
                            decision=decision,
                            applied=True,
                        )

                self._insert_rows(cur, full_table, columns, rows, conn_type,
                                  batch_size)

            elif mode == "truncate":
                try:
                    cur.execute(f"DELETE FROM {full_table}")
                except Exception:
                    col_defs = self._typed_col_defs(columns, types, conn_type)
                    cur.execute(f"CREATE TABLE {full_table} ({col_defs})")
                self._insert_rows(cur, full_table, columns, rows, conn_type,
                                  batch_size)

            # Post-write SQL
            if post_sql:
                cur.execute(post_sql)

            db_conn.commit()
        finally:
            db_conn.close()

        return source

    @staticmethod
    def _connect(conn_type: str, config: dict):
        """Create a database connection based on type."""
        host = config.get("host")
        port = config.get("port")
        database = config.get("database")
        user = config.get("user") or config.get("username")
        password = config.get("password")
        schema = config.get("schema")

        if conn_type == "sqlite":
            import sqlite3

            from revoluzen_flow.connections.sqlite_path import sqlite_db_path
            return sqlite3.connect(sqlite_db_path(config) or "")
        elif conn_type == "postgresql":
            import psycopg2  # type: ignore
            return psycopg2.connect(
                host=host, port=port or 5432, dbname=database,
                user=user, password=password, connect_timeout=10,
                options=f"-c search_path={schema}" if schema else None,
            )
        elif conn_type == "mysql":
            import pymysql  # type: ignore
            return pymysql.connect(
                host=host, port=int(port or 3306), database=database,
                user=user, password=password, connect_timeout=10,
            )
        elif conn_type == "mssql":
            import pyodbc  # type: ignore
            from revoluzen_flow.connections.mssql_odbc import build_mssql_odbc_conn_str

            conn_str = build_mssql_odbc_conn_str({
                "host": host,
                "port": port or 1433,
                "database": database,
                "user": user,
                "password": password,
                "windows_auth": config.get("windows_auth"),
                "encrypt": config.get("encrypt"),
                "trust_server_certificate": config.get("trust_server_certificate"),
                "driver": config.get("driver"),
            }, pyodbc, timeout=10)
            return pyodbc.connect(conn_str)
        else:
            raise ValueError(f"Warehouse Sink: unsupported connection type '{conn_type}'")

    @staticmethod
    def _get_existing_columns(cur, table: str, schema_name: str,
                               conn_type: str) -> dict[str, str] | None:
        """The table's columns with their types, or None if it doesn't exist."""
        typed = "column_name, data_type, numeric_precision, numeric_scale"
        try:
            if conn_type == "postgresql":
                cur.execute(
                    f"SELECT {typed} FROM information_schema.columns "
                    "WHERE table_name = %s AND table_schema = %s",
                    (table, schema_name or "public"),
                )
            elif conn_type == "mysql":
                cur.execute(
                    f"SELECT {typed} FROM information_schema.columns "
                    "WHERE table_name = %s AND table_schema = COALESCE(%s, DATABASE())",
                    (table, schema_name or None),
                )
            elif conn_type == "mssql":
                cur.execute(
                    f"SELECT {typed} FROM information_schema.columns "
                    "WHERE table_name = ? AND table_schema = ?",
                    (table, schema_name or "dbo"),
                )
            elif conn_type == "sqlite":
                cur.execute(f'PRAGMA table_info("{table}")')
                rows = cur.fetchall()
                if not rows:
                    return None
                return {row[1]: str(row[2]) for row in rows}
            else:
                return None

            # NUMERIC is DECIMAL's other name. The policy ignores the width, so a
            # decimal column that is too narrow has to differ in its name.
            return {
                name: f"numeric({precision},{scale})"
                if str(kind).lower() in ("decimal", "numeric") and precision is not None else str(kind)
                for name, kind, precision, scale in cur.fetchall()
            } or None
        except Exception:
            return None

    @staticmethod
    def _insert_rows(cur, full_table: str, columns: list[str],
                      rows: list[tuple], conn_type: str,
                      batch_size: int = 1000):
        """Insert rows into the table in batches."""
        if not rows:
            return
        from revoluzen_flow.nodes._zoned_times import time_rows, utc_rows
        from revoluzen_flow.nodes.activities import _bindable_rows, _quote_ident
        rows = utc_rows(time_rows(cur, conn_type, full_table, list(columns), rows), conn_type)
        if conn_type != "postgresql":  # its driver writes a list into an array column
            rows = _bindable_rows(rows, conn_type)
        col_names = ", ".join(_quote_ident(c, conn_type) for c in columns)
        placeholder = "?" if conn_type in ("sqlite", "mssql") else "%s"
        placeholders = ", ".join([placeholder] * len(columns))
        sql = f"INSERT INTO {full_table} ({col_names}) VALUES ({placeholders})"

        # Batch insert for performance
        for i in range(0, len(rows), batch_size):
            batch = rows[i:i + batch_size]
            cur.executemany(sql, batch)

    # ── Type inference ──────────────────────────────────────────────
    _DUCKDB_TO_SQL = {
        "BIGINT": "BIGINT", "INTEGER": "INTEGER", "SMALLINT": "SMALLINT",
        "TINYINT": "SMALLINT", "HUGEINT": "BIGINT",
        "DOUBLE": "DOUBLE PRECISION", "FLOAT": "REAL",
        "DECIMAL": "DECIMAL", "BOOLEAN": "BOOLEAN",
        "DATE": "DATE", "TIME": "TIME", "TIMESTAMP": "TIMESTAMP",
        "TIMESTAMP WITH TIME ZONE": "TIMESTAMPTZ",
        "VARCHAR": "TEXT", "BLOB": "BYTEA",
    }

    @classmethod
    def _map_type(cls, duckdb_type: str, conn_type: str) -> str:
        """Map a DuckDB type string to the target database type."""
        dtype = str(duckdb_type).upper()
        # Strip DECIMAL precision for lookup
        base = dtype.split("(")[0].strip()
        mapped = cls._DUCKDB_TO_SQL.get(base, "TEXT")

        # A bare DECIMAL keeps no decimals in MySQL and SQL Server. The width of
        # one batch may be too narrow for the next, so only its scale is kept.
        if base == "DECIMAL" and "," in dtype and conn_type in ("mysql", "mssql"):
            return f"DECIMAL(38,{dtype.split(',')[1].strip(' )')})"

        # Database-specific overrides
        if conn_type == "mysql":
            if mapped == "BOOLEAN":
                return "TINYINT(1)"
            if mapped == "TEXT":
                return "TEXT"
            if mapped == "BYTEA":
                return "LONGBLOB"
            # Without (6) MySQL rounds to whole seconds, and its TIMESTAMP ends
            # in 2038 (2026-12-23).
            if mapped in ("TIMESTAMP", "TIMESTAMPTZ"):
                return "DATETIME(6)"
            if mapped == "TIME":
                return "TIME(6)"
        elif conn_type == "mssql":
            if mapped == "BOOLEAN":
                return "BIT"
            if mapped == "TEXT":
                return "NVARCHAR(MAX)"
            if mapped == "DOUBLE PRECISION":
                return "FLOAT"
            if mapped == "REAL":
                return "REAL"
            if mapped == "BYTEA":
                return "VARBINARY(MAX)"
            if mapped == "TIMESTAMPTZ":
                return "DATETIMEOFFSET"
            if mapped == "TIMESTAMP":
                return "DATETIME2"  # TIMESTAMP is a row version there, not a date
        elif conn_type == "sqlite":
            # SQLite has flexible typing
            if base in ("BIGINT", "INTEGER", "SMALLINT", "TINYINT", "HUGEINT"):
                return "INTEGER"
            if base in ("DOUBLE", "FLOAT", "DECIMAL"):
                return "REAL"
            return "TEXT"

        return mapped

    def _typed_col_defs(self, columns: list[str], types: list,
                        conn_type: str) -> str:
        """Build column definitions with proper types instead of all TEXT."""
        from revoluzen_flow.nodes.activities import _quote_ident
        parts = []
        for col, dtype in zip(columns, types):
            sql_type = self._map_type(str(dtype), conn_type)
            parts.append(f"{_quote_ident(col, conn_type)} {sql_type}")
        return ", ".join(parts)

    @staticmethod
    def default_params() -> dict[str, Any]:
        return {
            "connection_id": "", "table": "", "schema": "public",
            "mode": "create",
            # auto_evolve kept as a legacy alias for back-compat with
            # pipelines saved before 2026-05-27. _resolve_schema_policy()
            # maps it onto schema_policy when the latter is unset.
            "auto_evolve": True,
            "schema_policy": DEFAULT_POLICY.value,
            "batch_size": 1000,
            "pre_sql": "", "post_sql": "",
        }

    @staticmethod
    def param_schema() -> list[dict]:
        return [
            {"name": "connection_id", "type": "connection_picker", "label": "Connection",
             "tab": "Target",
             "description": "Select a saved database connection. Leave empty for DuckDB in-memory."},
            {"name": "table", "type": "text", "label": "Table Name", "required": True,
             "tab": "Target",
             "placeholder": "fact_sales"},
            {"name": "schema", "type": "text", "label": "Schema", "default": "public",
             "tab": "Target",
             "description": "Database schema (PostgreSQL/MSSQL) or leave as public."},
            {"name": "mode", "type": "select", "label": "Write Mode",
             "options": ["create", "append", "truncate", "merge"], "default": "create",
             "tab": "Target",
             "description": "create = drop & recreate, append = add rows, "
                            "truncate = clear & insert, merge = upsert on the "
                            "merge key (insert new rows, update matching rows)"},
            # B2 (2026-06-08, docs/design/backfill-ux-1.2.md) - merge key
            # for upsert mode. The per-dialect MERGE / ON CONFLICT SQL
            # already exists in engine/bulk_load/dialects (keyed on
            # BulkLoadRequest.primary_key); this field is the operator-
            # facing way to populate that key. Wiring merge_key ->
            # request.primary_key in the sink execute() path is the
            # deferred B2.1 integration.
            {"name": "merge_key", "type": "text", "label": "Merge Key Column(s)",
             "tab": "Target",
             "placeholder": "id   (or: customer_id, order_date)",
             "show_when": {"mode": ["merge"]},
             "description": "Comma-separated natural key column(s) used to match "
                            "rows for upsert. New rows are inserted; rows matching "
                            "the key are updated. Warn: the destination should have "
                            "a unique index on these columns, or an upsert may "
                            "overwrite multiple rows."},
            {"name": "tombstone_column", "type": "text",
             "label": "Tombstone Column",
             "tab": "Target",
             "placeholder": "is_deleted",
             "show_when": {"mode": ["merge"]},
             "description": "Optional. A column that marks deleted rows, such as is_deleted or "
                            "deleted_at. A row is deleted from the destination when it is true, "
                            "not 0, or filled in. Not available for BigQuery."},
            schema_policy_param(),
            {"name": "auto_evolve", "type": "boolean", "label": "Auto Schema Evolution (legacy)",
             "default": True, "tab": "Schema",
             "tier": "optional",
             "description": "Legacy flag; ignored when schema_policy is set. Kept for "
                            "pipelines saved before the policy lever shipped."},
            {"name": "batch_size", "type": "number", "label": "Batch Size",
             "default": 1000, "tab": "Performance",
             "description": "Number of rows per INSERT batch (higher = faster, more memory)."},
            {"name": "pre_sql", "type": "sql", "label": "Pre-Write SQL",
             "tab": "Advanced",
             "placeholder": "DELETE FROM staging.temp WHERE batch_date = CURRENT_DATE",
             "description": "SQL to run before writing data."},
            {"name": "post_sql", "type": "sql", "label": "Post-Write SQL",
             "tab": "Advanced",
             "placeholder": "CALL refresh_materialized_view('mv_sales')",
             "description": "SQL to run after writing data."},
        ]
