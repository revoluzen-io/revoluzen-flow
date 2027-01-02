# Changelog

All notable changes to Revoluzen Flow are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

API stability policy: see `docs/api.md`. The HTTP API surface under `/api/*`
follows the compatibility rules documented there.

## [Unreleased]

## [1.1.0] — 2027-01-02

Runs no longer lose or repeat rows without saying so, Flow Assistant can change
the pipelines you have, and pipelines can start from a file, another pipeline or
a signed call.

**Before you upgrade,** make a copy of your data folder, then check these. Each is
explained below:

- A pipeline that was losing rows can now stop with an error that names the
  setting to change.
- Pre-SQL and Post-SQL saved in a Database destination start to run.
- A condition you set on a link in the past was never saved. Set it again.
- Dates with a time zone are now written to MySQL and SQL Server in UTC.
- Copy Data gives a new table real column types in place of text.
- The free edition is one account per install. Accounts that exist keep working.
- The `deploy` command is gone from the free edition.

**If you use S3 steps,** open them. Some settings that had no effect work now:

- Keys and an endpoint typed in a step with no saved connection are used. Correct or clear old values.
- "Read folder" reads every matching file. Make sure that the step names a folder.
- A step saved with "List objects", or with a file format the step does not have, stops with an error that says what to choose.

**If you use SQL Server with encryption on,** test each connection. Flow now checks the server's certificate, unless Trust Server Certificate is on. With Microsoft's driver 18 it accepted every certificate, whatever the setting said. A server with a certificate of its own, as a new SQL Server has, is refused until you install that certificate or turn on Trust Server Certificate.

**If you test a GraphQL, API or other web connection** whose server has a certificate of its own, the test is refused until this computer trusts the certificate or you turn off Verify SSL in the connection.

**If a Warehouse destination that merges has a Tombstone Column saved,** check it. The setting had no effect. Now it deletes the marked rows from your table.

**If you use Email, API or Webhook destinations,** open them and check the settings. Some had no effect and work now. Clear old values you do not want:

- Email: the message and the attachment format. STARTTLS is now on or off as the saved connection says, not as the step says.
- API: the sign-in and Batch Size of the step. The step's sign-in is used in place of the connection's. A connection saved with Authentication "None" no longer sends an old token. A step whose URL is on a different site from its connection stops when the connection has a sign-in, as in HTTP Request, so the sign-in is not sent there.
- Webhook: Content Type, Signing Key and Payload Template. A Signing Key that is not a base64 key stops the run.

**If you use reports on the page of a connection,** run them again and do not trust earlier results. If the database could not be reached or the query was wrong, a report could show an answer that did not come from your database. A report parameter now stands for a value only, not for a table or column name.

### Changed

- Help has guides for starting a pipeline when a file arrives or after another pipeline, areas and notes on the canvas, linked SQL Servers, and checking that Flow works. Texts about features that were only planned are gone.
- Settings > About shows health (database, schedules, email, memory, disk) in place of fixed numbers of nodes and connectors.
- Links to documents open in Help, also without internet. Two user guides that were missing from the list are there now.
- The free edition is one account per install, as the edition notes always said. Without an Enterprise licence, inviting people (`POST /api/auth/invite`) answers 403 `enterprise_required`, and a stored "allow sign-up" setting no longer reopens sign-up once the first account exists. `REVOLUZEN_FLOW_BOOTSTRAP_ADMIN=1` now seeds its admin only into an install with no accounts, instead of adding one next to an account you created yourself. Accounts that already exist keep working.

### Added

- Send Each Row Once, by Key, in the Email, API, Webhook, Kafka and other stream and queue destinations. Later runs, retries and backfills leave out the rows this step already sent. A run that stops right after a send can still repeat some rows. See `docs/idempotency.md`.
- Tombstone Column in the Warehouse destination, for merge. Rows that the source marks as deleted are deleted from the destination. Tested on PostgreSQL and SQL Server; not yet on a real Snowflake or Redshift. Not available for BigQuery.
- A plugin can add a new step to the canvas. See `docs/extend/build-a-node.md`.
- The S3 Source reads a folder: every file that matches File Pattern becomes one table, with columns matched by name. Folders inside the folder are not read. This choice was in the form, but the step read one file only.
- The S3 Source reads Avro, ORC, Excel and XML files, and the S3 Destination writes Excel and XML. The form offered these formats, but the step read them as CSV and wrote Parquet.
- A model is checked when you connect it (Insights → AI Provider). Flow asks it five short questions and names the Flow Assistant features it is not a good fit for, why, and what to choose instead. It blocks nothing.
- Flow Assistant changes a pipeline you already have: "also sort by amount", "change the filter to amount > 500". In the Editor it changes the open pipeline, with Undo; in a chat it changes the draft.
- Flow Assistant builds pipelines from every page, not only the Editor, and reads common steps without a connected model. The draft asks for whatever a step still needs (a file, a condition, a column), offers the columns that reach the step, and lets you change, add and remove steps before you apply it.
- The message box of Flow Assistant grows with the text on every page. Shift+Enter starts a new line.
- Offline mode: with `REVOLUZEN_FLOW_AIR_GAPPED=1` Flow makes no outside calls of its own, such as the update check, usage data, price and model lists, model and driver downloads. Connections and AI providers you set up still work. See `docs/install/security-hardening.md`.
- Rename Columns has "Keep the other columns", and lists the columns the step drops. It is off in saved pipelines, which run as before.
- Streams and queues: Amazon Kinesis, Amazon SQS, Google Pub/Sub, Azure Event Hubs, MQTT, RabbitMQ, NATS JetStream and Apache Pulsar sources and destinations (RabbitMQ, Pulsar, Event Hubs and Kinesis were "Coming soon"). Logs keep each step's place; queue messages are confirmed only after the whole run succeeds and given back after a failure or a Sample run.
- Kafka: one connection for Apache Kafka, Redpanda, Confluent Cloud, Amazon MSK (including IAM sign-in) and Azure Event Hubs' Kafka endpoint; message keys, headers and times as columns; Avro with a Schema Registry; headers and Avro on the Kafka destination; Debezium change events as change rows.
- Change data capture (Flow Enterprise): PostgreSQL straight from the database's change log (no Debezium or Kafka), and MySQL / MariaDB from the binary log; the Database destination's new Apply changes mode keeps a copy of a table up to date.

### Fixed

