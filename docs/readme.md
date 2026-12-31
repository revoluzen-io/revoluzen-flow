# Revoluzen Flow documentation

New here? [Install Flow](install/readme.md), then follow the
[Quickstart](quickstart.md) to run your first pipeline. The
[User guide](user-guide.md) explains everything after that, in order.

## Start

- [Install and run](install/readme.md): Install with pip, Docker or from source, and keep Flow running
- [Quickstart](quickstart.md): Run a first pipeline in 5 minutes
- [User guide](user-guide.md): Learn Flow from the first connection to scheduled pipelines
- [Install troubleshooting](install/troubleshooting.md): Fix an install that failed
- [Questions and answers](faq.md): Find short answers

## Build pipelines

- [Pipelines](user-guides/pipelines.md): Build, test, publish, schedule and backfill
- [Projects](user-guides/projects.md): Group pipelines
- [Steps](nodes.md): See every step on the canvas and what it does
- [Step settings](NODE_REFERENCE.md): Look up every setting of every step
- [Triggers](user-guides/external-triggers.md): Let another application start a pipeline
- [Storage](storage.md): Work with files and managed tables
- [Reports](user-guides/reports.md): Design reports and send them on a schedule

## Connect your data

- [Connections](user-guides/connections.md): Create and test a connection
- [Connectors](connectors.md): See which systems Flow connects to, and how ready each one is
- [Database drivers](install/database-drivers.md): Add a driver for SQL Server, Oracle, Db2 and others
- [Streams and change data capture](user-guides/streaming-and-change-data-capture.md): Read Kafka, queues and database changes
- [Mainframe and older files](user-guides/mainframe-and-legacy-files.md): Read fixed-width and mainframe files

## Run it safely

- [Reliability](RELIABILITY.md): See what happens when a run fails, and check it yourself
- [Idempotency](idempotency.md): Stop rows from being sent twice
- [Deployment](deployment.md): Upgrade, back up and restore
- [Run as a service](run-as-service.md): Keep Flow running after a restart
- [Scaling](scaling.md): Tune Flow for more data
- [Security hardening](install/security-hardening.md): Decide who can reach your server
- [Steward](steward/overview.md): Get warnings about changed columns, odd row counts and failing connections

## Use AI

AI is optional. Every feature works without it.

- [Flow Assistant](ai.md): Set up a local or cloud model
- [Supported models](supported-models.md): Choose a model
- [Connect an AI assistant (MCP)](mcp.md): Let Claude Code, Cursor or another assistant read your runs
- [What AI can and cannot see](ai-boundary-contract.md): Check what leaves your computer

## Extend Flow

- [Build a connector](extend/build-a-connector.md): Connect a system that is not on the list
- [Build a step](extend/build-a-node.md): Add your own step to the canvas
- [API](api.md): Control Flow from your own code
- [Architecture](architecture.md): Understand how Flow works inside
- [Developer guide](dev-guide.md): Change the code
- [Testing](testing.md): Run the tests and add new ones

## Decide if Flow fits

- [What is in this edition](editions.md): See what the free edition includes
- [Questions from buyers](customer-faq.md): Check memory use, data handling and compliance
- [Trust](trust.md): See how Flow treats your data and AI
- [Flow and Talend](vs-talend.md): Compare them
- [Flow and Airbyte](vs-airbyte.md): Compare them
- [Changelog](https://github.com/revoluzen-io/revoluzen-flow/blob/main/CHANGELOG.md): See what changed in each version

## Project notes

The folders `design`, `roadmap`, `releases`, `sop` and `benchmarks` hold working
notes from the people who build Flow. You do not need them to use it. The
`product_facts` folder is what Flow Assistant reads to answer questions.

## Get help

- Questions and ideas: [Discussions](https://github.com/revoluzen-io/revoluzen-flow/discussions)
- Something is broken: [open an issue](https://github.com/revoluzen-io/revoluzen-flow/issues)
- Security problems: do not open a public issue. Follow the
  [security policy](https://github.com/revoluzen-io/revoluzen-flow/blob/main/SECURITY.md).
