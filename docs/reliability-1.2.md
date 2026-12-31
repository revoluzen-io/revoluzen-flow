# Lineage, retries and backfills

The technical details behind [Reliability](RELIABILITY.md): how to read lineage, which
errors are tried again, how to stop a run and how to load old data again.

## Lineage

### What each run did

Every step that works records its columns, its row count and its times.

```http
GET /api/lineage/runs/{run_id}
GET /api/lineage/workflow/{workflow_id}/runs
```

```json
{
  "run_id": "run-abc",
  "step_runs": [
    {
      "step_id": "s1",
      "step_label": "Load orders",
      "columns_out": ["id", "amount"],
      "rows_in": 0,
      "rows_out": 10000
    }
  ]
}
```

### Send lineage to another tool

Flow can send [OpenLineage](https://openlineage.io) events to Marquez, DataHub and
other tools that read them. Set the address, then restart Flow. Flow sends the events
when a run ends.

| Setting | What it does |
|---|---|
| `REVOLUZEN_FLOW_LINEAGE_OPENLINEAGE_URL` | Where to send the events |
| `REVOLUZEN_FLOW_LINEAGE_NAMESPACE` | The namespace. The default is `revoluzen-flow`. |
| `REVOLUZEN_FLOW_LINEAGE_REDACT_COLUMNS=1` | Leaves out the names of the columns |

### Who uses an output

Flow cannot see that a dashboard or another tool reads your table. You can tell it, and
then look up who would be affected by a change.

```http
POST   /api/lineage/consumers
GET    /api/lineage/consumers?output_id=...
GET    /api/lineage/consumers/_overview
DELETE /api/lineage/consumers
```

`POST` and `DELETE` need `output_id`, `consumer_id` and `consumer_type`.

## Retries

### Kinds of failure

Each failed step gets a kind. You see it on the run.

| Kind | Example | Does trying again help? |
|---|---|---|
| `transient` | A timeout or a short network problem | Yes |
| `dependency` | Another system is down, or a password has expired | Sometimes |
| `data_quality` | An empty value where one is required | No |
| `user_input` | A wrong setting in the pipeline | No |
| `fatal` | No memory or disk space left | No |
| `unknown` | Anything else | No |

### Retry rules for a pipeline

By default, each step uses its own retry setting. You can also give the whole pipeline
one rule, so that Flow does not retry an error that cannot go away by itself.

There is no screen for this yet. Set `retry_policy` through the API when you save the
pipeline:

```json
{
  "retry_policy": {
    "enabled": true,
    "max_attempts": 3,
    "initial_backoff_seconds": 2.0,
    "backoff_multiplier": 2.0,
    "backoff_max_seconds": 60.0,
    "retry_on": ["transient", "dependency"]
  }
}
```

The wait doubles after each attempt here, up to 60 seconds. Use `1.0` as the multiplier
to always wait the same time.

## Stop a run

Click **Stop** on the run. Flow stops before the next step. If a step is waiting for a
database, Flow also asks the database to cancel the query, where its driver allows it.

## Load old data again

### Rows that arrive late

An incremental source remembers the newest row that it has read. A row that arrives
later with an older time would be missed. To catch those rows, set **Re-read last N
seconds** in the **Incremental** tab of the source. `86400` is one day.

The same rows are then read more than once, so write them with **merge** on a key. With
append you would get duplicates.

### Continue a backfill

If a backfill stops halfway, click **Resume** on it. Flow skips the periods that worked
and continues with the first one that did not.

```http
POST /api/executions/backfill/{id}/resume
```

To choose the period yourself, send `{"from_window": 17}`.

### Update rows by key

Destinations for warehouses and databases have a **merge** mode. Enter the key columns
in **Merge Key Column(s)**. Rows with a key that exists are updated, and the others are
added.

### Deleted rows

If the source marks deleted rows, for example with `is_deleted` or `deleted_at`, the
warehouse destination can delete them. Choose **merge**, and enter that column in
**Tombstone Column**. A row is deleted from the destination when the column is true, not
0, or filled in. The other rows are merged as usual. If the column should not be in the
destination, skip it in the column mapping: the deletes still work.

Flow merges first, then deletes. If a run stops between the two, run it again. This is
not available for BigQuery.

If the source removes rows without a mark, Flow cannot see it. Load the full table with
**replace**, or use change data capture in
[Enterprise](editions.md).