- The connection test for GraphQL, and two simpler tests for web addresses, accepted any certificate. The GraphQL test also sent the connection's key to such a server. All three check the certificate now, unless Verify SSL is off. The GraphQL form has this setting too.
- The Email destination uses the message and attachment format chosen in its form. They were saved under names the step did not read, so each email had the standard text and a CSV file. Excel and "none" work now, Parquet is in the list, and `{row_count}` and `{date}` are filled in in the subject and the message. The form suggested `{{row_count}}`, which stops a run. Pipelines with the older names work as before.
- The API destination uses the Auth Type and Batch Size of its form. With no Batch Size, all rows go in one request, as before. The form showed 100.
- The API destination signs in the way its saved connection says: API key in a header or in the address, Basic, OAuth 2.0 client credentials or a custom header. It sent every key as a Bearer token and left the others out. It also follows Custom Headers and Verify SSL, and adds a URL such as `/orders` to the connection's address.
- The Webhook destination uses its Content Type, Signing Key and Payload Template. `{row_count}` and `{data}` are filled in in the template. The form suggested `{{row_count}}`, which stops a run. Requests are signed in the Standard Webhooks format. With no URL, the address of a Slack connection is used.
- An error of the Webhook destination names only the host, because the rest of the address is often the secret. An error of the API destination leaves out the query string. A key with a line break in it, or an address with a space, no longer puts the key or the address in the error.
- The Email destination and the Test button of an SMTP connection follow Use STARTTLS, and the Email destination can use port 465.
- Email destinations and Send Email steps can use a SendGrid connection, through SendGrid's mail server. Not yet tested with a real SendGrid account.
- The Send Email step suggested `{{pipeline_name}}`, `{{row_count}}` and `{{duration}}`, which stop a run. It now suggests column names, such as `{order_id}`, which it fills in.
- The Email destination no longer asks for a mail server in the step. A pipeline without a saved connection was refused anyway.
- `idempotency_key` and `tombstone_column` were in the code but did nothing.
- SQL Server connections accepted any certificate with Microsoft's driver 18, even with Trust Server Certificate off. Some steps also ignored the driver, encryption and Windows sign-in settings of the connection. All of them use the settings now, and a refused certificate says what to do.
- A plugin with a new step type could not be used in a pipeline, and the list of steps on the canvas failed while it was installed. A plugin that cannot load now shows why.
- A report on the page of a connection could run its query in the server's own DuckDB when the database could not be reached or the query was wrong. DuckDB can read files on the server, so a person who may change connections could read them. That way is gone, and the report shows why it failed.
- A report on a type of connection that has no reports could show made-up rows as if they were real. It now says that this type has no reports.
- The parameters of a report are sent to the database as separate values, so a quote in a value cannot change the query. Before, `'{{name}}'` with quotes around it was open to this. Numbers, dates and true/false values are checked.
- A report on a SQLite connection cannot open Flow's own database, and an error never repeats a password.
- The Connections page shows why a report failed. It showed nothing.
- Reports on SQL Server use the driver, encryption, certificate and Windows sign-in settings of the connection.
- With a DuckDB version before 2.0, two runs that both needed more than their memory limit at the same time could overwrite each other's temporary data. The server process could end, or a value could be wrong without an error. Every run, every item of a For Each, and every preview and check now has a folder of its own. It is removed at the end, also after a failure or Stop. DuckDB 2.0.0 did not have this fault in our tests.
- Temporary folders left by a server that was killed are removed when a server on the same computer runs a pipeline again. Files that an earlier version left directly in `duckdb_spill`, or in a `.tmp` folder where the server starts, can be deleted while the server is stopped.
- With the SQL sandbox on, a pipeline can no longer read the temporary data of another run.
- `.env.example` named a setting for the temporary folder that does not exist. The right name is `REVOLUZEN_FLOW_DUCKDB_TEMP_DIR`.
- S3 steps without a saved connection use the access key, secret key and endpoint typed in the form. They were saved under names the step did not read. Pipelines with the older names work as before.
- The S3 Source read JSON Lines files as CSV, and tab-separated files with commas unless the name ended in `.tsv`.
- S3 steps with a saved connection showed two File Format fields. There is one now, with only the formats the step has.
- An SFTP connection with no protocol saved is read, written and tested over SFTP, not FTP.
- The form of an FTP / SFTP Source showed CSV when no format was saved, but the step goes by the file name. It says so now.
- S3 and FTP / SFTP destinations replace their file on each run, so they no longer stop a backfill or show "Re-runs duplicate".
- Incremental on SQL Server: the second run failed when the cursor column was a `DATETIME` with milliseconds. With `DATETIME2` or `DATETIMEOFFSET` the last row could be read again on every run, and with a login whose language puts the day first, 5 December could be read as 12 May.
- Links to Flow Enterprise opened a page that does not exist.
- A pipeline drafted by AI could lose which output a branch link came from, and a drafted Rename step dropped every column it did not rename.
- The Guided Builder wrote some settings under names the steps do not read.
- Flow Assistant has the same icon in the Editor and on every other page.
- **The command line works with a running server again.** `run` and `logs` called addresses that do not exist, and no
  command could sign in, so a server refused most of them. They now use `REVOLUZEN_FLOW_EMAIL` and
  `REVOLUZEN_FLOW_PASSWORD`, or ask. `run` reads every row and waits for the end; `--sample` writes nothing. `import`
  keeps the named areas of the canvas. See `docs/api.md`.
- The `deploy` command is gone from the free edition. It never worked here: a second person has to approve first,
  and the free edition has one account. Flow Enterprise has it.
- **Database Source that reads a table or a procedure**: it could be refused before the run with `requires 'query' parameter`.
  The check now asks for the table or the procedure.
- **A pipeline with a sticky note on it can be saved again.** The note was sent to the server as a step without a type, so the server refused the whole pipeline. Auto-save did not say so, and work done after adding the note was lost when the page was closed. Notes are now saved with the pipeline, with their text, colour, size and place. They stay through versions, copies, templates, export and import, never change how the pipeline runs, and can be undone.
- Undo and Redo after an auto-save are now saved too. They did not mark the pipeline as unsaved, so what you brought back was gone after the page was closed.
- A merge into a database table kept only the columns that were in the step's input. It deleted the rows with the same keys and added them again, so every other column went back to its default or became empty, and the run reported success. Those rows are now updated in place, in the Database destination and in Copy Data, and the database user needs the right to update the table. An input with every column of the table is written as before. Copy Data with staging on SQL Server no longer fails when a required column is not in the input, or when the input has only the key columns. Check tables that an earlier merge wrote with only some of the columns: Flow cannot bring lost values back.
- Apply changes had the same fault: inserts and updates from change data capture reset every table column that is not in the changes. Those columns now keep their values, and a row that is deleted and then inserted again starts fresh. When the table has such columns, the database user needs the right to update the table, and a load in which two rows swap a unique value is refused by the database and writes nothing. On MySQL, an update that PostgreSQL sends without its large values no longer adds the row a second time when it arrives twice, and an insert and such an update in one run no longer lose the large value. Copy Data with staging on PostgreSQL no longer fails when a required column is not in the input and the row is already there. The Redshift merge loader could not make its staging table; it is rewritten and tested on stand-ins (DuckDB and PostgreSQL), not yet on a real Redshift. Copy Data with staging also appended to and overwrote Redshift tables by column position, so an input with its columns in another order could fill the wrong ones, and one with only some of the columns failed. Each value now goes to its own column, and an overwrite empties the table only after the new rows are staged. Check Redshift tables that were loaded this way. A Redshift connection saved in the app now works with staging and merge: the loader did not read the saved user name, and the form had no place for the S3 bucket. The form now has the staging bucket and folder, the IAM role, the region and an optional AWS key. The role is required, because Redshift loads Parquet files with a role only; an access key is used just to put the files in the bucket and is no longer written into the COPY statement. Overwrite and Recreate in Copy Data with staging added the new rows to a Redshift table instead of replacing it, and the run reported success. The table is now made again with the columns and types of the input, and stays as it was when the load fails. A missing table is now made on append too. Check Redshift tables that were overwritten this way for old or repeated rows. Flow cannot bring back values that Apply changes emptied earlier.
- Restoring a backup from the backup list restored nothing. Its table filter treated `_` as a wildcard and skipped every table, and the endpoint rejected the request body the app sends (422). Restore and Preview now see every data table. A restore runs as one transaction that rolls back on any error, empties tables that were empty in the backup, keeps the running version's schema number, refuses backups from a newer version, and lists tables and columns it could not place. Local backup names can no longer point outside the backups folder.
- **A run that writes data reads every row or fails.** These steps used to keep part of the data and report success:
  - Microsoft Graph and REST API sources stopped at Max Pages. API paging also ended early at a short page, an empty page with more after it, an error reply, or a `Link` header it did not recognise.
  - Lookup (Activity) stopped at Max Rows.
  - MongoDB, and a new warehouse source step, stopped at 1,000 rows. **A warehouse source step saved earlier keeps its Row limit of 1000: clear it to read everything.**
  - A file source over `REVOLUZEN_FLOW_MAX_SOURCE_ROWS` (off by default) was cut at the limit.
  - Copy Data with "Skip incompatible rows" dropped the whole write when any of it failed. The setting is gone, and is ignored in saved pipelines. A mapping of a column the source does not have, which wrote empty values, is now an error.

  A Sample run may still stop early. **After upgrading, a pipeline that was losing rows fails with a message that names the setting to change.**
- **Stop and the time limit could be missed.** If either came just before a step's query started, the query ran to its end. The stop is now repeated until the step ends. This also covers a PostgreSQL read that is stopped while it is still connecting.
- **Runs now follow the label on a link.** The editor let you set a condition on a link, but the server dropped it on every save. A step behind an On Failure link ran when the step before it worked, and never when it failed.
  - The labels are now **On Success** (every new link), **On Failure** and **Always**. "On Completion" is gone: it was on almost every link and did nothing.
  - Existing pipelines run as before. Their links are On Success. **If you set On Failure on a link in the past, it was not saved: set it again.**
  - A step behind an On Failure link gets one row about the failure: the step, the error, the pipeline, the run and the time. It also fires when a Retry step runs out of retries, and when a step set to continue on error fails.
  - A run with a failed step still ends as failed and still sends its alerts, also when an On Failure step worked.
  - A destination behind an Always link does not run when the step before it failed, so an error never replaces your data.
  - Conditions are kept in versions, version comparison, templates, copy and paste, and export and import. A changed condition counts as a change to a published pipeline, marks the pipeline as unsaved, and can be undone.
