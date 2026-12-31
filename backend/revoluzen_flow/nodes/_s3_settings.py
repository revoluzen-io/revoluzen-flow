"""What the S3 Source and Destination share: their sign-in and folder reading.

A step without a saved connection holds its own keys. The step's form saves
``access_key_id``, ``secret_access_key`` and ``endpoint_url``; pipelines written
by hand, and older ones, use ``access_key``, ``secret_key`` and ``endpoint``.
Both are read. ``ir/step_secrets.py`` keeps the secret encrypted under both names.
"""

from __future__ import annotations

import fnmatch
import os
import tempfile
import uuid
from typing import Any, Callable


def own_sign_in(params: dict[str, Any]) -> tuple[str, str, str]:
    """``(endpoint, access key, secret key)`` typed into the step itself.

    With a saved connection the form hides its three fields, so what they
    still hold is left over from before the connection was chosen: ignored.
    """
    linked = bool(params.get("connection_id"))

    def setting(form_name: str, older_name: str) -> str:
        return str((not linked and params.get(form_name)) or params.get(older_name) or "").strip()

    return (setting("endpoint_url", "endpoint"), setting("access_key_id", "access_key"),
            setting("secret_access_key", "secret_key"))


def client(endpoint: str, access_key: str, secret_key: str, region: str) -> Any:
    import boto3

    kwargs: dict[str, Any] = {"region_name": region}
    if endpoint:
        kwargs["endpoint_url"] = endpoint
    if access_key and secret_key:
        kwargs["aws_access_key_id"] = access_key
        kwargs["aws_secret_access_key"] = secret_key
    return boto3.client("s3", **kwargs)


def download(s3: Any, bucket: str, key: str) -> str:
    """Copy one object to a temporary file. The caller deletes it."""
    suffix = os.path.splitext(key)[-1] or ".tmp"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        try:
            s3.download_fileobj(bucket, key, tmp)
        except BaseException:
            tmp.close()
            remove(tmp.name)
            raise
        return tmp.name


def remove(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def keep_table(relation: Any) -> str:
    """The name of a table with ``relation``'s rows.

    A DuckDB relation over a file reads it when its rows are asked for, not
    when it is made. A step that downloads a file and deletes it must take the
    rows first. The run's connection owns the table and its spill to disk.
    """
    table = f"__s3_download_{uuid.uuid4().hex}"
    relation.create(table)
    return table


def join_tables(conn: Any, tables: list[str], at_once: int = 100) -> str:
    """Put the rows of several kept tables in one, columns matched by name,
    and drop the others. Returns the one that is left."""
    while len(tables) > 1:
        group, tables = tables[:at_once], tables[at_once:]
        rows = " UNION ALL BY NAME ".join(f'SELECT * FROM "{t}"' for t in group)
        joined = keep_table(conn.sql(rows))
        for t in group:
            conn.execute(f'DROP TABLE "{t}"')
        tables.insert(0, joined)
    return tables[0]


def matching_files(s3: Any, bucket: str, folder: str, pattern: str) -> list[str]:
    """The keys of the files directly in ``folder`` whose name fits ``pattern``.

    Empty files, such as Spark's ``_SUCCESS``, hold no rows and are left out.
    """
    from revoluzen_flow.triggers.file_listing import MAX_FILES, ListingError, list_s3

    try:
        found = list_s3(folder, {"bucket": bucket}, client=s3)
    except ListingError as exc:
        raise ValueError(f"S3 Source: {exc}") from exc
    if len(found) >= MAX_FILES:
        # The listing stops there, so files would be left out without a word.
        raise ValueError(f"S3 Source: the folder '{folder}' has {MAX_FILES:,} files or more. "
                         "Read a folder with fewer files.")
    keys = sorted(f.path for f in found if f.size and fnmatch.fnmatchcase(f.name, pattern))
    if not keys:
        raise ValueError(f"S3 Source: no file with rows in s3://{bucket}/{folder.strip('/')} matches '{pattern}'. "
                         "Files in folders inside it are not read.")
    return keys


def read_folder(ctx: Any, s3: Any, bucket: str, keys: list[str], open_file: Callable[[str, str], Any]) -> Any:
    """The rows of all these files as one table, columns matched by name.

    ``open_file(path, key)`` reads one downloaded file. Files are copied here
    one at a time, and a sample run stops opening them after enough rows.
    """
    from revoluzen_flow.nodes.db_source import DEV_SAMPLE_ROWS

    limit = None if ctx.full_run else (getattr(ctx, "sample_row_limit", None) or DEV_SAMPLE_ROWS)
    tables: list[str] = []
    rows = 0
    for key in keys:
        path = download(s3, bucket, key)
        try:
            table = keep_table(open_file(path, key))
        except Exception as exc:
            raise ValueError(f"S3 Source: could not read s3://{bucket}/{key}: {exc}") from exc
        finally:
            remove(path)
        tables.append(table)
        rows += ctx.conn.execute(f'SELECT count(*) FROM "{table}"').fetchall()[0][0]
        if limit is not None and rows >= limit:
            break
    return ctx.conn.table(join_tables(ctx.conn, tables))
