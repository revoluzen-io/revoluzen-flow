# Projects

A project is a group of pipelines and connections that belong together, such as
"Sales" or "Month end". Projects help you find things when you have more than a few
pipelines.

Every pipeline is in one project. A connection can belong to one project, or be
available in all of them.

## When to make a project

Make a project when you start a new area of work, or for an experiment that you may
delete later.

You do not need one for a single pipeline, or for a connection that many pipelines
use. Make that connection available to all projects instead.

Every install has a project named **Default**. New pipelines go there when you do not
choose another. It cannot be deleted.

## Create a project

1. Open **Pipelines**. The projects are on the left of the list. On a narrow screen,
   click **Projects** above the list.
2. Click **New**.
3. Enter a name. You can also add a description, a colour and an icon.
4. Click **Create**.

Click the project to see its pipelines. A pipeline that you create while the project
is selected is saved in it. To move a pipeline later, use **Move** on its row.

The **⋯** menu of a project lets you add a folder, edit or export the project, pin it
to the top, or archive it.

## Change a project

Select the project and click **Edit project** above the list. You can change the name,
description, colour and icon.

## Archive or delete a project

1. Move or archive its pipelines first.
2. Open the **⋯** menu of the project and choose **Archive project**.

Archived projects are at the bottom of the list, under **Archived projects**.
**Restore** brings one back. **Delete now** removes it for good, after you confirm.

Deleting a project does not delete its pipelines. They still run, and you find them
under **Unassigned**. Edit them to put them in another project.

## Use the API

| Method | Address | What it does |
|---|---|---|
| `GET` | `/api/projects/` | Lists the projects, with the number of pipelines in each |
| `POST` | `/api/projects/` | Creates a project. `name` is required. |
| `GET` | `/api/projects/{id}` | Shows one project |
| `PUT` | `/api/projects/{id}` | Changes the fields that you send |
| `GET` | `/api/projects/{id}/pipelines` | Lists its pipelines |
| `POST` | `/api/projects/{id}/archive` | Archives it |
| `POST` | `/api/projects/{id}/restore` | Brings it back |
| `DELETE` | `/api/projects/{id}` | Deletes it. The Default project answers with error 400. |

The [API reference](../api.md) explains how to sign in.

## If something goes wrong

| What you see | What to do |
|---|---|
| "Cannot delete this project" | It is the Default project. Archive its pipelines instead. |
| A pipeline is missing from the project | It is in another project. Search for it on the Pipelines page, then use **Move**. |

## Read next

- [Pipelines](pipelines.md)
- [Connections](connections.md)
