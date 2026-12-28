"""OpenAPI / Swagger -> Revoluzen Flow REST connector manifest (DRAFT).

Turns an OpenAPI 3 or Swagger 2 spec into a draft manifest for the
manifest-driven REST framework (``rest_framework.py``), so the long tail of
REST APIs becomes a paste-a-spec operation instead of a hand-written
connector. This is the scaling lesson: a connector FACTORY, not hand-written
connectors.

The output is a DRAFT — the auth params and stream `data_path` usually need a
human pass + a live test before it ships. Query and path parameters become
connector params, and common paging is declared; paging the draft cannot
follow is reported through ``warnings``. Pure function, no
network: the caller fetches the spec (SSRF-guarded) and passes the parsed
dict here. The emitted auth blocks match ``_build_auth_headers`` exactly.
"""
from __future__ import annotations

import re
from typing import Any

from revoluzen_flow.connectors.openapi_security import normalize_security


def _slug(s: str) -> str:
    out = re.sub(r"[^a-z0-9]+", "_", (s or "").strip().lower()).strip("_")
    return out or "api"


def _auth_from_spec(spec: dict) -> tuple[dict, list[dict]]:
    """Declarations alone do not require authentication; security does."""
    return normalize_security(spec, spec.get("security", []))


def _base_url(spec: dict) -> str:
    servers = spec.get("servers")
    if isinstance(servers, list) and servers and isinstance(servers[0], dict) and servers[0].get("url"):
        return str(servers[0]["url"]).rstrip("/")
    host = spec.get("host")
    if host:
        scheme = (spec.get("schemes") or ["https"])[0]
        return f"{scheme}://{host}{spec.get('basePath', '') or ''}".rstrip("/")
    return ""


# Fields that describe a page of results rather than a record.
_ENVELOPE_FIELDS = frozenset({
    "total", "total_count", "totalcount", "count", "size", "length",
    "page", "page_size", "pagesize", "per_page", "perpage", "page_count", "pagecount",
    "limit", "offset", "next", "next_page", "nextpage", "previous", "prev",
    "cursor", "next_cursor", "nextcursor", "has_more", "hasmore",
    "links", "_links", "meta", "metadata", "paging", "pagination",
    "status", "success", "message", "error", "errors",
})


def _resolve(spec: dict, schema: Any) -> dict:
    """Follow local $refs, so a schema defined under components reads like an inline one."""
    for _ in range(8):
        ref = schema.get("$ref") if isinstance(schema, dict) else None
        if not isinstance(ref, str) or not ref.startswith("#/"):
            break
        node: Any = spec
        for part in ref[2:].split("/"):
            node = node.get(part.replace("~1", "/").replace("~0", "~")) if isinstance(node, dict) else None
        schema = node
    return schema if isinstance(schema, dict) else {}


def _rows_path(spec: dict, operation: dict) -> str:
    """Where the records are in a successful reply, when the spec makes that clear.

    Many APIs wrap their list, as in {"items": [...], "total": 6}. With no path,
    that whole reply becomes one row. It only counts as a wrapper when one list
    sits beside nothing but paging details: {"id": 7, "lines": [...]} is a single
    record that happens to contain a list, and stays one row.
    """
    schema = _reply_schema(spec, operation)

    path: list[str] = []
    for _ in range(3):
        properties = schema.get("properties")
        if schema.get("type") == "array" or not isinstance(properties, dict):
            break
        body = {name: _resolve(spec, prop) for name, prop in properties.items() if name.lower() not in _ENVELOPE_FIELDS}
        if len(body) != 1:
            return ""
        name, schema = next(iter(body.items()))
        path.append(name)
    return ".".join(path) if schema.get("type") == "array" else ""


# ─────────────────────── Request parameters + paging ───────────────────────
#
# A generated connector used to carry no query parameters and no paging, so a
# list endpoint read its first page only and a value typed on the step (say
# `limit`) went nowhere. The draft now declares each operation's query and
# path parameters as connector params, and recognises the common ways an API
# pages. When it cannot tell, it says so in the draft's warnings.

