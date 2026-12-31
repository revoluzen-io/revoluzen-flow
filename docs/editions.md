# Free and Enterprise

Revoluzen Flow is free and open source under Apache 2.0. It is a complete tool for
one person. **Revoluzen Flow Enterprise** is the paid edition for teams.

## What is in the free edition

- The visual editor with 47 steps
- 76 connectors, and tools to build your own
- 27 pipeline templates
- Schedules, triggers from other systems, retries and backfills
- Run history with row counts and logs for each step
- Alerts by email, Slack, Teams, Discord, webhook and in the browser
- Lineage, data quality checks and table tests
- Encrypted passwords and keys
- Flow Assistant and the other AI features, with a model on your own computer or
  your own API key
- Steward, which looks for duplicates, schema changes, failing connections and other
  problems. It only reports. It never changes your pipelines.
- A REST API and a command line

There is no limit on pipelines, rows or runs, and nothing expires.

## What the free edition does not do

- **It has one account.** You create it when you first open Flow. You cannot invite
  other people.
- **It runs on one computer.** See [Scaling](scaling.md) for how far that goes.
- **It does not read change data capture.** The step is visible, but only Enterprise
  runs it.

## When to look at Enterprise

Look at it when you need:

- Several people working in the same place, with roles
- Separate development, test and production servers, with approval before a change
  goes live
- Single sign-on and two-step sign-in
- More than one server
- Change data capture
- Support from us

[The full comparison](../edition-matrix.md) lists each feature.
[The Enterprise page](https://revoluzen.io/products/flow-enterprise) has more, and
[the pricing page](https://revoluzen.io/pricing) has the price.

## Good to know

- Your data and settings are in one folder on your computer. See
  [Install and run](install/readme.md).
- A feature that is in the free edition will not move to the paid one.
- You may use the free edition in a business. The
  [trademark policy](../TRADEMARK.md) covers the name and logo.
