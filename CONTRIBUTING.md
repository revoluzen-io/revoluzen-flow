# Contributing to Revoluzen Flow

Thank you for your interest. Bug reports, ideas and questions are the best way to help
at the moment.

## We cannot merge code from outside yet

To accept your code, we need a contributor agreement with you. Ours is
[still a draft](CLA.md) and a lawyer has to review it first. We do not want to ask you to
sign something that is not finished.

This is not about the quality of your code. When it changes, we will say so in the
[changelog](CHANGELOG.md). To hear about it, choose **Watch → Custom → Releases** on
GitHub.

If you already have a fix, open an issue, describe it and link to your branch.

You can always fork Flow, change it and use it. The license is Apache 2.0.

## Report a bug

[Open an issue](https://github.com/revoluzen-io/revoluzen-flow/issues/new/choose) with:

- the version (`revoluzen version`)
- your operating system and Python version
- the steps to see the problem
- what you expected, and what happened

Please remove passwords and private data from logs and screenshots.

For a security problem, do not open an issue. Follow the
[security policy](SECURITY.md).

## Suggest a feature or a connector

[Open an issue](https://github.com/revoluzen-io/revoluzen-flow/issues/new/choose) and
choose the matching form. Tell us what you want to do and what stops you now. For a
question or a bigger idea, start a
[discussion](https://github.com/revoluzen-io/revoluzen-flow/discussions).

You can also [build a connector yourself](docs/extend/build-a-connector.md) and use it in
your own copy without waiting for us.

## Work on the code

The [developer guide](docs/dev-guide.md) shows how to set up the project, and
[Tests](docs/testing.md) shows how to run the tests.

Our rules for a change:

- Python 3.11 or newer, with type hints on public functions
- `ruff` finds no problems
- a test for every change in behavior
- one topic in each pull request
- no new dependency without talking about it first

Features for teams, such as roles, approvals and single sign-on, are part of Enterprise
and are not in this repository. See [the comparison](edition-matrix.md).

## Test with real databases

Most tests use SQLite and DuckDB. PostgreSQL, MySQL and SQL Server behave differently, so
changes to the database destination need a test with the real ones:

```bash
docker run -d --name flow-pg-test -e POSTGRES_PASSWORD=flowtest \
    -e POSTGRES_DB=flowtest -p 127.0.0.1:55432:5432 postgres:16-alpine
docker run -d --name flow-mysql-test -e MYSQL_ROOT_PASSWORD=flowtest \
    -e MYSQL_DATABASE=flowtest -p 127.0.0.1:53306:3306 mysql:8
docker run -d --name flow-mssql-test -e 'ACCEPT_EULA=1' \
    -e 'MSSQL_SA_PASSWORD=FlowTest!2026x' -p 127.0.0.1:51433:1433 \
    mcr.microsoft.com/azure-sql-edge:latest

export REVOLUZEN_FLOW_TEST_PG='postgresql://postgres:flowtest@127.0.0.1:55432/flowtest'
export REVOLUZEN_FLOW_TEST_MYSQL='mysql://root:flowtest@127.0.0.1:53306/flowtest'
export REVOLUZEN_FLOW_TEST_MSSQL='mssql://sa:FlowTest!2026x@127.0.0.1:51433/master'

cd backend
python -m pytest tests/test_db_sink_merge_dialects.py -m external
```

Without `-m external`, these tests do not run. SQL Server also needs
[Microsoft's ODBC driver](docs/connectors/sqlserver.md#install-the-microsoft-driver).

## Be kind

Everyone who takes part follows the [code of conduct](CODE_OF_CONDUCT.md).
