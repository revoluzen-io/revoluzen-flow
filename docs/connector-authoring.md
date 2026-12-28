# Authoring a connector

Revoluzen Flow ships 45 manifest files in `backend/revoluzen_flow/connectors/manifests/` —
37 v1 runtime manifests plus 8 v2 certification specs. The long tail of
internal APIs and niche SaaS tools means you will eventually need one we do not
ship. The **API Explorer** turns an OpenAPI spec, or a response you just tested,
into a connector definition.

The generator is deterministic. No LLM call is involved, and no AI provider
needs to be configured.

**Where:** Insights → API Explorer (`#author`).

---

## v1 runtime vs v2 certification — read this first

This distinction decides whether what you generate actually runs.

| | `<id>.json` (v1) | `<id>.v2.json` (v2) |
|---|---|---|
| Purpose | The **runtime** manifest | The **certification** spec (F0.1) |
| Loaded by the SaaS Connector node | **Yes** | **No** — `load_manifests()` explicitly skips `*.v2.json` |
| Produced by | `/from-openapi` (as `runtime_manifest`), `/from-openapi-runtime` | `/from-openapi`, `/from-samples` |
| Effect of shipping it | The connector works | Sitting beside a v1 file, it promotes that connector's tier to *certified* |

A v2 file on its own is **not runnable**. If you want a connector you can use,
you need the v1 runtime manifest — which is what the Explorer's **Save as Beta
connector** button persists.

---

## The three steps

### 1. Choose an endpoint

In the **Start here** card:

- **Start from a known API** — six references with publicly published specs
  (Stripe, GitHub, Slack, Twilio, Plaid, DigitalOcean). *Load specification*
  downloads the spec server-side from a fixed allowlist and lists its endpoints.
- **Paste or upload a specification** — OpenAPI JSON or YAML, parsed server-side
  so you need no YAML dependency in the browser.
- **Type any URL** — no specification required.

Only catalog IDs are accepted from the route (`#author?reference=stripe`).
Arbitrary spec URLs passed as route parameters are rejected by design.

### 2. Test it

Choose authentication, fill parameters, and send one request. Writes
(POST/PUT/PATCH/DELETE) require explicit confirmation. Inspect the response as
collapsible JSON, a typed record table, a structure listing, or headers — and
assert on it in the **Tests** tab (status, response time, a header, a JSON path,
or body text).

This step exists because a spec's *declared* authentication is not evidence that
your credentials work against the live API.

### 3. Generate a connector

Two inputs, which are **not** equivalent:

| Source | Endpoint | Returns | Savable |
|---|---|---|---|
| Imported OpenAPI spec | `/from-openapi` | v2 manifest **+ v1 runtime manifest** | Yes |
| The response you just tested | `/from-samples` | v2 manifest only | No |

Review the generated authentication per endpoint, then **Save as Beta
connector**. Saving requires an admin account, writes to the user manifest
store, and takes effect immediately — no restart and no filesystem access.
Saved connectors are listed by `GET /api/connectors/author/saved` and removable
by `DELETE /api/connectors/author/saved/{id}`.

---

### See also — `docs/extend/build-a-connector.md`

The API Explorer is one of four first-class paths covered by
the end-to-end tutorial at [docs/extend/build-a-connector.md](extend/build-a-connector.md):

1. **Fast path — From OpenAPI** (this UI, OpenAPI mode) — ~90 seconds
2. **Medium path — From samples** (this UI, samples mode) — ~10 minutes
3. **Full path — hand-authored manifest** — ~30 minutes
4. **Derive from an existing Apache-2.0 OSS project** — ~1 day

The first two live in this page. Paths 3 and 4 walk through the manifest
format and the safe-derivation process. Pick whichever fits the vendor +
the time budget; the four paths produce the same artefact (a `v2.json`
manifest in your `backend/revoluzen_flow/connectors/manifests/` directory).

---

## What the generator infers

### From an OpenAPI spec

| What it reads | What it produces |
|---|---|
| `info.title` | `connector.display_name` |
| `servers[0].url` | Base URL |
| `components.securitySchemes` | `auth` block |
| `paths` — GET operations | One stream per resource |
| Response JSON Schema | Stream schema |
| `id` / `_id` / `*_id` | `primary_key` |
| `updated_at` / `created_at` / `created` | `incremental_field` |
| Query parameters | `pagination` config |

Pagination heuristic:

- `starting_after`, `cursor`, `after`, `next_token`, `page_token` → **cursor**
- `offset` or `skip` → **offset**
- `page` → page-number based
- none of the above → **none**, flagged for review

### From sample responses

| Sample value | Inferred type |
|---|---|
| `null` | `["string", "null"]` |
| `true` / `false` | `boolean` |
| `42` | `integer` |
| `3.14` | `number` |
| `"2026-05-06T12:00:00Z"` | `string`, `format: date-time` |
| `"foo@bar.com"` | `string`, `format: email` |
| `[...]` | `array` (item type from first element) |
| `{...}` | nested `object` |

Wrapped responses (`{ data: [...] }`, `{ results: [...] }`, `{ items: [...] }`,
`{ records: [...] }`) are unwrapped automatically; the schema is inferred from a
row, not the wrapper.

