# Ten things to try

Ten short tours of Flow, with samples from this repository. Start with number 3. It needs no
internet and no database until its last step.

| # | What you see | Sample | What it needs |
|---|---|---|---|
| 1 | Read a web API and save the rows | [01](free-api-pipelines/pipelines/01-jsonplaceholder-posts.json) | Internet, SQL Server |
| 2 | Look up customers in SQL Server and keep the history of changes | [14](free-api-pipelines/pipelines/14-customer-360-enrichment.json) | Internet, SQL Server |
| 3 | Clean a CSV file and send it two ways | [13](free-api-pipelines/pipelines/13-local-csv-materialize.json) | SQL Server for the last step |
| 4 | Read an API page by page and filter the rows | [05](free-api-pipelines/pipelines/05-github-issues.json) | Internet, SQL Server |
| 5 | Load the same data again without duplicates | [03](free-api-pipelines/pipelines/03-open-meteo-hourly.json) | Internet, SQL Server |
| 6 | See when a source changes its columns | [Changed columns](../docs/steward/schema-drift.md) | Two runs of any pipeline |
| 7 | See when a step gives no rows | [Rows read and written](../docs/steward/cost-tracking.md) | A few runs |
| 8 | See when two pipelines read the same data | [Steward](../docs/steward/overview.md) | Two pipelines |
| 9 | See when a connection stops working | [Connection problems](../docs/steward/connector-health.md) | A saved connection |
| 10 | Move data between five different systems | [Five systems](multi-system-demo/README.md) | Docker |

To open a sample pipeline, go to the editor, choose **Import pipeline** and pick the file.
[Sample pipelines](free-api-pipelines/readme.md) explains each one.
