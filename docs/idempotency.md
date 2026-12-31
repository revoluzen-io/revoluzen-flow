# Avoid sending things twice

A pipeline can run again: you press Run a second time, a retry starts, or a
backfill repeats a period. For a table this is easy to make safe. For an email,
a Slack message or an API call it is not, because Flow cannot take back something
it already sent.

## What Flow does today

| Destination | When the pipeline runs again |
|---|---|
| Table, with **merge** or **replace** | The table ends up the same |
| Table, with **append** | The rows are added again |
| Email, webhook, API, Kafka and other streams and queues | Everything is sent again, unless you set a key (see below) |
| Slack, Teams, Send Email and HTTP Request steps | Everything is sent again |

A [backfill](RELIABILITY.md#backfilling-the-same-dates) checks the destinations
before it starts. It refuses the ones that are not safe to repeat, unless you
allow them.

## Leave out the rows that were sent before

These destinations have the setting **Send Each Row Once, by Key**: Email, API,
Webhook, Kafka, Kinesis, SQS, Pub/Sub, Event Hubs, MQTT, RabbitMQ, NATS and Pulsar.

1. Open the destination step.
2. In **Send Each Row Once, by Key**, enter the column that identifies a row, in
   braces: `{order_id}`. You can use more than one: `{customer_id}|{day}`.
3. If you need to, change **Remember Sent Rows (days)**. It is 30 to start with.

Flow remembers the keys that this step has sent. Later runs, retries and backfills
leave those rows out. When no rows are left, nothing is sent.

- If two rows in one run have the same key, only the first is sent.
- A row whose key columns are all empty is always sent.
- If a column in the key is not in the data, the step stops before it sends anything.
- After the number of days, a row with the same key is sent again.
- Each step in each pipeline has its own memory. A copy of a pipeline starts with
  an empty one.
- The rows still go on to the next step, including the ones that were left out.

**It cannot rule out every repeat.** Flow remembers a row after it is sent. If Flow
stops between the two, that row is sent again next time. Streams and queues are
remembered in groups of up to 1,000 rows, so a failure can repeat up to that many.
When a second copy would do harm, the receiving system must check for it too.
Include a unique id in every message, so that it can.

## For the other steps

Slack, Teams, Send Email and HTTP Request steps do not have this setting. Keep your
own list of what you have sent:

1. Add a **Source** for a table that holds the ids you already sent, for example
   `sent_orders`. Create it empty the first time.
2. Add a **Join** between your rows and that table on the id. Choose the **anti**
   join, which keeps only the rows that are not in the table.
3. Send those rows.
4. Write their ids to `sent_orders` with **merge** on the id.

## Choose a good id

| You send | Use |
|---|---|
| An order confirmation | The order number |
| A daily summary to each person | The person's id and the date |
| A new sign-up to another system | The sign-up id |

Do not use the current time or the run id. They change on every run, so nothing
would ever be left out.

## Read next

- [Reliability](RELIABILITY.md): what happens when a run fails or runs twice
- [Steps](nodes.md): Join, Destination and the other steps
