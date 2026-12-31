# Flow and Talend Open Studio

This page is for people who still use Talend Open Studio, the free desktop version,
and want to move. Talend stopped offering it in January 2024. For Talend's paid
products, ask Talend.

Both tools build data jobs from boxes and lines, on one computer. The main
differences are how the data is processed and what is included around it.

## Side by side

|  | Talend Open Studio | Flow (free edition) |
|---|---|---|
| Where you work | A desktop program based on Eclipse | Your browser |
| How it runs | It generates Java code | DuckDB, inside Flow |
| Data larger than memory | Depends on the job and the Java memory setting | Uses the disk when memory is full |
| Schedules | You add your own, such as cron | Included |
| Alerts | You add them to each job | Included: email, Slack, Teams, webhook |
| History of runs | Log files | A list of runs, with row counts and logs for each step |
| After a failure | You build restart into the job | You can resume from the last step that worked |
| Connectors | Around a thousand components | 76, and you can build your own |
| Accounts | One | One. Teams need Enterprise. |
| Age | Many years of use | New |

## What you may miss

- **Some older systems.** Talend has components for SAP IDocs, AS/400, JD Edwards,
  Tibco and IBM MQ. Flow does not. Please check your systems against
  [our list](connectors.md) first.
- **tMap.** One tMap can join, look up and calculate. In Flow you use several steps,
  or one SQL step.
- **Very large jobs.** Flow is easier to use with up to about 30 steps in a
  pipeline. Split a bigger job into several pipelines and call them from one.
- **People who know it.** Talend has years of courses and answers online.

## How to move

1. List your jobs and the systems they use.
2. Start with a job that reads files or databases and runs every day.
3. Build it in Flow and run both for a week.
4. Compare the row counts and totals.
5. Stop the old job, then take the next one.

The free edition does not import Talend jobs. You build them again.

If a system is missing, you can [build a connector](extend/build-a-connector.md) when
it has a web API, or
[ask us](https://github.com/revoluzen-io/revoluzen-flow/issues/new/choose).

## Read next

- [Quickstart](quickstart.md)
- [Flow and Airbyte](vs-airbyte.md)
- [What Flow does, and what it does not](capability-matrix.md)
