# Steward

Steward looks at your pipelines and their history, and tells you when something needs
attention. For example, it tells you when two pipelines read the same data, when a source
loses a column, or when a run brings far fewer rows than usual.

Steward only reads. It never changes a pipeline, a connection or a schedule, and it never
runs one. You decide what to do.

## Open it

Click the **eye icon** at the top of any page. The number shows how many findings are open.

| Tab | What it shows |
|---|---|
| **Findings** | What Steward found, and what you can do about it |
| **Memory** | How often each problem has come back |
| **Settings** | What to show, and when to notify you |

Steward checks again when you save a pipeline or click **Re-scan**.

## What it finds

| Area | Examples | More |
|---|---|---|
| Pipelines | Two pipelines read the same source or do the same work. The same logic is in several pipelines. A managed table that no pipeline uses. | This page |
| Steps | A step gives no rows several times. A join gives far more or far fewer rows than it got. A filter removes everything. | [Rows read and written](cost-tracking.md) |
| Columns | A column was added, removed or changed its type | [Changed columns](schema-drift.md) |
| Row counts | A run reads far more or fewer rows than usual | [Unusual row counts](volume-anomaly.md) |
| Connections | Sign-in fails, the server does not answer, or a key will expire soon | [Connection problems](connector-health.md) |
| Data quality | Results that you send from dbt, Great Expectations, Soda or your own checks | [Data quality results](quality-checks.md) |
| Rules of your company | Test and production connections in one pipeline, a destination that is not on your list, or columns that look like personal data | [Data rules](governance.md) |
| Your own checks | Anything you write as a small YAML rule | [Your own rules](custom-rules.md) |

Steward learns from complete runs. A sample run in the editor does not count. Some checks
need a few runs before they can say what is normal.

## What to do with a finding

| Button | When to use it |
|---|---|
| **Mark resolved** | You fixed it. If it comes back, Steward tells you that it returned. |
| **Dismiss (intentional)** | It is meant to be like that. Steward stops showing it. Add a reason for later. |

When you resolve a finding, you can write down what fixed it. Steward can show that note
again when the same problem returns. See [Lessons](memory-layer.md).

## Notifications

Important findings also appear under the bell. You get one notification for each finding,
not one for each check. You get another one only if it becomes more serious or comes back
after you resolved it.

A finding becomes more serious when it stays open for at least a day and Steward has seen
it several times.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `enabled` | On | Turns Steward on or off |
| `min_severity` | `p3` | Hides findings below this level. `p1` is the most serious. |
| `scan_on_save` | On | Checks again when you save a pipeline |
| `auto_stale_days` | 30 | Hides a finding that nobody has touched for this many days |
| `escalate_after_n_occurrences` | 5 | How often it must return before it becomes more serious |
| `notify_on_finding` | On | Shows findings under the bell |
| `notify_min_severity` | `p2` | The lowest level that appears under the bell |

## Does it use AI?

No. The checks are plain code and work without a model or an internet connection.

## For developers

The API is under `/api/steward`, and the code is in `backend/revoluzen_flow/steward/`.
[How Steward is built](architecture.md) explains the design.
