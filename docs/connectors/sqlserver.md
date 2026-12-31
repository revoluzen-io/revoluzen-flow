# SQL Server

Read from and write to SQL Server and Azure SQL. This connector is marked **Beta**.

## Install the Microsoft driver

Flow needs Microsoft's ODBC driver on the computer where it runs. Version 18 or 17 both
work.

| System | How to install it |
|---|---|
| Windows | [Download it from Microsoft](https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server) |
| Linux | [Microsoft's steps for each distribution](https://learn.microsoft.com/en-us/sql/connect/odbc/linux-mac/installing-the-microsoft-odbc-driver-for-sql-server) |
| macOS | `brew tap microsoft/mssql-release && brew install msodbcsql18` |
| Docker | [Build the image with the driver](../install/database-drivers.md#docker) |

## Connect

1. Open **Connections → New Connection** and choose **SQL Server**.
2. Enter the server, port (usually 1433) and database.
3. Enter a user name and password, or use Windows sign-in.
4. Click **Test**, then **Save**.

With Windows sign-in, Flow connects as the Windows user that runs Flow. If Flow is a
service, give the service's user the rights in SQL Server.

### Encryption and certificates

Two settings of the connection decide this, with driver 17 and 18:

- **Encrypt** encrypts the connection.
- **Trust Server Certificate** accepts the server's certificate without a check. Leave
  it off, and Flow connects only if the certificate is valid.

Many test servers, and new installs of SQL Server, use a certificate that they made
themselves. An encrypted connection to such a server fails with "The certificate chain
was issued by an authority that is not trusted". Install the certificate of the
authority on the computer that runs Flow. If you know the server and accept the risk,
turn on **Trust Server Certificate**.

Version 1.1.0 and earlier accepted every certificate with driver 18.

## Read

Add a **Source** step and choose the connection. Then choose a table or write a query.

### Read only new rows

Choose **Incremental** and a column that grows with every change, such as a
`LastModified` time or an identity number. Flow remembers the highest value after each
successful run, and the next run reads only rows above it.

If a row changes but this column does not, Flow misses the change. Flow does not see
deleted rows. For late rows, see
[Rows that arrive late](../reliability-1.2.md#rows-that-arrive-late).

## Write

Add a **Destination** step and choose the connection, the table and how to write:

| Way to write | What happens when you run it again |
|---|---|
| Append | The rows are added again |
| Replace | The table has only the new rows |
| Merge | Rows with the same key are updated, others are added |

## Check a connection from the command line

This script only reads. You need a copy of the repository.

```bash
python backend/scripts/sqlserver_smoke_test.py --connection-id <id>
```

It connects, lists the schemas and tables, and reads a few rows. Add
`--probe-schema dbo --probe-table Customers` to check one table. To check a server that
is not saved in Flow, use `--connection-string` with a full ODBC connection string.

## If something goes wrong

| What you see | What to do |
|---|---|
| `The certificate chain was issued by an authority that is not trusted` | See [Encryption and certificates](#encryption-and-certificates). |
| `IM002: Data source name not found` | The Microsoft driver is not installed, or its name is different. On Windows, `Get-OdbcDriver` lists the drivers. On Linux, `odbcinst -q -d` does. |
| Windows sign-in fails when Flow is a service | The service runs as a different user. Give that user access, or use a SQL Server login. |
| The first connection to Azure SQL times out | A serverless database can take a minute to wake up. Try again. |

## Read next

- [PostgreSQL](postgres.md)
- [Database drivers](../install/database-drivers.md)
- [All connectors](../connectors.md)
