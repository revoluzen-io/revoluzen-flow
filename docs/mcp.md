# Connect an AI assistant (MCP)

Flow has a built-in [Model Context Protocol](https://modelcontextprotocol.io)
server. An AI assistant that supports MCP can read your pipelines, runs,
schedules and alerts. It is read-only unless you change that.

## Set up your assistant

Start Flow first. If it runs on another port, change `8001` below.

**Claude Code**

```bash
claude mcp add --transport http revoluzen-flow http://127.0.0.1:8001/api/v1/mcp
```

**Cursor**, in `~/.cursor/mcp.json`

```json
{ "mcpServers": { "revoluzen-flow": { "url": "http://127.0.0.1:8001/api/v1/mcp" } } }
```

**VS Code**, in `.vscode/mcp.json`

```json
{ "servers": { "revoluzen-flow": { "type": "http", "url": "http://127.0.0.1:8001/api/v1/mcp" } } }
```

**Claude Desktop**, in `claude_desktop_config.json`. This needs Node.

```json
{ "mcpServers": { "revoluzen-flow": { "command": "npx", "args": ["-y", "mcp-remote", "http://127.0.0.1:8001/api/v1/mcp"] } } }
```

## Which assistants work

| Assistant | Status |
|---|---|
| Official MCP Python SDK 2.3.0 | Works. Tested on 17 December 2026 with Flow 1.0.1 from PyPI. |
| Claude Code, Cursor, VS Code | Should work. They support the same connection type, but we have not tested them yet. |
| Claude Desktop | Needs the `mcp-remote` bridge shown above. |
| Assistants that only support HTTP + SSE | Do not work. |
| Assistants in the cloud, such as claude.ai in a browser | Do not work. They cannot reach `127.0.0.1` on your computer. |

## What the assistant can do

**Read, always on.** 29 tools, for example `list_pipelines`,
`list_executions`, `list_schedules` and `list_alerts`.

**Draft, off by default.** Start Flow with `MCP_ALLOW_WRITE_TOOLS=1` to add 7
tools. They draft a pipeline, an alert rule or a connector, change a step, and
test a connection.

**Never available.** Tools that delete or publish.

## Technical details

| Item | Value |
|---|---|
| Address | `http://127.0.0.1:8001/api/v1/mcp` |
| Discovery | `GET /api/v1/mcp/discovery` |
| Transport | Streamable HTTP: JSON-RPC 2.0 over POST, with plain JSON answers |
| Protocol version | `2024-11-05` |
| Sign-in | None on a local install. On a server with sign-in, send `Authorization: Bearer <token>`. |

Known gaps:

- There is no SSE stream. A `GET` on the address returns 404, where the
  specification asks for 405.
- A notification gets `200 {}`, not `202`.
- Each tool result is cut at 8,000 characters.
