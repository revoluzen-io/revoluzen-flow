# Free and Enterprise compared

**Revoluzen Flow** is free and open source under Apache 2.0. **Revoluzen Flow
Enterprise** is the paid edition for teams. This page lists what is in each.

For a short version, read [Free and Enterprise](docs/editions.md).

|  | Revoluzen Flow | Revoluzen Flow Enterprise |
|---|---|---|
| **Made for** | One person | A team |
| **Runs on** | Your computer or one server | Your servers or your cloud |
| **License** | Apache 2.0 | Commercial subscription |
| **Support** | Community, on GitHub | From Revoluzen |

## Building pipelines

| Feature | Free | Enterprise |
|---|:-:|:-:|
| Visual editor with 47 steps | Yes | Yes |
| 76 connectors | Yes | Yes |
| Tools to build your own connector | Yes | Yes |
| 27 templates | Yes | Yes |
| SQL steps, expressions and variables | Yes | Yes |
| Data quality checks and table tests | Yes | Yes |
| Vector databases | Yes | Yes |
| Change data capture | No | Yes |

## Running pipelines

| Feature | Free | Enterprise |
|---|:-:|:-:|
| Run by hand, on a schedule or from another system | Yes | Yes |
| Retries, resume and backfills | Yes | Yes |
| Run history and logs for each step | Yes | Yes |
| Memory and disk limits for large data | Yes | Yes |
| Backups to a folder, S3, Azure or Google Cloud | Yes | Yes |
| Database for Flow's own settings | SQLite | SQLite or PostgreSQL |
| More than one server | No | Yes |

## Alerts

| Feature | Free | Enterprise |
|---|:-:|:-:|
| In the app, browser, email, Slack, Discord and webhook | Yes | Yes |
| A run takes too long, or a schedule was missed | Yes | Yes |
| A password or key is about to expire | Yes | Yes |
| Quiet hours, daily summary and rules for each event | No | Yes |

## Teams and control

| Feature | Free | Enterprise |
|---|:-:|:-:|
| Accounts | One | As many as your plan allows |
| Roles and access for each project | No | Yes |
| Development, test and production servers | No | Yes |
| Approval before a change goes live | No | Yes |
| Two-step sign-in | No | Yes |
| Single sign-on | Planned | Yes |
| Record of who did what | In the server log | Audit log with search and export |
| Lineage | Yes | Yes |

## AI

| Feature | Free | Enterprise |
|---|:-:|:-:|
| Flow Assistant and AI help in the editor | Yes | Yes |
| A model on your own computer, or your own API key | Yes | Yes |
| Private data hidden before anything goes to a model | Yes | Yes |
| You confirm every change the assistant wants to make | Yes | Yes |
| Record of every AI request | Yes | Yes |
| One AI setup and budget for the whole team | No | Yes |

## Our rules

1. **A free feature stays free.** We do not move features from the free edition to
   the paid one.
2. **Correct results are never a paid feature.** Retries, resume, safe writes and
   honest errors are in both.
3. **Knowing what a run did is never a paid feature.** Both editions keep every run with
   its steps and row counts.
4. **Enterprise code is not in this repository.** The free edition works fully
   without it.
5. **Flow Assistant does not advertise.** It talks about Enterprise only when you
   ask.

Enterprise adds what a company needs around the product: teams, control over
changes, more servers and support.

## For developers

Flow decides which edition it is in one place,
[`backend/revoluzen_flow/licensing.py`](backend/revoluzen_flow/licensing.py). Without
a license manager it is the free edition. An Enterprise step is visible in the free
edition. When you run it, it stops and names the feature it needs.

Get the numbers on this page from the code, not from another document:

| Number | Where it comes from |
|---|---|
| Steps | `frontend/src/components/help/nodeCatalog.ts`, checked by `helpNodeCatalog.test.ts` |
| Connectors | `CONNECTION_TYPES` in `frontend/src/components/pages/ConnectionsPage.tsx`, without the ones marked roadmap |
| Templates | `frontend/src/templates/catalog.ts` |

Last checked against the code: 30 December 2026.