# Lower-cased parameter names, by role.
_OFFSET_NAMES = ("offset", "skip", "$skip", "start", "start_index", "startindex")
_LIMIT_NAMES = ("limit", "page_size", "pagesize", "per_page", "perpage", "size",
                "count", "$top", "top", "max_results", "maxresults", "page_limit")
_PAGE_NAMES = ("page", "page_number", "pagenumber", "page_no", "pageno", "page_index")
_CURSOR_NAMES = ("cursor", "page_token", "pagetoken", "next_token", "nexttoken",
                 "continuation", "continuation_token", "continuationtoken", "after",
                 "marker", "$skiptoken", "skiptoken")
# Reply fields that carry the next page's cursor, or the next page's address.
_CURSOR_FIELDS = ("next_cursor", "nextcursor", "next_page_token", "nextpagetoken",
                  "next_token", "nexttoken", "continuation_token", "continuationtoken",
                  "end_cursor", "endcursor", "next_marker", "nextmarker", "cursor", "after")
_NEXT_URL_FIELDS = ("next", "next_url", "nexturl", "next_page_url", "nextpageurl",
                    "next_page_uri", "nextpageuri", "next_link", "nextlink",
                    "@odata.nextlink", "nextrecordsurl", "href")
# Objects inside a reply where paging details usually sit.
_PAGING_HOLDERS = ("meta", "metadata", "paging", "pagination", "page", "links", "_links",
                   "response_metadata", "cursor", "next")
# Step settings the node itself uses; an API parameter may not take these names.
_RESERVED_PARAM_NAMES = frozenset({"connector_id", "stream", "credential_id", "auth_alternative"})
# Generated drafts read up to this many pages before failing loudly.
DRAFT_MAX_PAGES = 500


def _operation_parameters(spec: dict, path_item: dict, operation: dict) -> list[dict]:
    """The operation's parameters, path-level ones included; the operation's win on a clash."""
    merged: dict[tuple[str, str], dict] = {}
    for source in (path_item.get("parameters"), operation.get("parameters")):
        for raw in source if isinstance(source, list) else []:
            param = _resolve(spec, raw)
            name, where = param.get("name"), param.get("in")
            if isinstance(name, str) and name and where in ("query", "path"):
                merged[(where, name)] = param
    return list(merged.values())


def _param_schema(spec: dict, param: dict) -> dict:
    """OpenAPI 3 keeps type/default under ``schema``; Swagger 2 keeps them on the parameter."""
    schema = _resolve(spec, param.get("schema")) if param.get("schema") is not None else {}
    return schema or param


def _reply_schema(spec: dict, operation: dict) -> dict:
    responses = operation.get("responses")
    reply = _resolve(spec, (responses or {}).get("200")) if isinstance(responses, dict) else {}
    content = reply.get("content") if isinstance(reply.get("content"), dict) else {}
    media = content.get("application/json") or next(iter(content.values()), {})
    return _resolve(spec, (media or {}).get("schema") or reply.get("schema"))


def _reply_fields(spec: dict, schema: dict, prefix: str = "", depth: int = 0) -> dict[str, dict]:
    """Dotted path → schema for the reply's top-level fields and its paging holders."""
    out: dict[str, dict] = {}
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        return out
    for name, prop in properties.items():
        prop = _resolve(spec, prop)
        path = f"{prefix}{name}"
        out[path] = prop
        if depth < 2 and name.lower() in _PAGING_HOLDERS and isinstance(prop.get("properties"), dict):
            out.update(_reply_fields(spec, prop, f"{path}.", depth + 1))
    return out


def _find(params: list[dict], names: tuple[str, ...]) -> dict | None:
    by_name = {str(p["name"]).lower(): p for p in params if p.get("in") == "query"}
    return next((by_name[n] for n in names if n in by_name), None)


def _page_size(spec: dict, size_param: dict | None) -> int:
    """The spec's default page size, kept within its stated maximum; 100 when it gives none."""
    schema = _param_schema(spec, size_param) if size_param else {}
    try:
        size = int(schema.get("default") or 100)
    except (TypeError, ValueError):
        size = 100
    try:
        maximum = int(schema["maximum"]) if schema.get("maximum") is not None else None
    except (TypeError, ValueError):
        maximum = None
    if maximum and maximum > 0:
        size = min(size, maximum)
    return max(size, 1)


