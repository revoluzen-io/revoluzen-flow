"""Every setting the S3 and FTP / SFTP forms show has an effect.

The S3 form saved its keys and endpoint under names the steps did not read,
offered to read a folder while the step read one file, and offered to append.
It also offered file formats that were read as CSV and written as Parquet.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import duckdb
import pytest

from revoluzen_flow.backfills.idempotency import classify
from revoluzen_flow.connections.inline_secrets import SECRET_PLACEHOLDER
from revoluzen_flow.ir.step_secrets import mask_step_params, seal_step_params
from revoluzen_flow.nodes import _s3_settings
from revoluzen_flow.nodes.base import ExecutionContext
from revoluzen_flow.nodes.generic import GenericDestinationNode, GenericSourceNode
from revoluzen_flow.nodes.sinks import FtpSinkNode, S3SinkNode
from revoluzen_flow.nodes.sources import FtpSourceNode, S3SourceNode

_LOOKUP = "revoluzen_flow.nodes.db_source._get_connection_config"
FORM = {"access_key_id": "synthetic-id", "secret_access_key": "synthetic-secret", "endpoint_url": "http://minio.test:9000"}
OLDER = {"access_key": "synthetic-id", "secret_key": "synthetic-secret", "endpoint": "http://minio.test:9000"}
SIGNED_IN = {"region_name": "us-east-1", "endpoint_url": "http://minio.test:9000",
             "aws_access_key_id": "synthetic-id", "aws_secret_access_key": "synthetic-secret"}


@pytest.fixture
def ctx():
    context = ExecutionContext(conn=duckdb.connect(":memory:"), full_run=True)
    context.set_result("in", context.conn.sql("SELECT 1 AS id, 'a' AS name"))
    return context


@pytest.fixture
def store(monkeypatch):
    state = SimpleNamespace(files={}, client=None, downloads=[])

    class _Client:
        def upload_file(self, path, bucket, key):
            with open(path, "rb") as fh:
                state.files[key] = fh.read()

        def download_fileobj(self, bucket, key, fh):
            state.downloads.append(key)
            fh.write(state.files[key])

        def get_paginator(self, name):
            assert name == "list_objects_v2"

            def paginate(Bucket, Prefix, Delimiter):
                assert Delimiter == "/"
                for key, data in sorted(state.files.items()):   # one page each
                    if key.startswith(Prefix) and "/" not in key[len(Prefix):]:
                        yield {"Contents": [{"Key": key, "Size": len(data)}]}

            return SimpleNamespace(paginate=paginate)

    def client(service, **kwargs):
        state.client = kwargs
        return _Client()

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(client=client))
    return state


# ── keys typed into the step ────────────────────────────────────────────────

@pytest.mark.parametrize("names", [FORM, OLDER, {**dict.fromkeys(OLDER, ""), **FORM}])
def test_the_steps_own_keys_are_used_under_both_names(ctx, store, names):
    S3SinkNode({"_input_step_ids": ["in"], "bucket": "b", "key": "out.csv", "file_format": "csv", **names}).execute(ctx)
    assert store.client == SIGNED_IN
    store.client = None
    rel = S3SourceNode({"bucket": "b", "key": "out.csv", **names}).execute(ctx)
    assert store.client == SIGNED_IN
    assert rel.fetchall() == [(1, "a")]


def test_keys_left_from_before_a_connection_was_chosen_are_ignored(ctx, store, monkeypatch):
    # This connection signs in with the server's own role and names no endpoint.
    monkeypatch.setattr(_LOOKUP, lambda *a, **k: ({"bucket": "", "region": "eu-west-1"}, "s3"))
    S3SinkNode({"_input_step_ids": ["in"], "connection_id": "c1", "bucket": "b", "key": "out.csv", **FORM}).execute(ctx)
    assert store.client == {"region_name": "eu-west-1"}


@pytest.mark.parametrize("name", ["secret_access_key", "secret_key"])
def test_the_secret_is_encrypted_and_hidden_under_both_names(name):
    params = {"bucket": "b", name: "synthetic-secret"}
    assert seal_step_params(params, lambda value: f"ENC:v1:{value[::-1]}") == 1
    assert params[name].startswith("ENC:v1:")
    assert mask_step_params(params) == {"bucket": "b", name: SECRET_PLACEHOLDER}


# ── Read folder ─────────────────────────────────────────────────────────────

def _folder(**params):
    return {"connector_type": "s3", "bucket": "b", "key": "in", "operation": "read_folder", **params}


def test_a_folder_is_read_as_one_table(ctx, store):
    store.files = {"in/1.csv": b"id,name\n1,a\n", "in/2.csv": b"name,id,late\nb,x2,true\n", "in/_SUCCESS": b"",
                   "in/notes.txt": b"no", "in/old/3.csv": b"id,name\n3,c\n", "inside.csv": b"id\n4\n"}
    rel = GenericSourceNode(_folder(file_pattern="*.csv")).execute(ctx)
    assert rel.columns == ["id", "name", "late"]
    assert rel.fetchall() == [("1", "a", None), ("x2", "b", True)]
    assert store.downloads == ["in/1.csv", "in/2.csv"]


def test_an_empty_pattern_reads_every_file_and_each_by_its_own_name(ctx, store):
    store.files = {"in/1.csv": b"id\n1\n", "in/2.json": b'[{"id": 2}]', "in/_SUCCESS": b""}
    assert S3SourceNode(_folder(file_pattern="")).execute(ctx).fetchall() == [(1,), (2,)]


def test_the_top_of_the_bucket(ctx, store):
    store.files = {"1.csv": b"id\n1\n", "in/2.csv": b"id\n2\n"}
    assert S3SourceNode(_folder(key="/")).execute(ctx).fetchall() == [(1,)]


def test_a_sample_run_stops_after_enough_rows(ctx, store):
    store.files = {f"in/{n}.csv": b"id\n1\n2\n" for n in range(5)}
    ctx.full_run = False
    ctx.sample_row_limit = 3
    assert len(S3SourceNode(_folder()).execute(ctx).fetchall()) == 4
    assert len(store.downloads) == 2


def test_no_matching_file_stops_the_run(ctx, store):
    store.files = {"in/1.csv": b"id\n1\n"}
    with pytest.raises(ValueError, match=r"no file with rows in s3://b/in matches '\*\.parquet'"):
        S3SourceNode(_folder(file_pattern="*.parquet")).execute(ctx)


def test_a_folder_too_large_to_list_is_refused(ctx, store, monkeypatch):
    monkeypatch.setattr("revoluzen_flow.triggers.file_listing.MAX_FILES", 2)
    store.files = {f"in/{n}.csv": b"id\n1\n" for n in range(3)}
    with pytest.raises(ValueError, match="2 files or more"):
        S3SourceNode(_folder()).execute(ctx)


def test_an_unreadable_file_is_named(ctx, store):
    store.files = {"in/1.parquet": b"not parquet"}
    with pytest.raises(ValueError, match="could not read s3://b/in/1.parquet"):
        S3SourceNode(_folder()).execute(ctx)


def test_a_saved_list_objects_step_says_what_to_use(ctx, store):
    with pytest.raises(ValueError, match="Read all files in a folder"):
        S3SourceNode(_folder(operation="list_objects")).execute(ctx)


def test_many_tables_are_joined_in_order(ctx):
    tables = [_s3_settings.keep_table(ctx.conn.sql(f"SELECT {n} AS id")) for n in range(7)]
    left = _s3_settings.join_tables(ctx.conn, tables, at_once=3)
    assert [r[0] for r in ctx.conn.sql(f'SELECT id FROM "{left}"').fetchall()] == list(range(7))
    assert ctx.conn.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name LIKE '__s3_download_%'").fetchone() == (1,)


# ── file formats ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("fmt,name", [("excel", "o.xlsx"), ("xml", "o.xml"), ("jsonl", "o.jsonl"), ("jsonl", "o.txt"),
                                      ("parquet", "o.dat"), ("json", "o.json")])
def test_what_the_destination_writes_the_source_reads(ctx, store, fmt, name):
    S3SinkNode({"_input_step_ids": ["in"], "bucket": "b", "key": name, "file_format": fmt}).execute(ctx)
    chosen = "auto" if name.endswith(fmt) or fmt == "excel" else fmt
    rel = S3SourceNode({"bucket": "b", "key": name, "file_format": chosen}).execute(ctx)
    assert [tuple(str(v) for v in row) for row in rel.select("id", "name").fetchall()] == [("1", "a")]


def test_tab_separated_text_under_any_name(ctx, store):
    store.files = {"o.txt": b"id\tname\n1\ta\n"}
    assert S3SourceNode({"bucket": "b", "key": "o.txt", "file_format": "tsv"}).execute(ctx).fetchall() == [(1, "a")]


@pytest.mark.parametrize("fmt", ["avro", "orc", "delta"])
def test_a_format_the_destination_cannot_write_stops_the_run(ctx, store, fmt):
    with pytest.raises(ValueError, match=f"'{fmt}' is not one this step writes"):
        S3SinkNode({"_input_step_ids": ["in"], "bucket": "b", "key": "o", "file_format": fmt}).execute(ctx)
    assert store.files == {}


def test_a_format_the_source_cannot_read_stops_the_run(ctx, store):
    store.files = {"o": b"id\n1\n"}
    with pytest.raises(ValueError, match="'delta' is not one this step reads"):
        S3SourceNode({"bucket": "b", "key": "o", "file_format": "delta"}).execute(ctx)


def test_an_orc_file_is_read(ctx, store, tmp_path):
    pa = pytest.importorskip("pyarrow")
    orc = pytest.importorskip("pyarrow.orc")
    orc.write_table(pa.table({"id": [1], "name": ["a"]}), str(tmp_path / "o.orc"))
    store.files = {"o.orc": (tmp_path / "o.orc").read_bytes()}
    assert S3SourceNode({"bucket": "b", "key": "o.orc"}).execute(ctx).fetchall() == [(1, "a")]


def test_the_connections_empty_bucket_does_not_hide_the_steps(ctx, store, monkeypatch):
    monkeypatch.setattr(_LOOKUP, lambda *a, **k: ({"bucket": ""}, "s3"))
    S3SinkNode({"_input_step_ids": ["in"], "connection_id": "c1", "bucket": "b", "key": "o.csv", "file_format": "csv"}).execute(ctx)
    assert "o.csv" in store.files


# ── destinations ────────────────────────────────────────────────────────────

def test_a_saved_append_replaces_the_file_and_says_so(ctx, store, caplog):
    params = {"_input_step_ids": ["in"], "bucket": "b", "key": "out.csv", "file_format": "csv", "write_mode": "append"}
    for _ in range(2):
        S3SinkNode(params).execute(ctx)
    assert store.files["out.csv"].splitlines() == [b"id,name", b"1,a"]
    assert "s3://b/out.csv is replaced" in caplog.text


@pytest.fixture
def ftp(monkeypatch):
    import ftplib
    state = SimpleNamespace(login=None, sent={})

    class _Ftp:
        def connect(self, host, port, timeout): state.host = (host, port)
        def login(self, *who): state.login = who
        def quit(self): pass
        def storbinary(self, command, fh): state.sent[command] = fh.read()

    monkeypatch.setattr(ftplib, "FTP", _Ftp)
    return state


def test_the_ftp_destination_writes_what_the_form_saves(ctx, ftp, monkeypatch):
    connection = {"host": "files.test", "username": "u", "password": "synthetic", "protocol": "ftp"}
    monkeypatch.setattr(_LOOKUP, lambda *a, **k: (connection, "ftp"))
    GenericDestinationNode({"_input_step_ids": ["in"], "connector_type": "ftp", "connection_id": "c1",
                            "remote_path": "/up/out.parquet", "format": "parquet"}).execute(ctx)
    assert (ftp.host, ftp.login) == (("files.test", 21), ("u", "synthetic"))
    data = ftp.sent["STOR /up/out.parquet"]
    assert data.startswith(b"PAR1")


@pytest.fixture
def sftp(monkeypatch):
    used = {}

    class _Sftp:
        def put(self, local, remote): used.update(put=remote)

        def get(self, remote, local):
            used.update(get=remote)
            with open(local, "wb") as fh:
                fh.write(b"id\n1\n")

    class _Ssh:
        def connect(self, **kwargs): used.update(kwargs)
        def open_sftp(self): return _Sftp()
        def close(self): pass

    monkeypatch.setitem(sys.modules, "paramiko", SimpleNamespace())
    monkeypatch.setattr("revoluzen_flow.nodes._sftp.build_ssh_client", lambda config: _Ssh())
    monkeypatch.setattr(_LOOKUP, lambda *a, **k: ({"host": "h", "username": "u", "password": "synthetic"}, "sftp"))
    return used


STEP = {"_input_step_ids": ["in"], "connector_type": "ftp", "connection_id": "c1", "remote_path": "/o.csv"}


def test_an_sftp_connection_is_written_over_sftp_without_a_protocol_setting(ctx, sftp):
    FtpSinkNode(STEP).execute(ctx)
    assert (sftp["port"], sftp["put"]) == (22, "/o.csv")


def test_an_sftp_connection_is_read_over_sftp_without_a_protocol_setting(ctx, sftp):
    assert FtpSourceNode({**STEP, "protocol": "ftp", "port": 21}).execute(ctx).fetchall() == [(1,)]
    assert (sftp["port"], sftp["get"]) == (22, "/o.csv")


@pytest.mark.parametrize("saved,used", [({}, "sftp"), ({"protocol": ""}, "sftp"), ({"protocol": "ftps"}, "ftps")])
def test_the_connection_test_uses_the_same_protocol(monkeypatch, saved, used):
    from revoluzen_flow.connections.tester import ConnectionTester
    seen = {}
    monkeypatch.setattr(ConnectionTester, "_test_ftp", lambda self, config: seen.update(config) or {"success": True})
    ConnectionTester()._test_sftp_connection({"host": "h", **saved})
    assert seen["protocol"] == used


@pytest.mark.parametrize("step,params", [
    ("s3_sink", {"write_mode": "append"}), ("ftp_sink", {}),
    ("destination", {"connector_type": "s3"}), ("destination", {"connector_type": "ftp"}),
])
def test_a_rerun_replaces_the_uploaded_file(step, params):
    assert classify(step, params) == "replace"
    assert classify("destination", {"connector_type": "database"}) == "append_risky"
