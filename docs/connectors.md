# Connectors

A connector lets Flow read from a system, write to it, or both. You choose one
when you create a connection.

The **New Connection** list has 76 connection types. All of them are in the free
edition.

## The list

- **Databases:** PostgreSQL, MySQL, SQL Server, Oracle DB, SQLite, MariaDB,
  CockroachDB, IBM Db2, SAP HANA, Teradata, MongoDB, and any other database that
  has an ODBC driver
- **Warehouses:** Snowflake, BigQuery, Redshift, Databricks, Azure Synapse,
  ClickHouse, Trino, Presto, AWS Athena
- **Search and cache:** Elasticsearch, OpenSearch, Redis
- **Cloud storage:** Amazon S3, Azure Blob, ADLS Gen2, Google Cloud Storage, MinIO
- **Files:** SharePoint, OneDrive, Google Drive, Dropbox, FTP and SFTP, Windows
  file shares, Google Sheets
- **APIs:** REST, GraphQL, OData, Microsoft Graph
- **Streams and queues:** Kafka, RabbitMQ, Apache Pulsar, Azure Event Hubs, Amazon
  Kinesis, Amazon SQS, Google Pub/Sub, NATS JetStream, MQTT
- **Business applications:** Salesforce, Dynamics 365, SAP S/4HANA, SAP
  SuccessFactors, ServiceNow, Jira, Workday, HubSpot, Zendesk, NetSuite, Oracle
  Fusion Cloud, Oracle BI Publisher, GitHub, Stripe, Notion, Asana
- **Messages:** SMTP email, SendGrid, Slack, Twilio
- **Vector databases:** Pinecone, Weaviate, Qdrant, Chroma, pgvector

Is your system not here? You can [build your own connector](extend/build-a-connector.md)
or [ask us for it](https://github.com/revoluzen-io/revoluzen-flow/issues/new/choose).

## What the Beta label means

A connector without a label is one we use and test regularly. **Beta** means it
works, but expect some of these limits:

- It may not read every page of a very large result.
- It writes with ordinary inserts, not a fast bulk load.
- It logs a change in the columns, but does not stop the run.
- It has fewer automated tests.

Try a Beta connector on a small amount of data before you put it on a schedule.
Flow shows you this list the first time you choose one.

## Limits worth knowing

- **IBM Db2, SAP HANA, Teradata and ODBC databases** can be read, but not written.
- **Trino and Presto** can be browsed, but a pipeline cannot read from them yet.
- **Not ready yet, so not in the list:** Cassandra, Couchbase, DynamoDB, Cosmos DB,
  Neo4j, Firebase, Shopify, Datadog, PagerDuty and Splunk.
- **Airbyte:** this type lists the sources and connections of an Airbyte server you
  already have. It does not run Airbyte syncs, and it does not include Airbyte's
  connectors.

## Drivers

Most drivers come with Flow. Some connectors need one more:

| Connector | What to add |
|---|---|
| SQL Server, Azure SQL, Azure Synapse | Microsoft's ODBC driver on the computer |
| Db2, SAP HANA, Teradata, Trino, Presto, Kafka, Event Hubs, MQTT, RabbitMQ, NATS, Pulsar | An add-on, from **Settings → Add-ons** |

[Database drivers](install/database-drivers.md) has the steps for each one.

## ODBC database

This reads any database that has an ODBC driver on the computer that runs Flow.
Name the driver, add the settings it needs, and enter a user name and password.
See [the setup steps](install/database-drivers.md#odbc-database-any-database-with-an-odbc-driver).

## Windows file shares (SMB)

This reads and writes files on `\\server\share` with a saved sign-in. It works when
Flow runs on Windows, Linux or Docker. A new file on the share can also start a
pipeline. See [Mainframe and older files](user-guides/mainframe-and-legacy-files.md).

## SaaS connectors and their grades

The **SaaS Connector** step uses a separate set of ready-made connectors. Each one
is a small file that describes an API. Flow grades them, and you can see the
grades on the **Trust** page or at `GET /api/connectors/cert-matrix`.

| Grade | What it means | How many today |
|---|---|---|
| Verified | Passes our acceptance tests against recorded replies from the real API | 2: GitHub, Elasticsearch |
| Beta | The file is complete and it runs in our general tests | 18 |
| Experimental | It loads, but something is missing, such as reading more than one page | 7: HubSpot, Jira, Notion, Redis, Salesforce, Slack, Stripe |

There is also a **Production** grade, for connectors we test against a live account
on a schedule. No connector has it yet. Ten more connectors are switched off.

These grades are only for the SaaS Connector step. They say nothing about the 76
connection types above.

## Read next

- [Connections](user-guides/connections.md): create, test and share a connection
- [PostgreSQL](connectors/postgres.md) and [SQL Server](connectors/sqlserver.md) in
  detail
- [Streams, queues and change data capture](user-guides/streaming-and-change-data-capture.md)
- [Avoid sending things twice](idempotency.md)