def _detect_paging(
    spec: dict, operation: dict, params: list[dict], data_path: str,
) -> tuple[dict | None, set[str], str | None]:
    """How this operation pages: (pagination block, params the runtime sets itself, warning).

    The runtime fills the offset / page / cursor parameter on every request, so
    those are not exposed on the step. The page-size parameter stays visible:
    a value set on the step becomes the page size, and every page is still read.
    """
    limit = _find(params, _LIMIT_NAMES)
    offset = _find(params, _OFFSET_NAMES)
    page = _find(params, _PAGE_NAMES)
    cursor = _find(params, _CURSOR_NAMES)
    fields = _reply_fields(spec, _reply_schema(spec, operation))
    lowered = {path.lower(): path for path in fields}
    reply_headers = {}
    responses = operation.get("responses")
    if isinstance(responses, dict):
        reply = _resolve(spec, responses.get("200"))
        reply_headers = {str(k).lower() for k in (reply.get("headers") or {})}

    def scalar(path: str) -> bool:
        prop = fields[path]
        return path != data_path and str(prop.get("type") or "string") == "string" and not prop.get("properties")

    def field(names: tuple[str, ...]) -> str | None:
        # Prefer a field at the top of the reply, then inside a paging holder.
        for name in names:
            if name in lowered and scalar(lowered[name]):
                return lowered[name]
        for name in names:
            for low, path in lowered.items():
                if low.endswith("." + name) and scalar(path):
                    return path
        return None

    base = {"max_pages": DRAFT_MAX_PAGES}
    if offset is not None and limit is not None:
        return ({"type": "offset_limit", "offset_param": offset["name"], "limit_param": limit["name"],
                 "page_size": _page_size(spec, limit), **base}, {offset["name"]}, None)
    if page is not None:
        page_schema = _param_schema(spec, page)
        zero_based = page_schema.get("default") in (0, "0") or page_schema.get("minimum") in (0, "0")
        block = {"type": "page_number", "page_param": page["name"], "start_page": 0 if zero_based else 1,
                 "page_size_param": limit["name"] if limit else "", "page_size": _page_size(spec, limit), **base}
        return block, {page["name"]}, None
    if cursor is not None:
        cursor_field = field(_CURSOR_FIELDS)
        if cursor_field:
            return ({"type": "cursor", "cursor_param": cursor["name"], "cursor_field": cursor_field, **base},
                    {cursor["name"]}, None)
    next_url = field(_NEXT_URL_FIELDS)
    if next_url:
        return {"type": "url", "next_url_path": next_url, **base}, set(), None
    if "link" in reply_headers:
        return {"type": "link_header", **base}, set(), None

    hints = [p["name"] for p in (limit, offset, cursor) if p is not None]
    hints += [path for path in fields if path.split(".")[-1].lower() in ("has_more", "hasmore", "total", "total_count", "next_cursor", "nextcursor")]
    if not hints:
        return None, set(), None
    return None, set(), (
        "may return its results in pages ({}), but the draft could not tell how to ask for the next page, "
        "so a run reads the first page only. Add a pagination block to this stream before relying on it."
    ).format(", ".join(hints[:3]))


def _safe_param_name(raw: str, taken: set[str]) -> str:
    """A step-setting name for an API parameter: letters, digits and underscores, never a reserved name."""
    name = re.sub(r"[^A-Za-z0-9_]+", "_", raw).strip("_") or "param"
    if name[0].isdigit():
        name = f"p_{name}"
    if name in _RESERVED_PARAM_NAMES or name in taken:
        name = f"q_{name}"
    return name


