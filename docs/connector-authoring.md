# Connector generator reference

**Insights → API Explorer** can turn an API specification, or a request you tried,
into a connector. This page lists what it works out for you, its limits, and how to
call it from a script.

If you are new to this, start with
[Build your own connector](extend/build-a-connector.md).

The generator follows fixed rules. It does not use an AI model.

## What you can make it from

| Start from | You get | Can you save and run it? |
|---|---|---|
| An OpenAPI specification | A connector, and a file for grading it | Yes |
| An XML or SOAP request you tried | A connector that repeats the request | Yes |
| A JSON reply | A draft of the fields | No. Use it to write the connector file yourself. |

Saving needs an administrator account. A saved connector works at once and is
marked **Beta**.

## The two kinds of file

| File | What it is for |
|---|---|
| `<id>.json` | The connector. This is the file Flow runs. |
| `<id>.v2.json` | A description used only to grade a connector. Flow does not run it. |

## What it reads from a specification

| In the specification | Used for |
|---|---|
| `info.title` | The connector's name |
| `servers[0].url` | The base address |
| `components.securitySchemes` | How to sign in |
| Every `GET` path | One stream each |
| The reply's schema | The columns |
| `id`, `_id` or a name ending in `_id` | The key |
| `updated_at`, `created_at` or `created` | The column for reading only new rows |

It works out paging from the names of the query parameters:

| Parameter | Paging |
|---|---|
| `starting_after`, `cursor`, `after`, `next_token`, `page_token` | Cursor |
| `offset`, `skip` | Offset |
| `page` | Page number |
| None of these | None, and marked for you to check |

## What it reads from a JSON reply

It looks at the values: numbers, true or false, dates, email addresses, lists and
nested objects. If the rows are inside `data`, `results`, `items` or `records`, it
finds them there.

## Check these before you rely on it

1. The paging field is really in the reply.
2. The sign-in method is what the API expects. Some APIs say `bearer` but want a
   header of their own.
3. It reads the right rows from your own account.

If no endpoint has a sign-in that Flow supports, the page tells you. You can still
save the connector, but it will not run.

## From a script

You need a signed-in session with developer rights. [The API guide](api.md) shows
how to sign in.

```bash
curl -X POST http://localhost:8001/api/connectors/author/from-openapi \
  -H "Content-Type: application/json" \
  -d '{"connector_id": "acme", "openapi_url": "https://api.acme.com/openapi.json"}'
```

| Endpoint | Returns |
|---|---|
| `POST /api/connectors/author/from-openapi` | The connector and the grading file |
| `POST /api/connectors/author/from-openapi-runtime` | The connector only |
| `POST /api/connectors/author/from-samples` | The draft from JSON replies |
| `GET /api/connectors/author/saved` | The connectors you saved |
| `DELETE /api/connectors/author/saved/{id}` | Removes one. Needs an administrator. |

Instead of `openapi_url` you can send `openapi_text` (JSON or YAML) or
`openapi_spec` (an object). Flow does not fetch addresses inside your own network.

## Ask Flow Assistant

You can also ask Flow Assistant to draft a connector from a specification or from
sample replies. The draft does nothing until an administrator approves it. You
enter the API key later, on the connection, so the AI model never sees it.

### Let Flow Assistant read web pages

This is off. An administrator can turn it on in **Settings → AI Provider → Flow
Assistant web access**, or with `REVOLUZEN_FLOW_AI_WEB_ACCESS=1`.

- Reading a page whose address you give needs nothing else.
- Searching the web needs a search service. You can run
  [SearXNG](https://docs.searxng.org/) yourself, which needs no key, or use your
  own Brave or Tavily key.

To run SearXNG next to Flow:

```yaml
services:
  searxng:
    image: searxng/searxng:latest
    ports: ["8080:8080"]
    volumes:
      - ./searxng:/etc/searxng
```

Turn on its JSON output in `./searxng/settings.yml`:

```yaml
search:
  formats: [html, json]
```

Then choose **SearXNG** in the same settings and enter `http://<host>:8080`.

## Limits

- A specification you paste or upload can be 2 MB. One from the built-in list can be
  32 MB.
- Flow lists at most 5,000 endpoints, and tells you when it leaves some out.
- A download stops after 30 seconds and does not follow redirects.
- A test reply is shown up to 256 KB, and lists up to 100 items. Keys and passwords
  are hidden.
- Flow saves nothing from this page except a connector you choose to save.

## Know when an API changes

A connector file can include a `source_watch` block. A scheduled check then
compares the API's published version and specification with what the connector uses.
It never signs in.

```json
"source_watch": {
  "version_probe": {
    "url": "https://api.example.com/versions",
    "from": "json",
    "pointer": []
  },
  "spec_url": "https://api.example.com/openapi.json"
}
```

| Result | Meaning |
|---|---|
| `info` | The connector uses the newest version |
| `warn` | There is a newer version. Ours still works. |
| `critical` | The version we use is no longer listed |

- Let `version_probe` return the whole list of versions if you can. With only the
  newest one, Flow cannot tell if yours still works.
- `spec_url` can be JSON or YAML.
- `changelog_url`, if you add it, must be an RSS or Atom feed. A web page looks
  different on every visit.

`GET /api/connectors/source-watch` shows the last results. A connector without this
block is listed as `unwatched`.

## Read next

- [Build your own connector](extend/build-a-connector.md)
- [API Explorer](api-explorer.md)
- [Connectors](connectors.md)