- The Data Wrangler preview behind an On Failure link shows an example of the failure row. It used to show the rows of the step before it, which a run never gives it.
- Importing or exporting a template, and publishing one to the marketplace, now keeps the table names given to the inputs of a SQL step.
- **"Save with details" lost which output a branch link came from,** and the table names given to the inputs of a SQL step. This affects steps with more than one output, such as If or Conditional Split. It now saves links the same way as the normal Save. Open pipelines you saved that way and check where their links start. In Versions, the version just before "Save with metadata" usually still has the right links.
- Copy and paste, "Save as template", "Copy as JSON" and the export of an unsaved pipeline also lost which output a branch link came from. They now keep it.
- Writes that could repeat rows now fail instead: Truncate when the old rows can't be deleted, Merge with an empty key or with repeated keys in a batch of 5,000 rows or more, and a Copy Data script on a connection that can't run one.
- Copy Data's upsert and merge failed unless Enable Staging was on, because the Key Columns were not passed on.
- **The Database destination now runs its Pre-SQL and Post-SQL.** The form offered both, but no run used them. **Check saved steps before upgrading: SQL typed there starts to run.** Each takes one statement, and a failed write also undoes the Pre-SQL where the database allows it.
- **A Database destination on Snowflake, BigQuery, Redshift, Databricks, ClickHouse or Oracle ignored its write mode and always added rows,** so every run repeated them. "Empty the table, then insert" now replaces the rows on Snowflake, Redshift and Oracle. Any other mode except Append stops the run before it writes. A step with no mode saved still appends.
- The same step ignored its Schema and wrote to the table of that name in the connection's default schema. **It now writes to the schema shown in the form.**
- A preview of a Warehouse Sink (JDBC) or Vector Sink step wrote to the real destination.
- **A Database step saved with `write_mode` instead of `mode` dropped and recreated its table, whatever the form showed.** It now runs the mode the form shows. The table was also lost under the older name `table_name`, so the rows went to a table called `output_table`. Flow's own AI wrote both older names; it now writes the current ones. **Check pipelines the AI built: their rows may be in `output_table`.** One saved as `write_mode: merge` with no key columns now stops and asks for them.
- Snowflake, BigQuery, Redshift, Databricks, ClickHouse and Oracle connections ignored Column Mapping in the Database destination. **Renamed and skipped columns now apply.**
- **The Warehouse destination could not run when set up in its form.** The form and the step used different names for the table, write mode and key columns, and the step could not connect to the warehouses the form offered. It now writes to Snowflake, BigQuery, Redshift, Databricks and ClickHouse, and the form offers only the modes each one has. The Connection String and Credentials boxes are gone, because no run used them: choose a saved connection.
- Appending dates, times, exact decimals or bytes to BigQuery stopped with an error. **They are written now.**
- A Warehouse destination stops instead of reporting success when its write mode is unknown, when Merge has no saved connection, or when Merge has Pre-SQL or Post-SQL, which it does not run. Merge refuses empty and repeated keys.
- A read position is saved only if no other run, and no Reset, moved it while the run was reading.
- The Change Data Capture step could not work: it decoded PostgreSQL's binary change format as text, confirmed each change as it read it, waited forever when fewer changes were waiting, and its Debezium mode saved its place in Kafka while still reading.
- Kinesis and SQS browsing ignored the keys saved in the connection.
- Copying a PostgreSQL `timestamptz` or SQL Server `datetimeoffset` column failed at the destination on an install without the `pytz` package, which came only with the Snowflake driver. Flow now asks for `pytz` itself. Without it, the column is read as text in UTC with its offset, so the moment stays the same. **A time of day with an offset (PostgreSQL `timetz`) lost its offset; it is now text that keeps it.** A column that mixes dates with other values, which stopped the read, is now text.
- **A date with a time zone copied to MySQL or SQL Server was stored as the Flow server's local time.** The database drivers drop the offset, so 01:00 UTC became 06:30 on a server in India and 20:00 the day before on one in New York, and the hour when the clocks go back could not be told apart. It is now stored in UTC: as it is in a MySQL `DATETIME`, and with the offset `+00:00` in a SQL Server `DATETIMEOFFSET`. A MySQL `TIMESTAMP` column holds the same moment whatever the MySQL server's time zone. This covers every write mode of the Database destination, Copy Data and the Warehouse destination. **Check tables loaded before this version, unless the Flow server's own time zone is UTC (the Docker default):**
  - Rows already there are not changed, so new rows in UTC sit next to old ones in local time. Load the table again, or correct the old rows once, before the first run on this version. For example, for a MySQL `DATETIME` column and a Flow server in India: `UPDATE visits SET seen = CONVERT_TZ(seen, '+05:30', '+00:00')`. Where the clocks change during the year, loading again is safer. Leave a MySQL `TIMESTAMP` column alone if MySQL and the Flow server were in the same time zone: it was already right.
  - A Merge that uses such a column as a key does not find the old rows, and adds them again.
  - A query or report that expected local time in these columns now sees UTC.
- A date with a time zone on the last day of year 9999, often used for "no end date", stopped a database write with "date value out of range" when the Flow server was east of UTC. It is written now, also with DuckDB 2.0.1, which returns such a date as text.
- With DuckDB 2.0.1, a merge keyed on a date with a time zone could stop with "merge keys are not unique" for two moments in the hour that comes twice when the clocks go back. They are two keys now.
- **A date without a time zone could not be written to a new SQL Server table** ("Cannot insert an explicit value into a timestamp column"). The column is now made as `DATETIME2`.
- **The Warehouse destination could add rows to a PostgreSQL or SQL Server table only once.** The second append failed with a schema error on any column that was not text. It now appends every time, and adds new columns on SQL Server too, which also failed. On SQL Server, decimal columns in a table this step makes keep their decimals; they were rounded to whole numbers. An append is refused when the table would round or cut the values without an error: decimals into a whole-number column or one with fewer decimals, or a date with a time into a date column. **Check amounts this step has already written to SQL Server, and load a rounded table again.**
- **MySQL tables made by Flow kept whole seconds only.** Dates and times were rounded, and a Merge or Apply changes that used one as a key added the same row again on every run. New columns are now `DATETIME(6)` and `TIME(6)`, which keep fractions of a second. A date without a time zone was a `TIMESTAMP`, which also refused dates after January 2038. Tables that already exist are not changed.
- **A Merge or Apply changes whose key is a date or time that the column in the table can't hold in full now stops before it writes, and names the column.** It added the same row again on every run. This applies to MySQL, SQL Server and PostgreSQL: a key with fractions of a second in a column that rounds them (MySQL `DATETIME`, SQL Server `DATETIME` or `SMALLDATETIME`, PostgreSQL `timestamp(0)`), or a date with a time in a `DATE` column. **Such a pipeline was adding duplicates: check its table.** Change the column to the type the message gives and load its rows again, or round the value before the write. Keys that fit, and columns that are not keys, work as before.
- A Merge or Apply changes keyed on a SQL Server `DATETIME` column added a row again on every run even when the value came from such a column, for example 10:15:30.003. It now finds the row.
- **A merge through a staging table into PostgreSQL failed on every column that was not text**, such as a number, a date or true/false. This is Merge in the Warehouse destination, and Copy Data with staging. It now writes all of them. In SQL Server, the same merges failed on a date that came as text and went into a `DATE`, `DATETIME2` or `DATETIMEOFFSET` column. It is now written as the Database destination writes it.
- Copy Data with staging wrote binary data to PostgreSQL as text that only looked like it (`b'...'`). The bytes themselves are written now. **Load binary columns copied this way again.**
- **Copy Data made every column text in a new table.** This happened when it recreated the table, and when its first append or merge made it. With staging, it happened only when it recreated a PostgreSQL table. Numbers, dates and true/false now get columns of their own type, as with the Database destination. It also stopped a merge into a new PostgreSQL table when the key was a number. **Check what reads a table that Copy Data recreates, before its next run:** a query that treats these columns as text, for example `amount = '7.50'` on a number or `LIKE` on a date, can give another result or stop. A table that already exists keeps its text columns unless it is recreated. A whole number too big for a `BIGINT` column now stops the load, as it does with the Database destination.
- **Copy Data with staging stopped when the PostgreSQL or SQL Server table did not exist yet,** also with Table Action set to autocreate. It now makes the table, as it does without staging. The same goes for Merge in the Warehouse destination. In PostgreSQL, a table made for a merge gets the key columns as its primary key. In SQL Server, a table name without a schema also stopped such a copy. It now means the `dbo` schema. **A mistyped table name no longer stops a staged append or merge: it makes a new table.**
- **Copy Data with staging did not replace a SQL Server table.** With Table Action set to recreate, or Write Behavior set to overwrite, it kept the old rows and added the new ones, and the run reported success. It now drops the table and makes it again, as it does without staging. If the load fails, the old table stays as it was. **Check SQL Server tables loaded this way for repeated rows:** the next run replaces them. The new table has only the columns of the copied data, and no indexes, keys or permissions of the old one. To keep those, set Table Action to truncate.
- **Copy Data with staging could write to the wrong PostgreSQL table.** When a table of the same name was both in `public` and in the schema set on the connection, a table name without a schema meant the one in `public`. It now means the one in the connection's schema, as it does without staging. **If you have both tables, check which one your copies filled:** rows already in `public` are not moved.
- **The Warehouse destination never worked with a MySQL connection.** Create, append and truncate all stopped with a syntax error, because table and column names were in double quotes. They work now. With the Schema setting left at `public`, the table is in the connection's own database.
- **The Warehouse destination stopped in SQL Server with the Schema setting left at `public`**, because SQL Server cannot have a schema with that name. Create, append and truncate now use `dbo` then, as Merge does.
- **The Warehouse destination stopped on a decimal or a time of day in SQLite**, and always with the Schema setting left at `public`. All of these work now, and the Database destination can write a time of day to SQLite too. SQLite has no decimal type, so a decimal is stored as a floating-point number.
- **A time of day lost its fraction of a second in SQL Server.** 10:11:12.654321 was stored as 10:11:12, without an error, by every way of writing to SQL Server. The fraction is now kept, as far as the column holds it. A time of day that goes into a `DATETIME` or `DATETIME2` column now always gets the date 1900-01-01. With staging it got the date of the run. **Load a table again if you need the fractions:** rows already there are not changed. **Check merges that use a time of day with a fraction as a key:** they don't find the rows stored without it, and add them again. The Database destination now refuses such a key when its column is too short, such as `TIME(0)`, as it already did for dates.
- **Empty text became NULL in PostgreSQL** with Copy Data with staging and with Merge in the Warehouse destination, and a column that does not allow NULL stopped the load. Empty text now stays empty text in a text column. In other columns, such as numbers and dates, it is still NULL. **Check filters and reports that look for NULL in such a text column:** new rows can now have empty text there. Rows already loaded are not changed.
- **A date without a time zone got the Flow server's offset in a SQL Server `DATETIMEOFFSET` column**, for example +05:30 on a server in India. This happened with Merge in the Warehouse destination and with Copy Data with staging, and there was no error. It is now stored with +00:00, as the Database destination stores it. **Check tables loaded this way, unless the Flow server's own time zone is UTC (the Docker default).** Rows already there are not changed: load them again. A Merge that uses such a column as a key does not find the old rows, and adds them again.
- **Writing to a PostgreSQL table no longer needs the right to create tables.** On PostgreSQL 15 and newer, the Database destination and Copy Data without staging stopped with "permission denied for schema public" although the table was there. This affected Append, Merge and Apply changes. Flow now looks for the table first and creates it only when it is missing. If the user may not create a missing table, the error names the table and says what to do.

