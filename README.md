<div align="center">

<a href="https://revoluzen.io"><img src="https://raw.githubusercontent.com/revoluzen-io/revoluzen-flow/main/docs/assets/revoluzen-logo.png" alt="Revoluzen" width="88" height="88"></a>

# Revoluzen Flow

**Build data pipelines on a canvas. Run them on your own computer or server.**

[![CI](https://github.com/revoluzen-io/revoluzen-flow/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/revoluzen-io/revoluzen-flow/actions/workflows/ci.yml)
[![Security Scan](https://github.com/revoluzen-io/revoluzen-flow/actions/workflows/security-scan.yml/badge.svg?branch=main)](https://github.com/revoluzen-io/revoluzen-flow/actions/workflows/security-scan.yml)
[![PyPI](https://img.shields.io/pypi/v/revoluzen-flow?label=PyPI&color=0b3c47)](https://pypi.org/project/revoluzen-flow/)
[![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-0b3c47)](https://github.com/revoluzen-io/revoluzen-flow/blob/main/pyproject.toml)
[![License](https://img.shields.io/badge/license-Apache%202.0-0b3c47)](https://github.com/revoluzen-io/revoluzen-flow/blob/main/LICENSE)

[Quick start](#quick-start) · [Screens](#screens) · [Documentation](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/readme.md) · [Changelog](https://github.com/revoluzen-io/revoluzen-flow/blob/main/CHANGELOG.md) · [Discussions](https://github.com/revoluzen-io/revoluzen-flow/discussions)

<br>

<img src="https://raw.githubusercontent.com/revoluzen-io/revoluzen-flow/main/docs/assets/flow-pipeline-run.svg" alt="Animation of the Revenue by Region pipeline running in Revoluzen Flow: data moves from the Orders and Customers sources through a data-quality check, a filter and a dedupe, into a join, a revenue column, a by-region aggregation and a managed table, each step ticking green until the run succeeds" width="100%">

<br>

</div>

Revoluzen Flow is an open-source tool to move, clean and combine data. You connect
steps on a canvas, run the pipeline and see the rows at every step. Scheduling,
alerts, run history and versions are included. The work runs in DuckDB, inside
Flow, so you do not need a warehouse or a cloud account.

## Quick start

You need Python 3.11 or newer.

**Windows**

```powershell
py -m pip install --upgrade revoluzen-flow
py -m revoluzen_flow open
```

**macOS and Linux**

```bash
python3 -m pip install --upgrade revoluzen-flow
python3 -m revoluzen_flow open
```

**Docker**

```bash
git clone https://github.com/revoluzen-io/revoluzen-flow.git
cd revoluzen-flow
docker compose up -d
docker compose logs flow    # shows the setup token for your first account
```

With Docker, the first start takes a few minutes. Then open <http://localhost:8001>.

**Run your first pipeline**

1. Create your account.
2. Open **Templates** and choose **First pipeline — CSV in, CSV out**.
3. Click **Use Template**, then **Run**.

The sample data is included, so you see real output in about a minute.

Other ways to install, running in the background and uninstalling are in
[Install and run](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/install/readme.md). If something fails, see
[Install troubleshooting](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/install/troubleshooting.md).

## Screens

<table>
<tr>
<td width="50%" valign="top">
<a href="https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/screens.md"><img src="https://raw.githubusercontent.com/revoluzen-io/revoluzen-flow/main/docs/assets/screenshot-editor.png" alt="The Revoluzen Flow canvas: a nine-node pipeline, Revenue by Region, open as a draft of a published pipeline, taking orders through a data-quality check and a filter, and customers through a dedupe, into a join, then a derived revenue column and an aggregation by region into a managed table" width="100%"></a>
<br><b>Build on a canvas</b><br>Connect steps, run, and publish when it is ready.
</td>
<td width="50%" valign="top">
<a href="https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/screens.md"><img src="https://raw.githubusercontent.com/revoluzen-io/revoluzen-flow/main/docs/assets/screenshot-execution-detail.png" alt="An execution summary for Stock Value by Warehouse showing six passed steps — two sources joined, a derived stock value, an aggregate by warehouse and a managed-table sink — each with its row count and duration, with the aggregate node selected and its output rows of stock value and line count per warehouse open below the graph, exportable as CSV or JSON" width="100%"></a>
<br><b>See every run</b><br>Rows, time and memory for each step.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<a href="https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/screens.md"><img src="https://raw.githubusercontent.com/revoluzen-io/revoluzen-flow/main/docs/assets/screenshot-pipelines.png" alt="The Pipelines page with the projects panel on the left and the Supply Chain project selected and opened to its two folders, Partner feeds and Stock; on the right its owner and eight pipelines, published and draft, with schedules every ten minutes, hourly, daily and one that starts when a new file arrives, two with an alert, and the managed tables each one writes" width="100%"></a>
<br><b>Keep pipelines in order</b><br>Projects, schedules, alerts and last run in one list.
</td>
<td width="50%" valign="top">
<a href="https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/screens.md"><img src="https://raw.githubusercontent.com/revoluzen-io/revoluzen-flow/main/docs/assets/screenshot-step-output.png" alt="An expanded aggregate step showing three panels: its group-by and sum and count configuration, a sample of the 1,300 rows received from the upstream derived column, and the five rows it produced — stock value and line count per warehouse, with column types" width="100%"></a>
<br><b>Check the data in a step</b><br>The rows that came in and the rows that went out.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<a href="https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/screens.md"><img src="https://raw.githubusercontent.com/revoluzen-io/revoluzen-flow/main/docs/assets/screenshot-connections.png" alt="The Connections page listing seven connections — three REST APIs, a partner FTP server, a Windows file share, a Kafka stream and a SQLite database — with scope, the pipelines using each, a description and the last test: four passing, one failing and two untested" width="100%"></a>
<br><b>Connect your systems</b><br>Databases, files, streams and web APIs.
</td>
<td width="50%" valign="top">
<a href="https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/screens.md"><img src="https://raw.githubusercontent.com/revoluzen-io/revoluzen-flow/main/docs/assets/screenshot-dataset.png" alt="The sales.orders_clean managed table opened in the dataset viewer: 34,285 rows across ten typed columns, produced by Orders Daily Load with its last successful run, consumed by two pipelines, and Preview, Schema, Profile, Tests and History tabs" width="100%"></a>
<br><b>Look inside your tables</b><br>Rows, types, and which pipelines use them.
</td>
</tr>
</table>

[See all screens](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/screens.md)

## What you get

| Part | What it does |
|---|---|
| **47 steps** | Join, filter, group, pivot, remove duplicates, check quality, branch and loop. Write SQL when you prefer it. |
| **76 connectors** | Databases, warehouses, file stores, streams and web APIs. Each one shows how ready it is. |
| **Daily operation** | Schedules, triggers, alerts, retries, run history, versions and rollback. |
| **Private by default** | Flow listens on your own computer only. Usage reporting is off unless you turn it on. |
| **AI if you want it** | Use a cloud model, a local model with Ollama, or no AI. Every feature works without it. |

## How it works

```mermaid
flowchart LR
  subgraph Ingest
    A[("CSV / Parquet<br/>Excel / JSON")]
    B[("Postgres · MySQL<br/>Snowflake · BigQuery")]
    C[("REST · Kafka<br/>S3 · SFTP")]
  end
  A --> T
  B --> T
  C --> T
  subgraph Transform["Transform — vectorised DuckDB"]
    T["join · aggregate · filter<br/>pivot · window · SCD2<br/>data quality · dedupe"]
  end
  T --> L{"Branch<br/>on a condition"}
  L -->|pass| S[("Managed table<br/>warehouse · S3 · CSV")]
  L -->|fail| N["Alert<br/>Slack · email"]
  S --> O["Schedule · retry · lineage<br/>run history · rollback"]
```

## Reliability

Pipelines fail halfway and get started twice. [Reliability](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/RELIABILITY.md)
says what Flow does then, and what it does not do yet. Three scripts let you check
it on your own computer:

| Script | What it checks |
|---|---|
| [`01_rerun_no_duplicates.py`](https://github.com/revoluzen-io/revoluzen-flow/blob/main/examples/reliability/01_rerun_no_duplicates.py) | Running again adds no duplicate rows in merge and replace mode |
| [`02_crash_and_resume.py`](https://github.com/revoluzen-io/revoluzen-flow/blob/main/examples/reliability/02_crash_and_resume.py) | A killed run never leaves a half-written table |
| [`03_backfill_same_result.py`](https://github.com/revoluzen-io/revoluzen-flow/blob/main/examples/reliability/03_backfill_same_result.py) | A repeated backfill gives the same table as one full run |

## Connectors

See the [connector list](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/connectors.md). If your system is not there, open
**Insights → API Explorer** in Flow and paste an OpenAPI address or a sample
answer. Flow makes a connector from it, without a restart. You can also
[write one yourself](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/extend/build-a-connector.md).

## Documentation

| I want to | Read |
|---|---|
| Install Flow and keep it running | [Install and run](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/install/readme.md) |
| Learn Flow step by step | [User guide](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/user-guide.md) |
| Look up a step | [Steps](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/nodes.md) and [their settings](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/NODE_REFERENCE.md) |
| Back up, upgrade or restore | [Deployment](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/deployment.md) |
| Decide who can reach my server | [Security hardening](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/install/security-hardening.md) |
| Use Flow with Claude Code, Cursor or VS Code | [Connect an AI assistant (MCP)](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/mcp.md) |
| Control Flow from my own code | [API](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/api.md) |
| Compare Flow with other tools | [Talend](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/vs-talend.md) and [Airbyte](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/vs-airbyte.md) |

[All documentation](https://github.com/revoluzen-io/revoluzen-flow/blob/main/docs/readme.md)

## Editions

This repository is the free edition, for one person on one install. Revoluzen
Flow Enterprise adds team workspaces, roles, approvals, audit logs and support.
See [what is in each edition](https://github.com/revoluzen-io/revoluzen-flow/blob/main/edition-matrix.md), or write to
[hello@revoluzen.io](mailto:hello@revoluzen.io).

## Contributing

Bug reports, connector requests, questions and ideas are welcome in
[Issues](https://github.com/revoluzen-io/revoluzen-flow/issues) and
[Discussions](https://github.com/revoluzen-io/revoluzen-flow/discussions). We
cannot accept pull requests from outside yet, because our contributor agreement
is still in legal review. [CONTRIBUTING.md](https://github.com/revoluzen-io/revoluzen-flow/blob/main/CONTRIBUTING.md) explains what you can
do until then.

Found a security problem? Please do not open a public issue. Follow
[SECURITY.md](https://github.com/revoluzen-io/revoluzen-flow/blob/main/SECURITY.md).

## License

[Apache 2.0](https://github.com/revoluzen-io/revoluzen-flow/blob/main/LICENSE). "Revoluzen" and "Revoluzen Flow" are trademarks of
Revoluzen. See [TRADEMARK.md](https://github.com/revoluzen-io/revoluzen-flow/blob/main/TRADEMARK.md) and [NOTICE](https://github.com/revoluzen-io/revoluzen-flow/blob/main/NOTICE).
