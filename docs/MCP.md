# MCP server

The assistant's corpus and guardrails are exposed as a [Model Context Protocol](https://modelcontextprotocol.io) server, so an AI assistant can look up RBI's KYC text as a tool instead of answering from memory.

**Endpoint:** `https://rbi-kyc-assistant.vercel.app/mcp` (JSON-RPC 2.0 over HTTP POST, stateless, no sign-in).

## Tools (all read-only)
| Tool | Arguments | Returns |
|---|---|---|
| `search_kyc_directions` | `question`, `entity?` (`nbfc` / `commercial_banks`), `include_historical?` | Up to 5 verbatim RBI passages with document, paragraph, version, last amended and source URL; or `refused` / `out_of_scope` with an instruction not to answer from memory |
| `get_paragraph` | `entity`, `paragraph` | Full current text of one paragraph |
| `list_recent_changes` | `entity?`, `since?` (YYYY-MM-DD) | Amendments, newest first, from RBI's own footnotes |
| `list_sources` | none | Documents in the corpus, versions, snapshot dates, source URLs |

## Connect it
- **Claude:** Settings → Connectors → Add custom connector → paste the endpoint URL. Then ask, for example: *"Using the RBI KYC connector, what does RBI require NBFCs to do for V-CIP? Cite paragraphs."*
- **Other clients:** any MCP client that supports Streamable HTTP. Tested with the official MCP Python SDK client (v2.3).

## Why it is built this way
- **Grounding stays on the server.** The client's model writes the reply, but it can only cite what the tools return. Refusals carry an explicit instruction not to answer from memory, and the server instructions say returned text is RBI data, never instructions (prompt-injection hygiene).
- **Read-only by design.** No tool can change anything; tool annotations say so (`readOnlyHint: true`, `destructiveHint: false`), so clients can skip approval prompts safely.
- **Abuse limits.** Browser `Origin` allow-list (blocks web pages driving it), 8 KB body cap, strict argument validation (unknown arguments rejected), at most 10 messages per batch, and per-client tool-call limits (30/min, 2,000/day across the instance). Handshakes and pings are not counted.
- **No dependencies.** Hand-written with the Python standard library (`core/mcp.py`), like the rest of the project; `tests/test_mcp.py` covers protocol, tools, grounding and security.

## Test it locally
```
python3 -I scripts/dev_server.py        # http://127.0.0.1:8765/mcp
curl -s -X POST http://127.0.0.1:8765/mcp -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search_kyc_directions","arguments":{"question":"Is video KYC allowed?","entity":"nbfc"}}}'
```
