# Screens

A tour of Revoluzen Flow. To try it yourself, see [Install and run](install/readme.md).

## Build a pipeline

Place steps on the canvas, connect them and run. The published version keeps running while you change a draft.

<img src="assets/screenshot-editor.png" alt="The Revoluzen Flow canvas: a nine-node pipeline, Revenue by Region, open as a draft of a published pipeline, taking orders through a data-quality check and a filter, and customers through a dedupe, into a join, then a derived revenue column and an aggregation by region into a managed table" width="100%">

## Find your pipelines

See the status, schedule, alerts and last run of every pipeline. Choose a project to see only its pipelines.

<img src="assets/screenshot-pipelines.png" alt="The Pipelines page with the projects panel on the left and the Supply Chain project selected and opened to its two folders, Partner feeds and Stock; on the right its owner and eight pipelines, published and draft, with schedules every ten minutes, hourly, daily and one that starts when a new file arrives, two with an alert, and the managed tables each one writes" width="100%">

## Connect your data

Databases, warehouses, file stores, streams and web APIs are in one list. Each shows the result of its last test.

<img src="assets/screenshot-connections.png" alt="The Connections page listing seven connections — three REST APIs, a partner FTP server, a Windows file share, a Kafka stream and a SQLite database — with scope, the pipelines using each, a description and the last test: four passing, one failing and two untested" width="100%">

## Follow every run

See each run with its steps, start time and duration, and what started it.

<img src="assets/screenshot-executions.png" alt="The Executions page filtered to one pipeline over the last 24 hours: eight Store Footfall runs, seven successful and one error with one of its three steps failed, started by the schedule or a pre-publish test, each with environment, start time, elapsed time and step count" width="100%">

## Open one run

See the rows in and out of each step, the time it took, and its memory and CPU use. Click a step to read and export its rows.

<img src="assets/screenshot-execution-detail.png" alt="An execution summary for Stock Value by Warehouse showing six passed steps — two sources joined, a derived stock value, an aggregate by warehouse and a managed-table sink — each with its row count and duration, with the aggregate node selected and its output rows of stock value and line count per warehouse open below the graph, exportable as CSV or JSON" width="100%">

## Check one step

See the settings a step ran with, the rows it received and the rows it produced. Flow saves the samples during the run.

<img src="assets/screenshot-step-output.png" alt="An expanded aggregate step showing three panels: its group-by and sum and count configuration, a sample of the 1,300 rows received from the upstream derived column, and the five rows it produced — stock value and line count per warehouse, with column types" width="100%">

## Start a pipeline from another application

Give a pipeline an address, choose how callers prove who they are, and copy the ready command.

<img src="assets/screenshot-triggers.png" alt="The Triggers page with two endpoints, one checked by a signature and one by an API key, and the ready-to-use curl command for the regional-revenue endpoint — a POST to localhost:8001 with an X-API-Key header and a JSON body setting the region to EMEA — explained line by line, with the pipeline's region parameter listed below" width="100%">

## Browse your tables

See the tables your pipelines write, with their size and the pipelines that use them.

<img src="assets/screenshot-storage.png" alt="The Managed Tables page listing 22 parquet tables across crm, finance and other schemas, each with the pipeline and version that prepared it and when it was loaded, its row count, column count, size and the pipelines that use it" width="100%">

## Look inside a table

Read the rows and column types. See which pipeline wrote the table and which ones read it.

<img src="assets/screenshot-dataset.png" alt="The sales.orders_clean managed table opened in the dataset viewer: 34,285 rows across ten typed columns, produced by Orders Daily Load with its last successful run, consumed by two pipelines, and Preview, Schema, Profile, Tests and History tabs" width="100%">

## Get warnings early

Steward looks for changed columns, odd row counts, failing connections and personal data. It never changes your pipelines.

<img src="assets/screenshot-steward.png" alt="The Steward findings panel open over the Pipelines page, its findings split across architecture, connector, data, governance and node checks and filtered to node findings: row counts that changed in steps that should preserve them, each with priority, severity, how many scans have seen it, and resolve, dismiss or Ask Flow Assistant actions" width="100%">

## Choose your AI model

Use one of ten providers, or a local model so that nothing leaves your computer. You can also turn AI off.

<img src="assets/screenshot-ai.png" alt="The AI provider page with AI enabled and Claude selected from ten providers, two of them local, the active provider shown as connected with its model and 37 tools, and the API key held on file rather than displayed" width="100%">

## See what runs use

See what is running, what is waiting, and the time, memory and CPU of each run.

<img src="assets/screenshot-pool.png" alt="The Execution Pool's run history: 200 recent runs with priority, worker, status, trigger, a duration bar, start time, peak memory and CPU seconds for each" width="100%">

## Try an API

Send a request, check the answer and make a connector from it.

<img src="assets/screenshot-api-explorer.png" alt="The API Explorer after one GET request to a public exchange-rates API with two query parameters: an HTTP 200 response shown as a JSON tree, the choose-an-endpoint and test-it steps ticked, and generating a connector as the next step" width="100%">