### Removed

- `on_error` in the settings listed for the API destination. The step never read it. To go on after a failed step, use On Error in the Settings tab.
- "List objects" in the S3 Source, which never listed files.
- Write Mode "append" in the S3 Destination, which never added rows. A step saved with it still replaces the file, and now says so in the form and in the server log.

### Added

- **Start a pipeline when a file arrives.** In a pipeline's Schedule dialog,
  "A file arriving" watches a folder on the Flow server, on an SFTP server, on a
  Windows file share, in Amazon S3 (or MinIO), Google Cloud Storage or Azure Blob
  Storage. Each new file
  whose name matches the pattern starts one run, with the file's path in the
  parameter you choose. A file must stop changing for a set time before its run
  starts, so one still being copied is not read half-written. What was seen is
  remembered in the database, so a file never starts two runs, across restarts
  and servers; a file replaced by a new version starts its own. Files already in
  the folder are left alone unless you ask for them. Runs go one at a time, oldest
  file first. "Check the folder now" shows what the trigger would see before you
  save.

- **Run a pipeline after another one.** "Another pipeline finishing" starts it
  when another pipeline succeeds, fails, or finishes either way. Runs started by
  a schedule, a file, another pipeline or another application count; runs started
  by hand do not. A loop is refused when it is saved, naming the pipelines in it,
  and again at run time.

- **Signed calls to published endpoints.** An endpoint can require each call to
  be signed with a secret Flow makes, shows once and keeps encrypted, in the open
  Standard Webhooks format (`webhook-id`, `webhook-timestamp`,
  `webhook-signature`). A changed call, a message already received, or one more
  than 5 minutes old is refused. Works with or without an API key, and the
  Triggers page writes the signing command for a terminal or PowerShell.

  All three only ever run a published pipeline, at its published version, and
  follow its overlap setting and run time limit. See
  `docs/user-guides/pipelines.md` (Scheduling and triggers) and `docs/api.md`.

- **Windows file shares.** A new connection, **Windows File Share (SMB)**, reads
  and writes `\\server\share` files with a saved sign-in (domain, user name,
  password), the same whether Flow runs on Windows, Linux or Docker. Pick it in a
  Source or Destination and the File step does the rest, so every format it reads
  works on a share, including fixed-width text, COBOL copybook records, EBCDIC and
  PGP-encrypted files; `*` and `?` in a file name read every matching file. A file
  is written under a temporary name and renamed once complete, so a program
  watching the folder never picks up half of it. Test connection signs in and
  lists the folder. A file landing on a share can start a pipeline: choose "A
  file arriving" and "A Windows file share" in the Schedule dialog, and each new
  file starts one run with its full `\\server\share\...` path, which the File
  step reads with the same connection. A file that the program writing it still
  has open waits until it is closed. The client, `smbprotocol` (MIT, with
  `pyspnego` and on Windows `sspilib`), now ships with Flow, and the connector
  count is 67. See `docs/user-guides/mainframe-and-legacy-files.md`.