---

## What you still have to do

A generated manifest is a **starting point**, not a finished connector. It ships
at depth-score 1 with a `known_issues` list, marked beta. Before relying on it:

1. Confirm the inferred pagination field exists in the real response.
2. Verify the auth scheme matches what the API actually expects — some APIs
   declare `bearer` but want a custom header.
3. Exercise it against a real account.
4. Add fixtures if you want a higher depth score (see
   [extend/build-a-connector.md](extend/build-a-connector.md)).

If no endpoint has a supported authentication option, the Explorer says so —
the definition can still be saved, but execution will not work.

---

## HTTP API

The generators are reachable directly for scripting:

```bash
# v2 cert manifest + v1 runtime manifest
curl -X POST http://localhost:8001/api/connectors/author/from-openapi \
  -H "Content-Type: application/json" \
  -d '{"connector_id": "acme", "openapi_url": "https://api.acme.com/openapi.json"}'

# v2 only, inferred from real payloads
curl -X POST http://localhost:8001/api/connectors/author/from-samples \
  -H "Content-Type: application/json" \
  -d '{"connector_id": "acme", "samples": [{"id": "1", "created_at": "2026-05-06T00:00:00Z"}]}'

# v1 runtime manifest alone
curl -X POST http://localhost:8001/api/connectors/author/from-openapi-runtime \
  -H "Content-Type: application/json" \
  -d '{"connector_id": "acme", "openapi_url": "https://api.acme.com/openapi.json"}'
```

All three accept `openapi_spec` (a parsed dict) or `openapi_text` (raw JSON or
YAML) instead of `openapi_url`; precedence is spec > text > url. The URL fetch
is SSRF-guarded — private and internal addresses are rejected with `400`.

`from-openapi` and `from-samples` return `{ manifest, validation, mode }`, with
`runtime_manifest` added on the OpenAPI path.

Runtime-generated connectors appear at the **Generated** tier in the picker
until a curated `<id>.v2.json` cert manifest promotes them to **Certified**.

---

## Same thing from Flow Assistant

Ask Flow Assistant to build a connector and it uses the same engine behind a
human-approval gate:

- `draft_connector_from_openapi` — give it `openapi_text` (paste the spec the
  vendor gave you — the usual path for gated APIs like FactoHR), `openapi_spec`,
  or a public `openapi_url`. It creates an **inert PROPOSED draft** — nothing
  goes live and no credentials pass through the LLM (the manifest holds auth
  *templates* only).
- `draft_connector_from_samples` — when you only have example responses.
- An **admin approves** the draft (`POST /api/connectors/drafts/{id}/approve`),
  which activates it as a Beta connector. The API key is entered later, on the
  Connection.

### Optional: let Flow Assistant reach the web (default OFF)

Revoluzen Flow is local-first, so Flow Assistant cannot browse by default. An admin turns
it on in **Settings → AI Provider → "Flow Assistant web access"** — a live toggle, no
restart (or set `REVOLUZEN_FLOW_AI_WEB_ACCESS=1` for headless deploys). This registers
two READ-tier tools: `web_fetch` (SSRF-hardened, ≤1 MB — **needs no key**) and
`web_search`.

