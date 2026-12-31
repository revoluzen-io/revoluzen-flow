# Privacy

**Last updated:** 30 December 2026

This page is about **Revoluzen Flow**, the free and open source edition. For Revoluzen
Flow Enterprise, see [revoluzen.io/legal/privacy](https://revoluzen.io/legal/privacy).

## In short

- Flow runs on your computer. We do not host it and we cannot see your data.
- Flow does not send us your pipelines, data, passwords or how you use it.
- Error reports exist, but they are off until you turn them on.
- While the app is open, it checks for a new version at most once a day. You can turn
  that off.

## What Flow keeps on your computer

Everything is in Flow's data folder, `REVOLUZEN_FLOW_DATA_DIR`.

| What | Details |
|---|---|
| Your account | Email address, name, a bcrypt hash of your password, and sign-in sessions |
| Pipelines | Every saved version, with settings and schedules |
| Connections | Their settings, and passwords and keys in encrypted form |
| Connection history | One version for each change. Passwords are kept only as a one-way fingerprint that shows if they changed. |
| Runs | Status, times, row counts, errors and some sample rows of each step |
| AI requests | Which model and tools were used, the number of tokens and the result |
| Files | Uploads, managed tables, pipeline results and backups |
| Server log | Messages from Flow, including who deleted or published something |

Flow encrypts saved passwords and keys. It does not encrypt the rest. Use disk encryption
if you need that.

## When Flow connects to the internet

| Where | When | What is sent |
|---|---|---|
| Your databases, APIs and storage | When a pipeline runs, or you test or browse a connection | What the pipeline needs |
| Your mail server, Slack, Teams or other alert address | When an alert is sent | The alert |
| Your backup storage | When a backup runs, if you set up cloud backups | The backup |
| Your AI provider | When you use an AI feature with a cloud model | Your request and the details needed to answer it |
| GitHub and PyPI | At most once a day for each browser while the app is open, and when you click to check for updates | A request for the newest version number |
| OpenRouter | When you open its model list or the price comparison | A request for the public list |
| Package, model and extension servers | When you install an add-on or a model, or a pipeline needs a DuckDB extension that is missing | A download request |
| `telemetry.revoluzen.io` | Only if you turn on error reports | See below |

As with every website, the other side can see your internet address.

To stop every connection that Flow makes by itself, set `REVOLUZEN_FLOW_AIR_GAPPED=1`.
[Working without internet](docs/install/security-hardening.md#air-gapped-mode-revoluzen_flow_air_gapped1)
lists what changes.

## Error reports are off by default

You can turn them on in **Settings → Privacy → Send anonymous error reports**, and turn
them off again at any time.

A report has:

- what happened: a start, a stop or a crash
- the type of error and where in Flow's code it happened, after cleaning
- the versions of Flow and Python, and the kind of operating system
- which optional features are on
- a random number for your install

It never has your data, SQL, settings, passwords, names or AI messages, and no file names from outside Flow's
own code.

## AI

AI is optional. With a model on your own computer, nothing is sent out.

With a cloud provider, Flow removes fields that look like passwords or keys and hides
common kinds of personal data before it sends a request. No filter finds everything. What
the provider does with a request is in your contract with that provider.

See [Trust and your data](docs/trust.md) and the
[AI data rules](docs/ai-boundary-contract.md).

## How long Flow keeps things

Flow keeps your data until you delete it, with these exceptions:

| What | How long | Change it with |
|---|---|---|
| Sample rows of each step | 30 days. Row counts stay. | `REVOLUZEN_FLOW_DISABLE_STEP_OUTPUT_PRUNE=1` keeps them |
| Deleted pipelines in the Bin | 30 days | `REVOLUZEN_FLOW_BIN_RETENTION_DAYS` |
| Pipeline versions | The newest 50 saves and 10 auto-saves. Named and published versions stay. | `REVOLUZEN_FLOW_VERSION_RETENTION`, `REVOLUZEN_FLOW_AUTOSAVE_RETENTION` |
| Connection versions | The first and the newest 50 | `REVOLUZEN_FLOW_CONNECTION_VERSION_RETENTION` |
| Automatic backups | The newest 5 | `REVOLUZEN_FLOW_BACKUP_RETENTION` |
| AI requests | No limit | `REVOLUZEN_FLOW_TRACE_RETENTION_DAYS` |
| Sign-in sessions | Until they expire | `REVOLUZEN_FLOW_SESSION_TTL_DAYS` |

The list of runs has no limit. If your data has personal information in it, include
Flow's data folder in your own rules for deleting data.

## Export and delete

- **Export:** `revoluzen backup` puts everything in one file.
- **Delete one pipeline for good:** delete it, then choose **Delete forever** in the
  **Bin** on the Pipelines page.
- **Delete everything:** stop Flow, then delete the data folder and the key file. Check
  for backups in other places too.

You decide what personal data goes through Flow. You are responsible for following the
privacy laws that apply to you.

## Changes and questions

We note important changes to this page in the [changelog](CHANGELOG.md).

- Questions: [start a discussion](https://github.com/revoluzen-io/revoluzen-flow/discussions)
  or write to info@revoluzen.io
- Security problems: follow the [security policy](SECURITY.md), not a public issue