- **Kafka with a company's own certificate authority and client certificates.** A
  Kafka connection that uses `SSL` or `SASL_SSL` now takes a CA certificate, so
  Flow can reach brokers whose certificates the company signs itself, and a client
  certificate with its private key (and the key's password, if it is locked) for
  brokers that ask each client for one. They are pasted as text, so there is no
  file to copy to the Flow server, and they reach both Kafka client libraries in
  the Kafka Source, the Kafka Sink, Test connection and topic browsing. A
  certificate that cannot be read, a wrong key password or a key that does not
  belong to its certificate is named before Kafka is contacted. The private key and
  its password are kept encrypted, never sent back to the browser and never
  repeated in a message or a log line. Until now `SSL` trusted only the
  certificates the computer trusts, and no client certificate could be given. See
  `docs/nodes-and-canvas-reference.md` (Kafka Source).

- **Reports you design and schedule.** Insights > Reports used to offer one fixed
  document. Now you choose the sections (runs, failures, successes, usage, storage,
  AI use, environment, new builds, schedules, alerts, or a table you design), narrow
  them to the period, projects and pipelines you care about, and save the report.
  A saved report can be sent daily, weekly or monthly by email, Slack, Teams or
  webhook, using the existing scheduler and notification settings. Each report keeps
  a history of what went out, to whom, and why anything failed. The fixed inventory
  document stays, as a starting point on the same page. See
  `docs/user-guides/reports.md`.

- **The Bin for deleted pipelines.** Deleting a pipeline now moves it to the Bin
  tab on the Pipelines page instead of removing it. It keeps its saved versions
  and stays for 30 days (`REVOLUZEN_FLOW_BIN_RETENTION_DAYS`; `0` means never
  removed automatically), then a daily job removes it for good. The Bin lives on
  the server, so everyone in the workspace sees the same list, and the tab reads
  it again each time it is opened: a pipeline someone else deleted or restored in
  the meantime shows without reloading the page.

  **Restore** brings a pipeline back as a draft, never published, with its
  schedules back but paused. A name taken in the meantime gets a "(2)" suffix, and
  a project or folder that is gone is replaced by Default or the project root; the
  toast says which. **Delete forever** removes one at once, and admins can
  **Empty Bin**. Deleting, restoring and removing need the Developer role, and
  emptying needs Admin. Deleting a folder together with its pipelines goes to the
  Bin too.

  The API gains `GET /api/workflows/bin`, `POST /api/workflows/bin/{id}/restore`,
  `DELETE /api/workflows/bin/{id}` and `DELETE /api/workflows/bin`.
  `DELETE /api/workflows/{id}` now answers `{"deleted": true, "binned": true, ...}`,
  and `?permanent=true` skips the Bin for scripts that must leave no copy (the app
  has no button for it). Delete, restore and purge are recorded in the audit log.
  A CDC pipeline gets new replication slots on restore and does not replay changes
  made to its source while it was in the Bin.

- **Triggers page.** Workflows → Triggers lets another application start a
  pipeline and pass it values: endpoints, API keys, and a ready-to-use command.
  The runs appear on Executions with the trigger API, and the inventory report
  lists endpoints and masked keys.

- **Credential expiry warnings.** Give a credential an expiry date and
  administrators are warned on the bell and by email a week ahead, a day ahead
  and when it expires. Settings → Notifications → Credential expiry warnings
  turns them off.

- **Saved credentials fill a connection's fields.** Pick one under Saved
  credential and the fields it holds fill themselves. A SaaS Connector step takes
  a saved credential too.

- **The Copilot asks before drafting.** It asks where the data comes from and
  where it goes, from the workspace's real connections, files and tables, and a
  missing connection can be created in the chat.

- **`inspect_step_columns` Copilot tool.** Lists the columns a step receives, as
  names and types only, so the agent can fix a renamed column instead of
  guessing from an error message. It refuses if an upstream step could have a
  side effect. The agent also gets guidance on repairing pipelines: draft instead
  of describing, never guess a column, and leave a failing check in place.

- **Chained pipeline drafts.** `modify_pipeline_step` takes a `draft_id` to build
  on an earlier edit, so a fix can span several steps. The editor now tells the
  agent every step's id, which it needs to edit more than the selected step.

- **Repair evaluation for the Copilot.** `python -m revoluzen_flow.eval.repair`
  runs broken pipelines through the real agent loop, then runs each draft on the
  real engine against held-out data and answers computed in plain Python. It
  scores repairs, whether failing checks were left alone, honest refusals and
  false claims. CI gates the scripted ideal assistant at 100% and replays
  recorded models. See `docs/repair-evaluation.md`.

- **The Copilot refuses to guess when repairing a pipeline.** An edit that
  picks between columns, invents a replacement for one that is gone, or points a
  source at something nobody named is refused until the person says which one.
  Edits in one request now build on each other, a repair gets ten steps and must
  end with an answer, and a refusal reaches the model whole. A draft test now
  fails on a value that only breaks when rows are read.

- **The Copilot repairs from column names and types only.** It cannot see row
  values, and an edit that writes a label, number or date nobody gave is refused.
  A draft test's verdict is now `runs` rather than `passed`, and `output_checked`
  says whether anything looked at the output.

- **More than one instance is now safe to run.** Two additions, together:

  `REVOLUZEN_FLOW_ENABLE_SCHEDULER=0` makes a node API-only — it serves
  requests without running the scheduler loop. Defaults on, so a single-node
  install is unchanged.

  `scheduling/lease.py` holds a durable single-row lease in the metadata
  database; only the holder fires schedules. Acquire and renew are one
  conditional `UPDATE` so two instances cannot both win between a read and a
  write, the TTL is three tick intervals, and the holder renews every tick.
  A clean `stop()` releases the lease so a standby takes over on its next
  tick rather than waiting out the TTL.

  Previously the scheduler tracked in-flight work in process-local dicts and
  started unconditionally on every instance. Those dicts stop one process
  double-running a schedule but say nothing about a second process, so two
  instances behind a load balancer fired **every schedule twice** — silently,
  with both runs looking legitimate. Verified with three instances over ten
  ticks: ten firings, all from one node, where the old behaviour would have
  produced thirty.

  The lease fails closed. An instance that cannot reach the lease row does
  not schedule, because missing a tick is recoverable and already alerted on
  by schedule-miss detection, while a duplicate run can double-charge a
  customer or duplicate rows in their warehouse.

  Supported topology is now N API instances plus whichever one holds the
  lease. A worker pool spanning machines is still not supported — see
  `edition-matrix.md`.

- **Edition gate** — `revoluzen_flow/licensing.py` provides `is_plus()` and
  `require_plus(feature)`, the first runtime enforcement of the Plus-only node
  declarations in `edition-matrix.md`.

  Those declarations previously had nothing behind them: CDC is listed
  Plus-only in the edition matrix, in `ai/session_context.py` and in
  anti-pattern rule 25, but `connectors/cdc.py` registered
  `StepType.CDC_SOURCE` with no licence check and ran on free instances. No
  node-level gate existed anywhere to follow — the `is_plus` checks in the
  codebase were all in AI tools and catalog listings.

  Detection fails closed: any import failure, missing `app_state` or
  partially initialised licence manager reads as free, because an edition
  check that defaults to paid when something breaks is not a check.
  `PlusRequiredError` is its own type so the UI can offer an upgrade path, and
  `engine/failure_class.py` maps it to `USER_INPUT` so the retry policy stops
  — no number of attempts produces a licence.

  The gate runs at **execution**, not registration, so a free instance still
  shows the node and can build a pipeline against it. The catalog stays
  identical across editions and the refusal names the feature when it runs.

  CDC is gated. Vector DB sinks and the JDBC dialect registry were also
  declared Plus-only with no enforcement; rather than add the gate, both
  moved to OSS on 2026-10-23 — see below.

### Changed

- **Two things that were declared but never built are gone.** The schedule type
  `event`, with `event_trigger` and `event_source_id`, never fired; the API no
  longer takes it. A row saved with it is read as the trigger it described
  ("pipeline_completed" becomes "after another pipeline"), switched off, for
  someone to check and turn on. The step type `webhook_trigger` had no
  implementation and left the palette in May; it has left the step types too.
  A saved pipeline that still holds one opens as before, rewritten to an API
  source. Another system starts a pipeline through a published endpoint, which
  can now require signed calls.

- **Vector DB sinks and the JDBC dialect registry are now OSS.** Both were
  listed Plus-only and neither was ever enforced, so the choice was to add a
  gate or drop the claim. Dropped it.

  OSS already ships the entire local RAG stack — Ollama embeddings and a
  SQLite-vec store — so charging to write pipeline output to a vector
  database while embedding freely for our own features was the row a buyer
  attacks first. The JDBC registry is the extensibility mechanism, and
  Postgres, MySQL, MSSQL, SQLite and DuckDB all reach their databases
  without touching it; gating it protected no revenue and only stopped
  someone with an unusual database helping themselves. The *maintained*
  enterprise dialects shipped through it (SAP HANA, Teradata, DB2, Informix)
  stay Enterprise.

- **SSO is designated OSS**, and the matrix now says `planned` rather than
  implying it ships — OIDC/SAML is not implemented in this repository at
  all. Enterprise keeps SCIM provisioning and directory sync. The audit-log
  row is clarified: the record, and the ability to read it, are OSS;
  retention policy, signed export and SIEM formats are Enterprise.

- `edition-matrix.md` gains a **"which side does a new feature go on?"**
  test, so the split is decided by rule rather than case by case. The
  mechanism and the interface are OSS; maintained integrations,
  administration-at-scale and governance over third parties are Enterprise.
  Never gate correctness, and never gate security basics.

- **ELT on warehouses and the lakehouse.** `execute_sql_task` — the node that
  fires SQL at a real connection rather than transforming in-memory — now
  reaches `redshift`, `mssql`/`synapse`, `snowflake`, `bigquery` and
  `databricks`, alongside the existing postgres, mysql/mariadb and sqlite.

  Previously the matrix stopped at Postgres, MySQL and SQLite, so Revoluzen
  Flow could *load into* Snowflake, BigQuery, Redshift and a lake but not
  *transform in* them — the half of ELT that people mean by the word. The
  dialect matrix is deliberately one function shared by Execute SQL and the
  Lookup activity, so all of these arrived in one place.

  This completes a Medallion pipeline end to end: land bronze as Parquet with
  `adls_gen2_sink` or `s3_sink` (both emit `FORMAT PARQUET`, and parquet is
  the default), build silver and gold with SQL running on Databricks or the
  warehouse itself, then serve to SQL Server via `db_sink`, which routes
  through the bulk loader. The intermediate layers never travel back through
  the engine.

  Drivers stay optional extras — `pip install revoluzen-flow[databricks]` and
  friends — and a missing one now reports the install command rather than an
  ImportError naming an unfamiliar module. Redshift needs no new dependency;
  it is Postgres wire-compatible and uses psycopg2, differing only in its
  default port.

### Security

Fixes from an internal penetration test. Upgrade before exposing an instance
to anyone but yourself.

- **Roles are enforced on every route that runs or authors a pipeline.**
  Running, replaying, testing and previewing pipelines, editing or testing
  connections, uploads, imports, deployments and backfills now need the
  developer role or above; approving needs an admin, and the approver is the
  signed-in user, never a name sent with the request.
- **Pipeline SQL can no longer reach the instance's own secrets.** In server
  mode, DuckDB runs with an allowlist: the data folder's working folders and
  the files a pipeline names. The master key, the app database, backups and
  the config folder are never on it. `REVOLUZEN_FLOW_SQL_SANDBOX=1|0` forces it
  on or off. A SQL Transform must be a single statement.
- **Secrets stay masked.** The notification settings (SMTP password, webhook
  URLs) need an admin and never return secrets; secret variables are masked in
  every response.
- **Anonymous access is closed in server mode** for notifications, run
  history and system information, and the Docker image and compose file now
  start in server mode. A local-mode instance refuses requests that arrive
  over the network, however it was started.
- **The first account on a server needs a one-time setup token**, printed in
  the log at startup and saved as `SETUP_TOKEN.txt`.
- **Password-reset links** use `REVOLUZEN_FLOW_PUBLIC_URL` only, never the
  request's own headers.
- **Cross-site requests** with an opaque (`null`) origin are refused on a
  local install, and connection tests no longer block the server.
- Workspace admins stay in their own workspaces, admins cannot grant a role
  above their own, comments are tied to their author and workspace, and
  `/register` no longer reveals which emails have accounts.

### Fixed

- **A Kafka Source read the same messages on every run.** Both Kafka readers
  turned off Kafka's own position saving and never kept a position themselves,
  so each run started again at the oldest message the topic still held, and an
  append destination filled with copies. Each run now carries on after the last
  message the previous successful run read. Flow keeps that position for each
  pipeline step and saves it only when the whole run succeeds, so the messages of
  a failed run are read again rather than lost: after a failure a message can
  arrive twice, but none is skipped. Sample runs and Test Node leave the position
  alone. The step no longer joins a consumer group, so two pipelines reading one
  topic each get every message. A run also uses the brokers saved in the Kafka
  connection (it ignored them and went to `localhost:9092` unless the step named
  other servers), stops once it has caught up instead of waiting out its timeout,
  and stops with a plain message when the topic does not exist or Kafka cannot be
  reached, where it used to succeed with no rows. See
  `docs/nodes-and-canvas-reference.md` (Kafka Source).

- **Kafka steps never signed in, so a secured cluster could not be used.** A Kafka
  connection's security protocol, SASL mechanism, username and password reached no
  Kafka client: the Kafka Source, the Kafka Sink, Test connection and topic
  browsing all connected without signing in. They now sign in with `PLAIN`,
  `SCRAM-SHA-256` or `SCRAM-SHA-512` over `SASL_PLAINTEXT` or `SASL_SSL`, with
  either Kafka client library, and a refused sign-in stops the run with what Kafka
  said. The password never appears in a message or a log line. The Kafka Sink also
  read only the older `bootstrap_servers` key, so with a saved connection it wrote
  to `localhost:9092`; it now uses the connection's brokers. It also finished as if
  every message had gone even when Kafka took none; it now checks each message and
  stops the run, saying how many were not written. Topic browsing now works with
  the confluent-kafka add-on too.

- **The Kafka forms offered settings that runs ignored.** The Kafka Source's
  Operation, Auto Offset Reset, Partition, Starting Offset and Value Deserializer,
  and the Kafka Sink's Value Serializer and Compression, did nothing. The Source
  now has "First run starts at": the oldest message Kafka keeps, or only new
  messages. A step saved with Operation "consume from latest" keeps that choice.
  The Sink's Compression now reaches Kafka. The other settings are gone, with the
  steps' own broker and sign-in fields: a Kafka step uses a saved Kafka
  connection, as every network step has since May. The Source form also shows the
  step's saved read position with a Reset button, shows the defaults a run uses
  (100 messages, not 1,000; a Sink batch of 500, not 16,384), and has a Timeout
  field. Consumer Group is now optional.

- **Cron schedules that name a weekday ran a day late.** The scheduler counted
  days from Monday, while the schedule dialog, the descriptions and the docs all
  use standard cron, where 1 is Monday. A schedule set for Monday ran on Tuesday,
  and `0 9 * * 1-5` ran Tuesday to Saturday. Now 0 and 7 are Sunday and 1 is
  Monday. **Any such schedule moves one day earlier, to the day it has always
  shown.** Hourly, daily, every-N-minutes and `weekly`-type schedules are not
  affected.

- **A cron deployment could run twice in one minute.** The check for "already
  ran" looked for a gap of under 30 seconds, and the next tick comes just over
  30 seconds later. A cron schedule or deployment now fires once in a matching
  minute, and a long run that ends inside the next matching minute no longer
  costs that minute its run.

- **The NATS event bus never worked against a real server.** With
  `REVOLUZEN_FLOW_EVENT_BUS=nats`, creating the JetStream stream failed with
  "invalid JSON": the stream's retention age was converted to nanoseconds
  twice and overflowed. And every durable event was published a second time
  over core NATS "for live fan-out", which the stream also captured, so each
  event took two sequence numbers and a replay returned everything twice.
  One publish now, and the age is passed in seconds as the client expects.
  Found by running the end-to-end test against a server in CI for the first
  time.

- **A folder that held pipelines could not be deleted.** The confirm said its
  pipelines would be "permanently deleted", but the screen sent no mode and the
  server will not guess what to do with them (409), so the user only saw a failure.
  The screen now asks the server what is inside, says how many pipelines will be
  moved to the Bin and how to get them back (they return to the project's top
  level, since the folder is gone), and sends `force`. An empty folder deletes as
  before.

- **Creating a pipeline in a folder never checked the folder.** The check passed
  an argument the folder store does not take, and its error was swallowed, so a
  pipeline could be created in a folder that does not exist or belongs to another
  project. It now answers 404 (400 for another project's folder).

- **Anyone signed in could delete a folder and the pipelines in it.** Deleting a
  pipeline takes the Developer role, but `DELETE /api/folders/{id}?force=true` only
  asked for a signed-in user, so an analyst or viewer could send every pipeline in
  a folder to the Bin (before the Bin, delete them). It takes the Developer role
  now. Creating and renaming folders, and moving pipelines between them, still ask
  only for a signed-in user.

- **A "+ Sub-folder" button that always failed.** Every folder row on the Projects
  page offered it, but folders are one level deep and the server has always refused
  a parent folder ("Sub-folders are not supported"), so it only produced an error.
  The button is gone. "+ Folder" on a project is unchanged, and a folder nested in
  older data is still shown.

- **Deleting a folder could send published pipelines to the Bin.** The row menu
  offers Delete only for a draft, failed or archived pipeline, because a published
  one has to be revoked first, but deleting the folder around it never looked at
  status. A folder with a published pipeline in it now refuses to be deleted: the
  screen names the pipelines to revoke before it asks anything, and
  `DELETE /api/folders/{id}?force=true` answers 409 (`published_pipelines_in_folder`)
  without deleting the drafts either. `move_to_root=true`, which keeps the
  pipelines, is not affected.

- **The Copilot could return another pipeline's draft.** The idempotency key
  ignored which pipeline was open, so the same edit on a second pipeline returned
  the first pipeline's draft for 24 hours. The key now covers the workspace,
  environment and selection, and draft tools are never served from the cache.

- **The write-tool dry-run gate never unlocked.** It forced dry runs until a user
  had 3 successes but counted only live ones. Forced dry runs now count, their
  stub results are no longer cached, and draft-only tools skip the gate for named
  users, because a dry run only replaced a useful draft with a stub.

- **Local models could not edit a failing pipeline.** A request mentioning a
  failure filled the eight-tool cap, leaving out the edit tool. The editor's
  repair tools now always keep their slots.

- **Execute SQL on MySQL silently discarded writes.** `pymysql` connects with
  `autocommit=False` and the branch never committed, so an `INSERT` or
  `UPDATE` was rolled back when the connection closed — while the cursor
  still reported a rowcount and the node still reported success. A write that
  is lost this way is indistinguishable from one that worked. Commit
  semantics are now pinned per driver and covered by tests, because they
  genuinely differ: psycopg2 commits on context-manager exit, pymysql and
  pyodbc need an explicit commit, Snowflake autocommits, and BigQuery and
  Databricks have no interactive transaction to commit.

- **Six screens said one thing and the product did another.**
  - Projects: a project card now has an edit (pencil) button. The Edit Project
    dialog existed but nothing opened it, so a project's name, description,
    colour and icon could never be changed.
  - Dashboard, Avg duration: it now averages successful runs only, as its note
    says. It used to average every finished run, failed ones included. The
    Executions page's Avg Elapsed card reads the same figure and now says so.
  - Dashboard, Pipeline status: the ring mixed run counts with a pipeline total.
    It is now Run outcome mix and counts runs only; the slices add up to the run
    count in the middle.
  - Dashboard, empty state: a workspace with only hand-started runs read "no
    runs yet". The Run volume chart, the ring and the greeting now count every
    run; the Success rate card stays automated-only.
  - Account: the subtitle no longer promises a list of active sessions.
  - Help: Node Reference lists the 45 nodes in the editor's node panel rather
    than 91 entries, says the panel is on the left, and says Delete Data removes
    rows only. A test holds the list to the palette.

- **Six more screens said one thing and the product did another.**
  - Pipelines: the Bin tab and its "moved to Bin, auto-removed after 30 days"
    wording described a list kept in one browser while the server deleted the
    pipeline for good. The Bin is now real and on the server (see **The Bin**
    under Added). An archived pipeline also has a **Restore** button now (the
    endpoint existed; no screen called it).
  - Projects: the Archive button's tooltip no longer promises deletion after 30
    days. Nothing deletes an archived project automatically.
  - Delete Data: the settings no longer offer a "files" target, which was never
    implemented and failed when the pipeline ran. A step saved with it still fails,
    and its settings offer "Switch to deleting rows". File cleanup is the File
    System node.
  - Help: the connector strip counts the 66 connectors you can set up, not the 102
    types the catalog registers, and tallies the certification mix over those 66.
  - The Copilot's first-pipeline answer says the node panel is on the left and that
    a node's settings open on double-click, along the bottom of the editor.
  - Canvas tooltips now exist for Delete Data, File System, Execute SQL, Data
    Profile and SaaS Connector, and the Data Quality tooltip no longer lists a
    "unique" rule the node does not have. `docs/nodes.md` lists the 45 nodes.

- **The built-in templates' Data Quality steps checked nothing.** Eleven steps in
  nine templates used setting names the Data Quality node does not read (`type`,
  `columns`, `check`, `min`, `max`, `on_fail`, `on_failure`), and a rule the node
  cannot read lets every row through. "Drop empty rows" kept the empty rows, steps
  meant to fail the run never failed it, and a range or pattern check only tested
  for a missing value. Every step now uses the node's own rules and On Failure
  modes, and a test runs each one on data with a bad row.
  - The node has no unique-value rule, so the steps that asked for one now check
    what the node can: SharePoint → Managed Table fails the run when an id is
    missing, and Daily sync drops rows with no id. CSV cleanup keeps its
    Deduplicate step, which is what removes duplicate keys.
  - Data quality + dead-letter queue sent rows to a Switch Case step that cannot
    read the settings the template gave it, so the run failed there. Passing rows
    now leave the Data Quality step by its Pass output to the clean table and
    failing rows by its Reject output to the dead-letter table. The description no
    longer promises a failure reason; the node does not record one.
  - Medallion: the Silver step now drops rows that fail its rules. It was set to
    mark them, which let them into Silver and the Gold totals; Bronze still keeps
    every raw row.
  - Inmon 3NF: the two key checks are named for what they do (the key columns are
    filled in) instead of "PK" and "FK", and the description no longer says it
    validates referential integrity.

- **The rest of the built-in templates did not use the settings their steps read.**
  Besides the Data Quality steps, 92 steps in all 27 templates were given setting
  names their node ignores, left out one it requires, or used a step or connector
  the app no longer has. The editor refused to run them ("Missing required field"),
  or a step quietly did something else. Every step now uses its node's own settings,
  and tests hold each one to the node's list of settings and run each template on
  small data with a bad row.
  - First pipeline, the demo that promises real output on a fresh install, stopped
    at its Derived Column step, which wants a list of columns where the template
    gave it a SQL query. It runs now, as do the 19 other steps set up the same way.
  - Managed Table steps (eight templates) used `schema` and `name`, which the node
    does not read, so Run was refused with "Missing required field: table_name".
  - Aggregate, Join and Union steps used `aggregations`, `left_key` / `right_key`
    and `distinct` where the nodes read `functions`, `join_key` and `mode`, so a Join
    stopped with "at least one join key is required". Two Aggregate steps grouped by
    an expression, which the node reads as a column name; the day (DB →
    Warehouse) and the month (Medallion) are now worked out in an earlier step.
  - Database destinations asked for `upsert` with `key_columns`; the node's mode is
    merge, on `merge_on`. Incremental database sources wrote `:last_run`, which
    nothing fills in; they now use the source's incremental setting (a sync mode and
    a watermark column). REST steps set `method`, `auth_type`, a pagination object
    and a URL, none of which the node reads from a template; they now set the path
    to add to the saved connection and the node's own cursor settings, and an
    incremental REST step carries its cursor in the path. Oracle Fusion → Managed
    Table named a connector that does not exist (Oracle Fusion is a kind of saved
    connection, used with the REST source), and SharePoint → Managed Table now uses
    the SharePoint source.
  - Fan-out by region and AI classify + conditional route used the retired Switch
    Case step; they use Switch now, one branch per case. AI classify had no labels
    with example phrases, which the Semantic Router needs, and its description now
    says that the built-in hash provider is a demo (it only matches an example
    phrase word for word) and a real embedding provider should be chosen. Its Spam
    archive wrote a CSV that every run overwrote; it is a Managed Table in append
    mode.
  - Medallion, Kimball, Data Vault and One Big Table wrote to a Warehouse
    destination, which needs a database connection that a Parquet path cannot give.
    They write to Managed Tables now, so they run with nothing to pick: Bronze and
    the facts append, Silver and the Data Vault tables merge by key, the rest
    replace. Medallion gained an "Add month" step for its Gold roll-up.
  - A webhook cannot hand a pipeline rows: the request body becomes the pipeline's
    parameters. Webhook → Flatten → Managed Table and Webhook → enrich → DB
    started from a Source and a trigger node that do not exist. They now declare an
    `event_id` parameter and fetch that event from the sender's API; the enrich
    template reads its users from a second Source, which makes five nodes. Templates
    can declare parameters.
  - Pipeline failure → Slack alert had a SQL step with nothing feeding it; it now
    reads the latest runs from the Executions API. Scheduled alert tested a
    `row_count` column that does not exist; it now tests each job's failure count.
    Slack messages use `{column}`; `{{column}}` came out with stray braces.
  - Smaller: `has_header` is `header` on eight CSV sources; Lookup's Return Columns
    is a list; Dedupe by ID keeps the newest row; Trim whitespace names columns the
    sample orders.csv has; CSV cleanup no longer promises a trim step; the Data Vault
    Dedupe steps set an Order By; the editor's own Aggregation starter asked for
    `aggregations` where Aggregate reads `functions`; the Oracle BIP → SQL Server
    scaffold's Data Quality step uses the node's rules.
  - The pipeline check no longer warns that a Switch adds `_split_output` to a
    destination when its rows leave by one of its named outputs, which strip it.
    Scheduled alert and AI classify say what Slack Notify does: one message per run,
    from the first row that reaches it, sent even when no row does.

- **Incremental database sources read every row on every run.** A source set to
  incremental is meant to save the newest value it read and ask only for rows after
  it the next time. The save looked for its working table under the wrong name,
  failed without a word, and nothing was ever stored, so every scheduled run read and
  loaded the whole table again and "Last cursor" in the source's settings stayed
  empty. The value now comes from the rows the run loaded. It is saved only for a
  run that succeeds and really loads rows: a Sample run, which reads a capped number
  of rows and writes nothing, no longer moves it (once the save worked, it would
  have sent the next real run past rows that were never loaded), and a warning is
  logged when the cursor column is not in the result. A test runs the source twice
  against a SQLite file with the real cursor store.
- **On MySQL and MariaDB, the incremental filter let every row through.** It named the
  cursor column in double quotes, which MySQL reads as text, so even with a saved
  position, or one typed into Manual Cursor Override, a run usually read the whole
  table again. With a text cursor it could also match nothing and miss new rows.
  **Check your data if you read from MySQL or MariaDB in incremental mode:** a
  pipeline that adds rows to its destination (Append) may have loaded the same rows
  more than once. Flow does not remove them: remove them yourself, or empty the
  destination and load the table again. Table mode on MySQL, which stopped with a
  syntax error, now works. MySQL through a generic ODBC connection had the same
  fault: Flow now asks the ODBC driver how the database quotes names. This was not
  tried with a real MySQL ODBC driver.
- **A connection saved as MariaDB** now works in the database steps and Copy Data.
  They refused it as not supported.
- **Security: on MySQL and MariaDB, a cursor value could change the query that runs,**
  if it held a backslash and a quote. The value can come from an outside trigger or
  from the data itself. It is now always read as plain text.
- **Security: a value in an Execute SQL `{column}` placeholder could change the statement**
  on MySQL, MariaDB, Snowflake, BigQuery, Redshift and Databricks, if it held a backslash and a quote (on MySQL,
  BigQuery and Databricks also a double quote). Values now follow the rules of the connected database. **Check steps
  that double the backslashes themselves:** Flow now does it, so remove that.
- **Security: an Execute SQL placeholder without quotes around it is now checked.** It takes a number, a list of
  numbers, true, false or null, and a plain name where a table or column name belongs, as in `DELETE FROM {table}`.
  Anything else stops the step with a message. **Check your Execute SQL steps:** put quotes around a placeholder that
  holds text or a date, as in `'{name}'`. A placeholder can no longer hold a piece of SQL. An empty value without
  quotes is now sent as NULL.
- **The editor refused to run a pipeline whose database source used a SQL query.**
  Once a saved connection was picked, the pipeline check asked every database source
  for a table ("Missing required field: table"), even in the default SQL Query mode
  and with the query filled in, so Run stayed blocked however the source was set up.
  The check read a setting that no panel writes any more. It now follows the source's
  Mode, as the node does: a query source needs its query, a table source its table, a
  stored-procedure source its procedure, and a database or warehouse destination its
  table. Every database template can be run from the editor once its connection is
  picked, and a test loads each of the 27 templates, picks their connections and Slack
  webhook the way a user does, and expects no error.
- **Data Quality: three fixes in the node and its settings.**
  - A row a check could not answer passed when the step was set to fail the run. A
    missing amount under "between", "greater than", "equals" or "matches a pattern"
    gives no answer. The node dropped such a row or sent it to Reject, but in Fail
    mode it counted the row as good, so the run went through, and in Tag mode it left
    the mark empty. Every mode now treats the row as failed: Fail stops the run, Tag
    marks it false, and Split keeps it with the failures.
  - The settings could not set up a "between", "in" or "not in" check. They had one
    text box that saved what you typed as plain text, so "10,100" or "a,b" matched
    nothing and every row was dropped. "Between" now has a low and a high box, "in"
    and "not in" take a comma-separated list, and a number you type is saved as a
    number (a column known to hold text keeps it as text). A check that was saved the
    old way shows a note asking you to type it again.
  - The pipeline check warned that any Data Quality step before a destination
    "injects internal metadata columns". Only Tag mode (`__dq_passed`), the quality
    score option (`__dq_score`) and Reject mode, when the rows do not leave by its
    Pass or Reject output, add columns. The warning now appears only then and names
    the columns.

- **A Data Quality rule the step could not use let every row through, silently.**
  A rule with no column, a check the step does not have, or a value it cannot read
  (a "between" without both limits, an empty "in" list, a pattern that is not text,
  a length that is not a whole number) was treated as true for every row. The step
  now stops the run before it checks any row, and the error names each rule by its
  number, its column and what it needs. A pipeline saved from the old templates,
  whose checks used setting names the step never read, now stops with "no column
  chosen" instead of passing every row. The editor says the same before Run: the
  pipeline check lists such a rule as an error, and a low limit above the high one
  as a warning.

- **The editor now warns about Data Quality settings the step ignores.** A rule is
  read as a column, a check and a value, and nothing else; the step reads only
  its rules, On Failure, pass-rate threshold, score and profiling settings. The old
  templates wrote more than that, and the step ignored it without a word: a rule
  written as `check: between` with `min` and `max` ran as a plain "not empty", and
  an `on_failure` setting left the step dropping rows instead of failing the run.
  The pipeline check now lists each such key as a warning, saying what the rule or
  step does as written. In the step's settings the same keys show under the rule
  (or under On Failure) with a Remove button.

### Changed

- `GET /api/connectors/cert-matrix` no longer returns the `by_tier` or
  `production_total` aggregates. Certification is reported per connector:
  each row carries `tier` and `cat_green`, and an attested connector also
  carries `attested_at` and `attested_checks`.

  A connector reaches an attested tier only once real vendor responses have
  been recorded for it, so an unattested connector means "no fixtures
  recorded yet" — not "this connector failed". An aggregate renders those
  two states identically, and the reading that wins is the wrong one.
  Callers that want a count can tally `rows` and own the framing.

- The Trust page drops the attestation totals and gains an **Attested**
  column on the per-connector matrix, showing the date a connector's
  acceptance suite last replayed green. Connectors without one show an
  em-dash rather than a zero or a "not verified" badge.

### Added

- **Source Watch** — daily detection that a connector's upstream API changed,
  in `backend/revoluzen_flow/connectors/source_watch.py` and
  `.github/workflows/source-watch.yml`.

  Nothing previously could notice this. The acceptance suite replays recorded
  cassettes, which proves our parsing against *the responses we recorded* and
  by construction never contacts the vendor; the live-smoke allow-list is
  empty. So the first party to learn that a connector had broken was whoever
  it broke for.

  Four signals, none of which needs a vendor account:
  - the vendor advertises a newer API version than a connector is pinned to
  - an endpoint one of our streams reads is gone from the vendor's own spec
  - the vendor's published spec or changelog moved at all
  - RFC 8594 `Deprecation` / `Sunset` headers, harvested passively from
    responses the product already received — no extra request, and it covers a
    customer's own internal APIs too

  Connectors opt in with a `source_watch` block in their runtime manifest
  (`docs/connector-authoring.md`). Eight ship with one — Asana, GitHub,
  Intercom, Mailchimp, PagerDuty, Slack, Stripe and Twilio — each verified
  against the vendor's live spec before being added. A connector without a
  block is reported as `unwatched` rather than healthy. Read the state at
  `GET /api/connectors/source-watch`, which makes no outbound call of its own.

  Version severity reflects what the evidence supports: `critical` only when
  the vendor no longer lists the version a connector pins, `warn` when a newer
  version exists but ours is still supported, `info` when we pin the newest.
  A probe narrowed to a single value cannot establish support at all, so it is
  capped at `warn`. GitHub currently reports `warn` — 2026-03-10 has shipped
  and 2022-11-28 remains supported.

  Spec comparison reconciles base prefixes from either side, since Swagger 2
  puts them in `basePath` (Slack `/api`, Mailchimp `/3.0`) while OpenAPI 3
  puts them in `servers[].url` (Stripe `/`, Twilio none). JSON and YAML specs
  are both read; an unparseable one degrades to fingerprint-only rather than
  asserting that endpoints vanished.

- `.github/workflows/connector-attest.yml` re-runs the connector acceptance
  suite twice weekly and on manifest or fixture changes. A green CAT result
  older than 14 days stops counting, so without this every attested
  connector silently decayed back to Beta.

## [1.0.1] — 2026-10-18

First release published as **Revoluzen Flow**, by Revoluzen Private Limited.

The engine, connectors and UI are unchanged from the 1.0.x line; this release
renames the project and its published artifacts.

### Changed

- Distribution is now `revoluzen-flow` on PyPI. The CLI entry point is
  `revoluzen` (alias `rz`); `python -m revoluzen_flow` works as well.
- Python package is `revoluzen_flow`.
- Environment variables use the `REVOLUZEN_FLOW_` prefix, and the config
  directory is `.revoluzen-flow`.
- Docker image is `revoluzen/flow`; the Compose service is `flow` and the
  data volume is `revoluzen_flow_data`.
- OpenLineage events are emitted with the `revoluzen-flow` namespace and a
  producer URI pointing at this repository.

### Added

- `scripts/check_repo_coordinates.py`, run by the `architecture-invariants`
  CI job. It fails the build when a self-referential GitHub slug disagrees
  with `backend/revoluzen_flow/app_meta.py`, or when documentation tells a
  reader to `cd` into a directory that `git clone` does not create.

### Notes for existing installs

**This is a clean break. There is no migration path, and none is planned.**

The rename is total — nothing keeps the old spelling. In particular, these
carry stored or externally-observed state, and all of them changed:

- **Workflow node type** `fpulseNode` → `revoluzenFlowNode`. Recorded inside
  every saved workflow, so pipelines saved by an earlier release will not
  load.
- **Database file** `fpulse.db` → `revoluzen_flow.db` (and
  `fpulse_events.db` → `revoluzen_flow_events.db`). An existing data
  directory will not be found; the instance starts empty.
- **Session cookies** `fpulse_token` / `fpulse_session` / `fpulse_csrf` →
  `revoluzen_flow_*`. Everyone is signed out once.
- **Prometheus metrics** `fpulse_*` → `revoluzen_flow_*`. Existing
  dashboards and alert rules stop matching.
- **Bootstrap account** `admin@fpulse.local` → `admin@revoluzen.local`.
- **CSS classes, DOM data-attributes and custom events** — internal, but
  listed for anyone who has written custom styling against them.

Treat an upgrade as a fresh install.