**`web_fetch` needs no provider** — point Flow Assistant at a URL you know (the
common case for building a connector from a vendor's spec). `web_search`
(discovery) needs a provider. Choose by deployment shape — enterprises should
**not** have their users sign up for third-party search:

| Provider | What it is | For |
|---|---|---|
| **searxng** | Your own [SearXNG](https://docs.searxng.org/) metasearch container — keyless, private, nothing leaves your network | ✅ enterprise / air-gap |
| **revoluzen** | Revoluzen-hosted search gateway — managed, no per-user signup (Plus/Enterprise) | managed / cloud |
| **brave** / **tavily** | A hosted search API you bring a personal key for (Tavily has a free, no-card tier; Brave now needs a card) | solo devs |

Configure the provider in the same Settings card. `searxng`/`revoluzen` take a
**URL** (no key); `brave`/`tavily` take an **API key**.

#### Self-host SearXNG (enterprise, keyless)

Run one container inside your network and point Revoluzen Flow at it:

```yaml
# docker-compose.yml
services:
  searxng:
    image: searxng/searxng:latest
    ports: ["8080:8080"]
    environment:
      - SEARXNG_BASE_URL=http://localhost:8080/
    volumes:
      - ./searxng:/etc/searxng
```

In `./searxng/settings.yml`, enable the JSON API (Revoluzen Flow calls
`/search?format=json`):

```yaml
search:
  formats: [html, json]
```

Then in the Settings card: provider **SearXNG**, URL `http://<host>:8080`. Done —
keyless web search that never leaves your perimeter.

Note: none of this helps for vendors like FactoHR that publish **no** spec
anywhere — there's nothing on the web to find; paste the spec instead.

---

## Limits and guards

- Pasted or uploaded specs: 2 MB. Remote JSON from the reference allowlist:
  32 MB. Discovery returns at most 5,000 operations and says when it truncates.
- Spec downloads: 30-second deadline, verified TLS, DNS-pinned addresses, no
  redirects, no forwarded app credentials.
- Test requests need developer rank; saving a connector needs admin.
- Response bodies are capped at 256 KB and arrays sampled to 100 entries;
  sensitive field names and supplied auth values are redacted.
- Nothing from the Explorer is persisted except a connector you explicitly save.

---

## Watching the upstream for change

A connector is a claim about somebody else's API, and they can change it
without telling you. Declaring a `source_watch` block in the v1 runtime
manifest is how a connector gets checked daily against its real upstream by
[`source-watch.yml`](../.github/workflows/source-watch.yml).

This is worth understanding as separate from the acceptance tests. CAT
(`connector-attest.yml`) replays recorded cassettes, which proves your parsing
and pagination still work **against the responses that were recorded**. It
never contacts the vendor, so it cannot notice the vendor moving. Source Watch
is the half that looks outward.

```jsonc
{
  "id": "github",
  "base_url": "https://api.github.com",
  "headers": { "X-GitHub-Api-Version": "2022-11-28" },

  "source_watch": {
    // Where the vendor advertises their supported API versions, unauthenticated.
    "version_probe": {
      "url": "https://api.github.com/versions",
      "from": "json",          // "json" | "header"
      "pointer": []            // [] = the whole document; see below
      // for "header": "name": "X-GitHub-Api-Version-Selected"
    },
    // The vendor's published OpenAPI document.
    "spec_url": "https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json"
  }
}
```

**You usually don't declare `api_version`.** It is resolved for you: from a
version request header the manifest already sends (GitHub's
`X-GitHub-Api-Version` above), else from the version segment of `base_url`
(`https://api.stripe.com/v1` → `v1`). Reading the pin from the header that
enforces it means the watched value cannot drift from the one in use. Set
`api_version` explicitly only for a vendor whose version is neither sent nor
in the URL.

**Resolve the probe to the vendor's whole supported-version list where you
can** — an empty `pointer` passes the document straight through. That list is
what separates the two situations worth telling apart:

| Vendor state | Severity |
|---|---|
| Our pinned version is the newest supported | `info` |
| A newer version exists, ours still supported | `warn` |
| Our pinned version is no longer listed | `critical` |

A `header` probe, or a `pointer` that narrows to a single value, yields only
what the vendor serves *now*. That cannot establish whether our version is
still accepted, so a mismatch there is capped at `warn`. `critical` is
reserved for evidence of actual breakage — reporting a healthy connector as
critical trains everyone to ignore the alert that matters.

**`spec_url` comparison is shape-based, and the prefix can come from either
side.** All `{placeholders}` collapse to `{}`, because the name inside the
braces is each author's choice — GitHub's spec calls our
`/users/{owner}/repos` endpoint `/users/{username}/repos`. Then the two base
prefixes are reconciled, and vendors split evenly on where theirs lives:

- **Swagger 2** carries it in `basePath`, with relative paths. Slack:
  `basePath: "/api"` + `/users.list`. Mailchimp: `/3.0` + `/lists`.
- **OpenAPI 3** carries it in `servers[].url`, and the paths hold whatever
  remains. Twilio: server `https://api.twilio.com` + `/2010-04-01/...`.
  Stripe: server `https://api.stripe.com/` + `/v1/customers`.

Our side contributes the path component of `base_url`. Get this wrong in
either direction and every endpoint reports as deleted, every day: prepending
our prefix unconditionally broke Slack and Mailchimp, omitting it broke
Stripe. Verify a new `spec_url` against `declared_paths()` before committing
it.

**YAML specs work.** JSON is tried first, then `yaml.safe_load` — Asana,
Intercom and Microsoft Graph publish YAML only. Anything that parses to
something other than a mapping is treated as unparseable, which matters
because YAML happily reads an HTML error page as a plain string. An
unparseable spec degrades to fingerprint-only: movement is still detected,
but no per-endpoint claim is made.

**`changelog_url` must be a feed, not a web page.** The check fingerprints the
document, so an HTML changelog page reports "changed" on every run as its
markup, timestamps and embedded tokens churn. Point it at RSS/Atom, or leave
it out.

**No credentials, ever.** All three probes are unauthenticated by design, so
they run unattended for every connector. A version only visible on an
authenticated response — Stripe's dated `Stripe-Version`, for instance —
arrives instead through the passive detector: `Deprecation`, `Sunset` and
version headers are harvested from responses the product already received,
which costs no request and also covers your own internal APIs. See
`backend/revoluzen_flow/connectors/source_watch.py`.

Read the current state at `GET /api/connectors/source-watch`. That endpoint
makes no outbound call — probing a third party happens on a maintainer's
schedule or an operator's instruction, not because someone opened a page.

A connector with no `source_watch` block is listed under `unwatched` rather
than being assumed healthy: silence from something nobody watches is not good
news.

---

## See also

- [extend/build-a-connector.md](extend/build-a-connector.md) — end-to-end tutorial, including hand-authoring
- [api-explorer.md](api-explorer.md) — the Explorer surface in full
- [connectors.md](connectors.md) — the shipped catalog and cert-matrix status
