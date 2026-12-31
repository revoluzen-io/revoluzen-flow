# What Flow does, and what it does not

Use this page to decide quickly if Flow fits your work.

Flow is a **batch** tool. It reads data, changes it, checks it and writes it, by hand
or on a schedule. The work happens in DuckDB, inside the Flow process.

## What it does

| You want to | Can you? | Good to know |
|---|---|---|
| Move data between files, databases, warehouses and APIs | Yes | [76 connectors](connectors.md). Some are marked Beta. |
| Change data with ready-made steps or SQL | Yes | Joins, totals, pivots, history tables and more |
| Check data quality | Yes | Drop, tag or separate bad rows, or stop the run |
| Run on a schedule, with retries and alerts | Yes | Every few minutes, daily, weekly, monthly or a cron rule |
| Start a pipeline from another system | Yes | [With an address and a key](user-guides/external-triggers.md) |
| Run one pipeline from another | Yes | With the **Execute Pipeline** step |
| Read Kafka and other queues | Yes, in batches | Each run reads what is waiting, then stops |
| See where data came from | Yes | Lineage for pipelines, runs and columns |
| Get help from AI | Yes | With a model on your own computer or your own key |
| Read database changes (change data capture) | Enterprise only |  |
| Work as a team | Enterprise only | The free edition has one account |

## What it does not do

| You need | Use instead |
|---|---|
| Results within milliseconds | A streaming system, such as Flink |
| One job spread over many machines | Spark, or your warehouse. Flow can send SQL to a warehouse. |
| A lakehouse with a catalog and access rules | Flow reads and writes Delta tables, but does not manage a catalog |
| To train machine learning models | An ML platform |
| A feature store | A product made for that |

## Where the work happens

You can do the work in Flow or in your database.

**In Flow.** Steps such as Join, Aggregate and SQL Transform run in DuckDB on Flow's
computer. This is the normal way.

**In your database.** The **Execute SQL** step sends your SQL to a connection, and the
database does the work. Use this when the data is already in a warehouse.

| System | Load data into it | Run SQL in it |
|---|---|---|
| PostgreSQL, MySQL, MariaDB, SQLite | Yes | Yes |
| SQL Server, Azure Synapse | Yes | Yes |
| Snowflake, BigQuery, Redshift | Yes | Yes |
| Databricks | Yes, through files in ADLS or S3 | Yes |

## If you use dbt

Flow can [import a dbt project](../samples/dbt/README.md). Each model becomes a SQL
step that runs in DuckDB, not in your warehouse. SQL written for Snowflake or
BigQuery may need changes. If you want the models to keep running in the warehouse,
use the Execute SQL step instead.

## Read next

- [Free and Enterprise](editions.md)
- [Reliability](RELIABILITY.md), with the known limits
- [Scaling](scaling.md): how much data one computer can handle
