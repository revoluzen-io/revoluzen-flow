# Describe a pipeline

You can keep the description of a pipeline inside the pipeline: why it exists, who looks
after it and what to know. Flow can turn that into a Markdown document.

## What's on a pipeline

| Field | Meaning |
|-------|---------|
| `name`, `description` | The title and a short blurb. |
| `owner_id` / `owner_name` | Who created and maintains it. |
| version history + `change_summary` | Every save is a version with a "what changed" note. |
| **`business_purpose`** | Why it exists, in one line. Required before a pipeline can be published (see the gate below). |
| **`readme`** | Markdown text shown beside the canvas and folded verbatim into the generated doc. |
| **`tags`** | Words to filter by. |

### Setting them

- **Create:** `POST /api/workflows` accepts `business_purpose`, `readme`,
  and `tags` alongside `name` / `steps`.
- **Update:** `PUT /api/workflows/{id}` takes the full workflow blob, so the
  fields save like any other.

## The publish gate

A pipeline may not go live without a stated purpose:

```
POST /api/workflows/{id}/publish
→ 400  "A business purpose is required before publishing."   (when business_purpose is empty)
```

Pipelines that are already published keep running. The next publish needs a purpose, and
still needs a test that passed.

## Markdown doc export

```
GET /api/workflows/{id}/docs
```

Makes a Markdown document from the pipeline. It does not use AI:

- title + **business purpose**
- a metadata table (status, version, owner, tags, node/input counts, last updated)
- **Overview** (`description`) and **Documentation** (`readme`, verbatim)
- **Inputs** — the declared pipeline parameters
- **Pipeline steps** — a per-node table (label, type, role, and the node's
  own description from the registry)
- **Change log** — every version with its change summary

Query parameters:

| Param | Effect |
|-------|--------|
| *(none)* | Returns `text/markdown`. |
| `?format=json` | Wraps it as `{"workflow_id", "filename", "markdown"}` for a UI that renders it inline. |
| `?download=1` | Adds `Content-Disposition: attachment; filename="<slug>.md"`. |

The renderer lives in `revoluzen_flow/ir/docs.py` (`render_workflow_markdown`) and is
covered by `tests/test_workflow_documentation.py`.
