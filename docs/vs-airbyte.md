# Flow and Airbyte

Both are data integration tools you can run yourself, but they do different jobs.

**Airbyte** copies data from many systems into a warehouse. You change the data there
with another tool, such as dbt, and often use a third tool to run it all.

**Flow** reads, changes, checks and writes data in one place, on one computer, and
also runs the schedule and the alerts.

## Choose Airbyte if

- You need many SaaS sources. Airbyte has hundreds of connectors.
- You copy very large amounts of data into a warehouse every day.
- You already use dbt and an orchestrator, and want a tool that only loads data.
- You want a cloud service that somebody else runs. Flow does not have one.
- You need a product with years of use in many companies. Flow is new.

## Choose Flow if

- You want one tool instead of three or four.
- You need to join, clean or total the data before you write it.
- Your sources are mostly databases, files and a few APIs.
- One computer is enough for your data.
- You need the Apache 2.0 license.

## Side by side

|  | Airbyte (self-hosted) | Flow (free edition) |
|---|---|---|
| License | Elastic License 2.0 for the core | Apache 2.0 |
| Main job | Extract and load | Extract, change and load |
| Changing data | In the warehouse, often with dbt | In the pipeline, with DuckDB |
| Connectors | Hundreds | 76, and you can build your own |
| How you run it | Containers. Kubernetes for production. | One program, or one container |
| Order of work | Each connection has a schedule | Steps, branches and loops in a pipeline |
| Finding problems | History and logs for each connection | The same for each step, plus [Steward](steward/overview.md), which looks across all pipelines |
| Accounts | Check Airbyte's current plans | One. Teams need Enterprise. |
| Cloud service | Yes, paid | No |

## Use both

You can let Airbyte load the data and use Flow for the work after it. Flow has an
**Airbyte** connection type that lists the sources and connections of your Airbyte
server. It does not run Airbyte syncs and does not include Airbyte's connectors.

## Moving from one to the other

Move one pipeline at a time. Build it in the new tool, run both for a week, compare
the results, then stop the old one.

Is something here wrong or out of date?
[Please tell us](https://github.com/revoluzen-io/revoluzen-flow/issues/new/choose).

## Read next

- [Flow and Talend Open Studio](vs-talend.md)
- [Flow and other tools](vs-visual-etl.md)
- [What Flow does, and what it does not](capability-matrix.md)
