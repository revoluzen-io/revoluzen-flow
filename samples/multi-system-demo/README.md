# Five pipelines between five systems

These samples move data between SQL Server, PostgreSQL, MySQL, S3 storage and a web API. The
systems run in Docker on your computer, and the data is made up.

| # | From | To |
|---|---|---|
| 19 | SQL Server | PostgreSQL |
| 20 | Web API | SQL Server |
| 21 | PostgreSQL | MySQL |
| 22 | MySQL | S3 storage (MinIO) |
| 23 | S3 storage (MinIO) | Web API |

Each pipeline has seven steps: read, filter, remove duplicates, calculate an amount, sum by
region, sort and write. Every result has two rows: North = **275** and South = **150**. You can
run them again and the totals stay the same.

## Before you start

- Docker. SQL Server alone needs 2 GB of memory.
- Flow installed from source, in the environment `.venv`. See the
  [developer guide](../../docs/dev-guide.md).
- For SQL Server, [Microsoft's ODBC driver](../../docs/connectors/sqlserver.md#install-the-microsoft-driver)

Run all commands in the main folder of the repository. They are for Windows. On macOS and
Linux, use `.venv/bin/python`.

## Start the systems

1. Create the settings and start the databases:

   ```powershell
   .venv\Scripts\python.exe samples\multi-system-demo\demo.py prepare
   docker compose -f samples/multi-system-demo/compose.yaml --profile sqlserver up -d
   ```

   `prepare` writes a random password to a file named `.env`. Keep that file.

2. Start the sample API in a second terminal:

   ```powershell
   .venv\Scripts\python.exe samples\multi-system-demo\sample_api.py
   ```

3. Add the data, then run all five:

   ```powershell
   .venv\Scripts\python.exe samples\multi-system-demo\demo.py seed
   .venv\Scripts\python.exe samples\multi-system-demo\demo.py run
   ```

`run` starts each pipeline twice, checks the row counts of every step and reads the results
back. It ends with an error if something is wrong.

**Without SQL Server,** leave out `--profile sqlserver` and add `--skip-sqlserver` to `seed`
and `run`. Then only 21, 22 and 23 run.

## Open them in Flow

With Flow running, set `REVOLUZEN_FLOW_TOKEN` to a session token and run:

```powershell
.venv\Scripts\python.exe samples\multi-system-demo\demo.py import --base-url http://127.0.0.1:8001 --workspace default
```

This creates the five connections and pipelines. The files in `exports/` are for
**Pipelines → Import**, but the connections must exist first. They never contain passwords.

The sample API is on your own computer, and Flow blocks such addresses by default. Set these
two before you start Flow, and only for this demo:

```powershell
$env:REVOLUZEN_FLOW_API_SOURCE_ALLOW_PRIVATE = '1'
$env:REVOLUZEN_FLOW_HTTP_ALLOW_PRIVATE = '1'
.\start.ps1
```

## Look at the results

| What | Where |
|---|---|
| Orders from the sample API | `http://127.0.0.1:28080/orders` |
| What the API received | `http://127.0.0.1:28080/results/shipments` |
| S3 storage | `http://127.0.0.1:29001`, user `revoluzen_flow_demo`, password in `.env` |
| PostgreSQL, MySQL, SQL Server | Ports 25432, 23306 and 21433 |

## Stop

```powershell
docker compose -f samples/multi-system-demo/compose.yaml --profile sqlserver stop
```

This keeps the data. Stop the sample API with **Ctrl+C**.
