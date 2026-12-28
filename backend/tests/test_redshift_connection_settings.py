"""A Redshift connection saved in the app works with the S3 loader (2026-12-25).

Before, the loader wanted ``user`` where the form saves ``username``, and the
form had no field for the S3 bucket and the role that COPY needs.
"""

import re
import sys
from pathlib import Path

import duckdb
import psycopg2
import pytest

from revoluzen_flow.connections.inline_secrets import is_secret_field
from revoluzen_flow.engine.bulk_load.dialects.redshift import RedshiftBulkLoader
from revoluzen_flow.engine.bulk_load.types import BulkLoadRequest

FORM = Path(__file__).parents[2] / "frontend" / "src" / "components" / "pages" / "ConnectionsPage.tsx"
ROLE = "arn:aws:iam::123456789012:role/load"
SAVED = {"host": "cluster.example", "port": "", "database": "dev", "username": "loader", "password": "synthetic-pw",
         "ssl": "true", "staging_bucket": "my-bucket", "staging_prefix": "", "iam_role_arn": ROLE,
         "region": "", "aws_access_key_id": "", "aws_secret_access_key": ""}


class _Cursor:
    description = [("id",)]

    def __init__(self, said):
        self.said = said

    def execute(self, sql):
        self.said.append(sql)

    def fetchall(self):
        return [(1,)]  # the table is there

    def close(self):
        pass


class _Connection:
    def __init__(self):
        self.said = []

    def cursor(self):
        return _Cursor(self.said)

    def commit(self):
        pass

    def close(self):
        pass


class _S3:
    def __init__(self):
        self.uploads = []

    def upload_file(self, path, bucket, key):
        self.uploads.append((bucket, key))

    def delete_object(self, Bucket, Key):  # noqa: N803
        pass


@pytest.fixture
def aws(monkeypatch, tmp_path):
    """Stand-ins for Redshift and S3 that keep what they were given."""
    import boto3

    class Seen:
        sign_in, s3_settings, s3, conn = None, None, _S3(), _Connection()

        def load(self, **settings):
            own = duckdb.connect()
            relation = own.sql("SELECT 1 AS id")
            RedshiftBulkLoader().load(BulkLoadRequest(
                conn_type="redshift", config={**SAVED, **settings}, table="t", schema_name="public", mode="append",
                primary_key=[], relation=relation, duckdb_conn=own, columns=["id"], staging_dir=str(tmp_path)))
            return next(s for s in self.conn.said if s.startswith("COPY"))

    seen = Seen()

    def connect(**kwargs):
        seen.sign_in = kwargs
        return seen.conn

    def client(name, **kwargs):
        seen.s3_settings = kwargs
        return seen.s3

    monkeypatch.setitem(sys.modules, "redshift_connector", None)  # not installed
    monkeypatch.setattr(psycopg2, "connect", connect)
    monkeypatch.setattr(boto3, "client", client)
    monkeypatch.setattr("revoluzen_flow.engine.bulk_load.dialects.redshift._try_import_drivers", lambda: (psycopg2, boto3))
    return seen


def _form_fields():
    block = re.search(r"\n  redshift: \[\n(.*?)\n  \],", FORM.read_text(encoding="utf-8").replace("\r\n", "\n"), re.S)[1]
    return dict(re.findall(r"key: '(\w+)'.*?type: '(\w+)'", block))


def test_the_saved_user_name_signs_in(aws):
    aws.load()
    assert aws.sign_in["user"] == "loader"
    assert aws.sign_in["port"] == 5439  # the port was left empty
    assert aws.sign_in["sslmode"] == "require"
    assert aws.sign_in["connect_timeout"] is None  # a long COPY is not cut short


def test_empty_settings_get_their_defaults(aws):
    copy = aws.load()
    assert re.search(r"FROM 's3://my-bucket/revoluzen_flow_bulk/\w+\.parquet'", copy)
    assert f"IAM_ROLE '{ROLE}'" in copy
    assert aws.s3_settings == {}


def test_the_bucket_may_be_typed_as_an_address(aws):
    assert "'s3://my-bucket/in/flow/" in aws.load(staging_bucket=" s3://my-bucket/ ", staging_prefix="/in/flow")
    assert aws.s3.uploads[0][0] == "my-bucket"


def test_the_keys_are_for_the_upload_and_never_in_the_statement(aws):
    copy = aws.load(region="eu-west-1", aws_access_key_id="AKIAEXAMPLE", aws_secret_access_key="synthetic-secret")
    assert aws.s3_settings == {"region_name": "eu-west-1", "aws_access_key_id": "AKIAEXAMPLE",
                               "aws_secret_access_key": "synthetic-secret"}
    assert "synthetic-secret" not in copy and "AKIAEXAMPLE" not in copy


@pytest.mark.parametrize("settings, name", [
    ({"staging_bucket": ""}, "S3 Staging Bucket"),
    ({"iam_role_arn": ""}, "IAM Role ARN"),
    # COPY of Parquet takes a role only, so keys do not replace it.
    ({"iam_role_arn": "", "aws_access_key_id": "AKIAEXAMPLE", "aws_secret_access_key": "s"}, "IAM Role ARN"),
    ({"aws_access_key_id": "AKIAEXAMPLE"}, "AWS Secret Access Key"),
])
def test_a_missing_setting_is_named_before_anything_is_uploaded(aws, settings, name):
    with pytest.raises(ValueError, match=name):
        aws.load(**settings)
    assert aws.s3.uploads == [] and aws.sign_in is None


def test_a_quote_in_a_setting_stays_inside_its_text(aws):
    assert "IAM_ROLE 'a''b'" in aws.load(iam_role_arn="a'b")


def test_the_form_has_every_setting_the_loader_reads():
    fields = _form_fields()
    assert set(SAVED) <= set(fields)
    for name, kind in fields.items():
        assert is_secret_field(name, "redshift") == (kind == "password"), name
