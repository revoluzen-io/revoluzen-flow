# PostgreSQL

Read from and write to PostgreSQL. This connector is marked **Beta**. The driver comes
with Flow, so there is nothing else to install.

## Connect

1. Open **Connections → New Connection** and choose **PostgreSQL**.
2. Enter the host, port, database, user name and password.
3. Click **Test**, then **Save**.

Use a database user with only the rights that the pipeline needs. For a source, that is
`USAGE` on the schema and `SELECT` on the tables.

## Read

Add a **Source** step and choose the connection. Then choose a table or write a query.

### Read only new rows

Choose **Incremental** and a column that grows with every change, such as `updated_at`
or an increasing number. Flow remembers the highest value after each successful run, and
the next run reads only rows above it.

- If a row changes but this column does not, Flow misses the change.
- Rows can arrive late. See
  [Rows that arrive late](../reliability-1.2.md#rows-that-arrive-late).
- Flow does not see deleted rows. Reading database changes is in
  [Enterprise](../editions.md).

## Write

Add a **Destination** step and choose the connection, the table and how to write:

| Way to write | What happens when you run it again |
|---|---|
| Append | The rows are added again |
| Replace | The table has only the new rows |
| Merge | Rows with the same key are updated, others are added |

For large loads, use **Copy Data** with staging. It uses PostgreSQL's `COPY`, which is
much faster than single inserts. The [benchmark](../benchmarks/postgres-competitive-2026-11.md)
has numbers.

## Check a connection from the command line

This script only reads. You need a copy of the repository.

```bash
python backend/scripts/postgres_smoke_test.py --dsn "postgresql://user:password@host:5432/orders"
```

It connects, lists the schemas and tables, and reads a few rows. Add
`--probe-schema public --probe-table customers` to check one table. It ends with exit
code 0 if everything worked. A password on the command line can stay in your shell
history, so you can also use `--connection-id` with a saved connection.

## If something goes wrong

| What you see | What to do |
|---|---|
| The table list is empty | The user has no `USAGE` right on the schema, or no `SELECT` right on the tables. |
| The connection times out | Check the host, the port and the firewall. |
| Too many connections | Run fewer pipelines at the same time with `REVOLUZEN_FLOW_MAX_CONCURRENT_RUNS`. |

## Read next

- [SQL Server](sqlserver.md)
- [All connectors](../connectors.md)
