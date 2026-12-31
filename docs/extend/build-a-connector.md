# Build your own connector

If Flow does not have a connector for your system, you can make one. You do not
need to write code, and you do not need an AI model.

## Choose a way

| You have | Do this | Time |
|---|---|---|
| A published OpenAPI specification | [Make it from the specification](#from-a-specification) | A few minutes |
| A SOAP service, or an API that replies in XML | [Make it from a request you tried](#from-a-soap-or-xml-request) | A few minutes |
| Only the API's written documentation | [Write the file yourself](#write-the-file-yourself) | About an hour |

If you need the API in one pipeline only, you may not need a connector. Use a
**REST API** connection, or the **HTTP Request** step.

## Before you start

- Flow is [installed](../install/readme.md) and running.
- You have an account or a key for the API, so you can test it.
- You are signed in as an administrator. Saving a connector needs this. In the
  free edition, the account you created is the administrator.

## From a specification

1. Open **Insights → API Explorer**.
2. Paste the specification or upload it (JSON or YAML, up to 2 MB). For six
   well-known APIs you can load it from the list.
3. Choose an endpoint, choose how to sign in, and send one request. Do not skip
   this. A specification can be wrong about how sign-in works.
4. Open the **Connector** tab and keep **OpenAPI specification** selected.
5. Give the connector an id: lowercase letters, digits and underscores.
6. Generate it, then check the sign-in method shown for each endpoint. If Flow
   says that no endpoint has a supported sign-in, the connector will save but it
   will not run.
7. Choose **Save as Beta connector**.

You can use it at once, without a restart. Add a **SaaS Connector** step to a
pipeline and pick your connector.

## From a SOAP or XML request

1. Open **Insights → API Explorer**.
2. For SOAP, load the WSDL and choose an operation. For an XML API, type the
   address.
3. Send the request until you get a correct reply.
4. Choose the element that is one row.
5. Open the **Connector** tab, generate, and save.

Passwords and keys are not saved in the connector. They become fields that you
fill in on the step. [API Explorer](../api-explorer.md) has the details.

A JSON reply works differently. Flow can draft the list of fields from it, but it
cannot make a working connector from the reply alone. Download the draft and use
it to write the file yourself.

## Write the file yourself

A connector is one JSON file in Flow's data folder. This works with every kind of
install.

### 1. Create the file

In Flow's data folder, create the folders `connectors/manifests` if they are not
there. Save this file in it as `my_connector.json`:

```json
{
  "id": "my_connector",
  "name": "My Connector",
  "description": "Orders from our internal API",
  "category": "saas",
  "base_url": "https://api.example.com/v1",
  "auth": {
    "type": "bearer",
    "token_param": "api_token",
    "header_name": "Authorization",
    "header_template": "Bearer {token}"
  },
  "params": [
    {"name": "api_token", "label": "API token", "required": true, "secret": true}
  ],
  "streams": [
    {
      "name": "orders",
      "label": "Orders",
      "path": "/orders",
      "method": "GET",
      "data_path": "data",
      "pagination": {
        "type": "page",
        "page_param": "page",
        "page_size_param": "limit",
        "page_size": 100
      }
    }
  ]
}
```

- `params` are the fields a person fills in. Mark keys and passwords with
  `"secret": true`.
- `streams` are the lists the API can return. Each one has its own path.
- `data_path` says where the rows are in the reply. Leave it out when the reply
  is already a list.

### 2. Choose the sign-in type

| `auth.type` | Use it for | Example to copy |
|---|---|---|
| `bearer` | A token in the `Authorization` header | `github.json` |
| `api_key` | A key in a header of its own | `datadog.json` |
| `basic` | A user name and password | `zendesk.json` |
| `oauth2` | An access token from an OAuth sign-in | `hubspot.json` |

### 3. Choose how pages work

| `pagination.type` | How the API gives you the next page |
|---|---|
| `page` | A page number |
| `offset` or `offset_limit` | How many rows to skip |
| `cursor` | A marker from the last reply |
| `link_header` | A `Link` header |
| `url` | The full address of the next page |
| `none` | There is only one page |

Flow reads at most 50 pages by default. If the API still has rows after that, the
run fails, so you never get part of the data by mistake. Set a higher
`max_pages`, or set `"on_max_pages": "stop"` to keep the rows read so far.

You can read the example files in
[the connectors that come with Flow](../../backend/revoluzen_flow/connectors/manifests/).

### 4. Use it

Restart Flow. Your connector is in the list of the **SaaS Connector** step, marked
Beta. If it is not there, look in the server log for `Failed to load`. Flow
ignores a file whose id it already uses, so choose a new id.

Preview a small stream first, and compare the rows with what the API shows.

### Files that end in `.v2.json`

Some connectors have a second file, such as `github.v2.json`. It is used only to
grade the connector. Flow does not run it. If you add only a `.v2.json` file,
your connector will not appear.

## Share it

- **Inside your company:** give the JSON file to a colleague, who puts it in the
  same folder.
- **With everyone:**
  [tell us about it](https://github.com/revoluzen-io/revoluzen-flow/issues/new/choose).
  We cannot accept files from outside yet.
  [CONTRIBUTING.md](../../CONTRIBUTING.md) explains why.

## Read next

- [API Explorer](../api-explorer.md): test an API before you build on it
- [Connector generator reference](../connector-authoring.md): what Flow works out
  for you, limits, and the HTTP API
- [Connectors](../connectors.md): what Flow already has
