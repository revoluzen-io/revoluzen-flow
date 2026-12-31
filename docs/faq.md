# Questions and answers

## About Flow

**Is it really free?**
Yes. The license is Apache 2.0. There is no limit on pipelines, rows or runs, and
nothing expires. You may use it in a business. If you share your own version of Flow,
please read the [trademark policy](../TRADEMARK.md).

**What is it for?**
Moving, changing and checking data on a schedule. You build a pipeline from steps on a
canvas, and can use SQL where you want to.
[What Flow does, and what it does not](capability-matrix.md) has the details.

**Can several people use it together?**
The free edition has one account. [Enterprise](editions.md) is for teams.

## Installing

**What do I need?**
Windows, macOS or Linux, with Python 3.11 or newer, or Docker. 4 GB of memory is enough
to start. An AI model on your own computer needs 8 GB or more.

**Do I need Docker?**
No. `pip install revoluzen-flow` works too. See [Install and run](install/readme.md).

**How do I remove it?**
If you set it up as a service, run `revoluzen uninstall-service` first. Then run
`pip uninstall revoluzen-flow` or `docker compose down`. Your pipelines stay on your
disk until you delete the data folder.
[The full steps](sop/user-operations.md#sop-u8--uninstall) say where it is.

## Pipelines

**How much data can it handle?**
It depends on your computer and the work. Flow uses the disk when memory is full.
[Scaling](scaling.md) gives examples and settings.

**Can pipelines run at the same time?**
Yes. `REVOLUZEN_FLOW_MAX_CONCURRENT_RUNS` sets how many.

**What happens when a run fails?**
The run shows which step failed and why, and the steps after it do not run. Fix the
cause, then **resume** the run. It uses the steps that worked and runs the rest. See
[Reliability](RELIABILITY.md).

**Can one pipeline start another?**
Yes, in two ways. Use the **Execute Pipeline** step, or set a pipeline to start when
[another one finishes](user-guides/pipelines.md#73-after-another-pipeline).

**I changed a published pipeline. Why does the old one still run?**
Your changes are a draft. The published version keeps running until you click
**Publish changes**.

**How do I avoid sending an email or a message twice?**
When a run fails, resume it. Do not start it again, because a new run sends everything
again. Flow does not remember which messages it has sent.
[Avoiding duplicates](idempotency.md) shows how a pipeline can keep its own list.

## Connectors

**What does Beta mean?**
The connector works, but has known gaps, such as slower loading. Try it with a small
amount of data first.

**My system is not on the list. What can I do?**
If it has a web API, use the **HTTP Request** step or
[build a connector](extend/build-a-connector.md). You can also
[ask us for it](https://github.com/revoluzen-io/revoluzen-flow/issues/new/choose).

**Which Oracle connector do I need?**
**Oracle Fusion Cloud** for its REST API, or **Oracle BI Publisher** to run a report.

**Which SAP connector do I need?**
**SAP S/4HANA** for S/4HANA, or **SAP SuccessFactors** for HR data.

## Files and tables

**Where are my files?**
In Flow's data folder. Uploaded files are in `uploads`, managed tables in `tables`, and
pipeline results in `outputs`. The **Storage** page shows them all.

**Is it safe to delete a file or table?**
The **Used by** column on the Storage page lists the pipelines that use it. Flow also
tells you before you delete it.

**Can I rename a managed table?**
No. Write the data to a table with the new name, then delete the old one.

## AI

**Does Flow send my data to an AI company?**
Only if you connect one. You can also use a model on your own computer, or no model at
all. See [AI in Flow](ai.md).

**Flow Assistant is very slow.**
A model on a computer without a graphics card can take 30 to 60 seconds for each
answer. Use a graphics card or connect a cloud provider under
**Insights → AI Provider**.

**Flow Assistant only greets me and does nothing.**
The model is too small to use tools. Use `qwen2.5:7b` or a larger one. See
[Supported models](supported-models.md).

**Can I use my own API key?**
Yes. Requests go from your computer to the provider. They do not pass through us.

## Running it

**How do I make a backup?**
Run `revoluzen backup`, or set up regular backups in **Settings**. They can also go to
S3, Azure or Google Cloud.
[Backup and restore](sop/user-operations.md) has the steps.

**Can I put it behind a reverse proxy?**
Yes, and you should if other computers can reach it. See
[Run it on a server](deployment.md).

**Can I use more than one server?**
Not with the free edition.

## Privacy and security

**Does Flow send anything to you?**
Not unless you turn it on. The app looks for a new version on GitHub and PyPI at most once a
day, and sends nothing about you. **Settings → Privacy** has a switch for anonymous error
reports, and it is off. The [privacy page](../PRIVACY.md) lists what a report holds.

**Where are my passwords?**
In Flow's data folder, encrypted. See
[How passwords are stored](user-guides/connections.md#how-passwords-are-stored).

**I found a security problem.**
Please do not open a public issue. Follow the [security policy](../SECURITY.md).

## Moving and contributing

**Can I move a pipeline to another computer?**
Yes. Export it from the Pipelines page and import the file on the other computer. The
file has no passwords, so choose or create the connections there.

**Can I send you code?**
Not yet. [Contributing](../CONTRIBUTING.md) explains why. Bug reports and ideas are
very welcome.
