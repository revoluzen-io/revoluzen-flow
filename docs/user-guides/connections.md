# Connections

A connection is a saved way to reach a system, such as a database, a bucket or an API.
You enter the address and the password once, and every pipeline that needs the system
uses the same connection.

## Create a connection

1. Open **Connections** and click **New Connection**.
2. Choose the system. See [the list of connectors](../connectors.md).
3. Fill in the address and the sign-in details.
4. Click **Test**. Do not skip this. A wrong password is easier to fix here than
   inside a run.
5. Click **Save**.

Some connectors have a **Beta** mark. They work, but have known gaps, such as slower
loading. Flow shows you a note the first time you choose one. Try it with a small
amount of data first.

## Choose where it can be used

- **All projects.** Good for a warehouse or a mail server that everything uses.
- **One project.** Good when each project needs its own database user.

## Read, write or both

Each connection says if it can read, write or both. A Source step shows only
connections that can read. A Destination step shows only connections that can write.
Slack, email and webhook connections can only write.

If a pipeline should never change a system, set its connection to read only. For real
protection, also use a database user that has only read rights.

## Save a password once

You can keep a password or key under **Connections → Credentials**, and choose it as
**Saved credential** in each connection. The fields that it holds are filled in for
you. When you change the credential, every connection that uses it has the new value
from its next test or run.

You can give a credential an **expiry date**. Flow then reminds you a week before, a
day before, and on the day.

## How passwords are stored

- Flow encrypts them with Fernet (AES-128-CBC with HMAC-SHA256).
- The key is a file named `secret.key` in Flow's data folder. You can put it
  somewhere else with `REVOLUZEN_FLOW_MASTER_KEY_FILE`.
- On Linux and macOS, only the owner may read that file. Flow does not start if other
  users can read it.
- The app and the API never show a saved password again, and an export does not
  include it.

Keep a copy of `secret.key` in a safe place. If you lose it, you have to enter every
password again.

## See and undo changes

Flow keeps a version each time you change a connection. Open the connection and click
**History** to see what changed and when.

- Click a version to compare it with the current settings.
- **Restore** puts the old settings back. This is saved as a new version, so you can
  undo it too. Before you restore, Flow lists the pipelines that use the connection.
- Passwords are not kept in the history. It can tell you that a password changed, but
  not what it was. If the old version had a different password, Flow asks you for it.

Flow keeps the first version and the newest 50. To change that, set
`REVOLUZEN_FLOW_CONNECTION_VERSION_RETENTION`. `0` keeps all of them. Deleting a
connection also deletes its history.

## Use the API

| Method | Address | What it does |
|---|---|---|
| `GET` | `/api/connections/` | Lists connections. Filter with `type` or `project_id`. |
| `GET` | `/api/connections/types` | Lists the types of connection |
| `POST` | `/api/connections/` | Creates a connection |
| `GET` | `/api/connections/{id}` | Shows one, without its password |
| `PUT` | `/api/connections/{id}` | Changes it |
| `DELETE` | `/api/connections/{id}` | Deletes it |
| `POST` | `/api/connections/{id}/test` | Tests it |
| `GET` | `/api/connections/{id}/versions` | Lists its versions |
| `POST` | `/api/connections/{id}/versions/{n}/restore` | Restores version `n` |

The [API reference](../api.md) explains how to sign in.

## If something goes wrong

| What you see | What to do |
|---|---|
| The test says that the password is wrong | Enter the password again and test. If you use a saved credential, change it there. |
| A step does not list the connection | It belongs to another project, or it cannot read or write as the step needs. |
| Flow does not start and names `secret.key` | Other users can read the file. On Linux and macOS, run `chmod 600` on it. |

## Read next

- [Connectors](../connectors.md)
- [Streams, queues and database changes](streaming-and-change-data-capture.md)
- [Mainframe and older files](mainframe-and-legacy-files.md)