def manifest_from_openapi(
    spec: Any, *, connector_id: str | None = None,
    base_url: str | None = None, max_streams: int = 50,
    warnings: list[str] | None = None,
) -> dict:
    """Parse an OpenAPI 3 / Swagger 2 spec into a draft manifest dict.

    GET operations become read streams (the framework is source-focused). Each
    operation's query and path parameters become connector params the step can
    set, and common paging (offset/limit, page numbers, cursors, next links,
    Link headers) is declared so a run reads every page. Pass ``warnings`` to
    collect what a person should check before relying on the draft.
    Raises ValueError on a non-object spec.
    """
    if not isinstance(spec, dict):
        raise ValueError("OpenAPI spec must be a JSON object")
    info = spec.get("info") or {}
    title = str(info.get("title") or "API")
    auth, params = _auth_from_spec(spec)
    parameter_map = {p["name"]: p for p in params}
    auth_names = set(parameter_map)
    # API parameter (where, original name) → its step-setting name, shared by every stream.
    request_names: dict[tuple[str, str], str] = {}

    streams: list[dict] = []
    seen: set[str] = set()
    for path, methods in (spec.get("paths") or {}).items():
        if not isinstance(methods, dict):
            continue
        get = methods.get("get")
        if not isinstance(get, dict):
            continue
        base = get.get("operationId") or path.strip("/").replace("/", "_") or "root"
        name = _slug(base)
        if name in seen:
            name = _slug(f"{base}_{path}")
        if not name or name in seen:
            continue
        seen.add(name)
        operation_auth, operation_params = normalize_security(spec, get.get("security", spec.get("security", [])))
        parameter_map.update({p["name"]: p for p in operation_params})
        auth_names.update(p["name"] for p in operation_params)

        rows = _rows_path(spec, get)
        api_params = _operation_parameters(spec, methods, get)
        pagination, runtime_set, warning = _detect_paging(spec, get, api_params, rows)
        if warning and warnings is not None:
            warnings.append(f"Stream '{name}' ({path}) {warning}")

        # A key sent in the query string is filled from the sign-in settings already.
        auth_query = {
            str(scheme.get("key_name"))
            for option in operation_auth.get("alternatives", [])
            for scheme in option.get("schemes", [])
            if scheme.get("location") == "query"
        }
        query: dict[str, str] = {}
        stream_path = path
        for api_param in api_params:
            original, where = api_param["name"], api_param["in"]
            if where == "query" and (original in runtime_set or original in auth_query):
                continue
            key = (where, original)
            if key not in request_names:
                request_names[key] = _safe_param_name(original, set(parameter_map) | {n for n in request_names.values()})
            param_name = request_names[key]
            if where == "query":
                query[original] = f"{{{param_name}}}"
            else:
                stream_path = stream_path.replace(f"{{{original}}}", f"{{{param_name}}}")
            schema = _param_schema(spec, api_param)
            required = bool(api_param.get("required")) or where == "path"
            entry = parameter_map.get(param_name)
            if entry is None:
                label = original if where == "query" else f"{original} (in the path)"
                if pagination and original == pagination.get("limit_param", pagination.get("page_size_param")):
                    label = f"{original} (page size; every page is read)"
                entry = {"name": param_name, "label": label[:80], "in": where, "streams": [],
                         "required": required}
                description = str(api_param.get("description") or schema.get("description") or "").strip()
                if description:
                    entry["description"] = description[:200]
                if schema.get("default") is not None and not isinstance(schema.get("default"), (dict, list)):
                    default = schema["default"]
                    entry["default"] = str(default).lower() if isinstance(default, bool) else str(default)
                if isinstance(schema.get("enum"), list) and schema["enum"]:
                    entry["options"] = [str(v) for v in schema["enum"][:50]]
                parameter_map[param_name] = entry
            else:
                # Shared by several streams: required only where every one needs it.
                entry["required"] = bool(entry.get("required")) and required
            entry["streams"].append(name)

        streams.append({
            "name": name,
            "label": str(get.get("summary") or name)[:60],
            "path": stream_path,
            "method": "GET",
            "auth": operation_auth,
            **({"query": query} if query else {}),
            **({"data_path": rows} if rows else {}),
            **({"pagination": pagination} if pagination else {}),
        })
        if len(streams) >= max_streams:
            break

    return {
        "id": _slug(connector_id or title),
        "name": title,
        "description": str(info.get("description") or "")[:200],
        "category": "saas",
        "tier": "generated",  # never auto-ships at Certified — needs review + test
        "base_url": (base_url or _base_url(spec)).rstrip("/"),
        "auth": auth,
        "params": list(parameter_map.values()),
        "streams": streams,
    }
