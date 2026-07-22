#!/usr/bin/env python3
"""
PKM CMS MCP Server — manual JSON-RPC 2.0 implementation
=========================================================
No external dependencies. Pure Python stdio JSON-RPC 2.0 server
implementing MCP (Model Context Protocol) for PKM CMS.

Tools exposed:
  - cms_search(query, limit=10)         FTS5 full-text search (Korean tokenizer)
  - cms_recent(days=7, limit=20)        Recent notes
  - cms_get_note(id)                    Single note + full body
  - cms_stats()                         DB statistics
  - cms_notes_by_tag(tag)               Notes with given tag

Run via stdio:
  python3 scripts/cms/mcp_server.py

Register in openclaw.json under agents.<athena>.mcpServers:
  {
    "athena": {
      "mcpServers": {
        "pkm-cms": {
          "command": "python3",
          "args": ["/home/node/.openclaw/workspace/scripts/cms/mcp_server.py"]
        }
      }
    }
  }
"""

import sys
import json
import sqlite3
from pathlib import Path

WORKSPACE = Path('/home/node/.openclaw/workspace')
DB_PATH = WORKSPACE / '.cms' / 'knowledge.db'

SERVER_INFO = {
    "name": "pkm-cms",
    "version": "1.0.0",
}

SERVER_CAPABILITIES = {
    "tools": {},
}

TOOLS = [
    {
        "name": "cms_search",
        "description": (
            "Full-text search PKM CMS notes by query. Uses SQLite FTS5 with "
            "unicode61 tokenizer (Korean-friendly). Returns titles, paths, "
            "and snippets with «...» markers."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "Search query. Supports FTS5 syntax: words, phrases, "
                        "OR, NOT, prefix*"
                    ),
                },
                "limit": {
                    "type": "integer",
                    "description": "Max results (default 10)",
                    "default": 10,
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "cms_recent",
        "description": (
            "List recent notes from PKM CMS, sorted by sync time. "
            "Useful for context recall before starting a task."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {
                    "type": "integer",
                    "description": "Look back N days (default 7)",
                    "default": 7,
                },
                "limit": {
                    "type": "integer",
                    "description": "Max results (default 20)",
                    "default": 20,
                },
            },
        },
    },
    {
        "name": "cms_get_note",
        "description": (
            "Fetch a single note by ID, including full body markdown. "
            "Use after cms_search to retrieve complete content."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "integer",
                    "description": "Note ID (integer)",
                },
            },
            "required": ["id"],
        },
    },
    {
        "name": "cms_stats",
        "description": (
            "Get PKM CMS database statistics: total notes, tags, entities, "
            "and last successful sync timestamp."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "cms_notes_by_tag",
        "description": (
            "List all notes with a given tag, sorted by sync time. "
            "Useful for project context retrieval."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tag": {
                    "type": "string",
                    "description": "Tag name (without #)",
                },
            },
            "required": ["tag"],
        },
    },
]


# ============================================================================
# Tool implementations
# ============================================================================
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def tool_search(query: str, limit: int = 10) -> str:
    conn = get_conn()
    rows = conn.execute(
        """SELECT n.id, n.source_path, n.title, n.synced_at, n.word_count,
                  snippet(notes_fts, 1, '«', '»', '…', 30) AS snip
           FROM notes_fts
           JOIN notes n ON n.id = notes_fts.rowid
           WHERE notes_fts MATCH ?
           ORDER BY rank
           LIMIT ?""",
        (query, limit),
    ).fetchall()
    if not rows:
        return f"No results for query: {query!r}"
    lines = [f"Found {len(rows)} result(s) for {query!r}:\n"]
    for r in rows:
        lines.append(f"### [{r['id']}] {r['title']}")
        lines.append(f"- Path: {r['source_path']}")
        lines.append(f"- Synced: {r['synced_at']} | Words: {r['word_count']}")
        lines.append(f"- Snippet: {r['snip']}\n")
    return "\n".join(lines)


def tool_recent(days: int = 7, limit: int = 20) -> str:
    conn = get_conn()
    rows = conn.execute(
        """SELECT id, source_path, title, synced_at, word_count
           FROM notes
           WHERE synced_at >= datetime('now', ?)
           ORDER BY synced_at DESC
           LIMIT ?""",
        (f"-{days} days", limit),
    ).fetchall()
    if not rows:
        return f"No notes in last {days} days."
    lines = [f"Recent {len(rows)} note(s) (last {days} days):\n"]
    for r in rows:
        lines.append(
            f"- [{r['id']}] {r['title']}\n"
            f"  {r['source_path']} ({r['word_count']}w, {r['synced_at'][:16]})"
        )
    return "\n".join(lines)


def tool_get_note(id: int) -> str:
    conn = get_conn()
    row = conn.execute("SELECT * FROM notes WHERE id = ?", (id,)).fetchone()
    if not row:
        return f"Error: Note {note_id} not found"
    d = dict(row)
    body = d.get("body_md") or "(empty)"
    return (
        f"# [{d['id']}] {d['title']}\n"
        f"Path: {d['source_path']}\n"
        f"Created: {d['created_at']} | Updated: {d['updated_at']} | "
        f"Synced: {d['synced_at']}\n"
        f"Words: {d['word_count']} | Hash: {d['content_hash']}\n\n"
        f"---\n\n{body}"
    )


def tool_stats() -> str:
    conn = get_conn()
    n = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
    t = conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0]
    e = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    last = conn.execute("SELECT MAX(synced_at) FROM notes").fetchone()[0]
    return (
        "PKM CMS Statistics:\n"
        f"  Notes:    {n}\n"
        f"  Tags:     {t}\n"
        f"  Entities: {e}\n"
        f"  Last sync: {last or 'never'}"
    )


def tool_notes_by_tag(tag: str) -> str:
    conn = get_conn()
    rows = conn.execute(
        """SELECT n.id, n.source_path, n.title, n.synced_at
           FROM notes n
           JOIN note_tags nt ON nt.note_id = n.id
           JOIN tags t ON t.id = nt.tag_id
           WHERE t.name = ?
           ORDER BY n.synced_at DESC""",
        (tag,),
    ).fetchall()
    if not rows:
        return f"No notes with tag #{tag}"
    lines = [f"Notes with tag #{tag}: {len(rows)}\n"]
    for r in rows:
        lines.append(
            f"- [{r['id']}] {r['title']} ({r['source_path']}, {r['synced_at'][:16]})"
        )
    return "\n".join(lines)


TOOL_DISPATCH = {
    "cms_search": tool_search,
    "cms_recent": tool_recent,
    "cms_get_note": tool_get_note,
    "cms_stats": tool_stats,
    "cms_notes_by_tag": tool_notes_by_tag,
}


# ============================================================================
# JSON-RPC 2.0 over stdio
# ============================================================================
def handle_initialize(params):
    return (
        {
            "protocolVersion": "2024-11-05",
            "serverInfo": SERVER_INFO,
            "capabilities": SERVER_CAPABILITIES,
        },
        None,
    )


def handle_tools_list(params):
    return ({"tools": TOOLS}, None)


def handle_tools_call(params):
    name = params.get("name")
    args = params.get("arguments", {}) or {}
    if name not in TOOL_DISPATCH:
        return (
            {
                "content": [{"type": "text", "text": f"Unknown tool: {name}"}],
                "isError": True,
            },
            None,
        )
    try:
        result = TOOL_DISPATCH[name](**args)
        return (
            {
                "content": [{"type": "text", "text": result}],
                "isError": False,
            },
            None,
        )
    except Exception as e:
        return (
            {
                "content": [{"type": "text", "text": f"Error executing {name}: {e}"}],
                "isError": True,
            },
            None,
        )


METHODS = {
    "initialize": handle_initialize,
    "tools/list": handle_tools_list,
    "tools/call": handle_tools_call,
}


def send_response(msg_id, result, error=None):
    resp = {"jsonrpc": "2.0", "id": msg_id}
    if error is not None:
        resp["error"] = error
    else:
        resp["result"] = result
    sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as e:
            send_response(None, None, {"code": -32700, "message": f"Parse error: {e}"})
            continue
        method = msg.get("method")
        params = msg.get("params", {})
        msg_id = msg.get("id")
        if method not in METHODS:
            if msg_id is not None:
                send_response(
                    msg_id, None, {"code": -32601, "message": f"Method not found: {method}"}
                )
            continue
        try:
            result, error = METHODS[method](params)
            if msg_id is not None:
                send_response(msg_id, result, error)
        except Exception as e:
            if msg_id is not None:
                send_response(msg_id, None, {"code": -32603, "message": str(e)})


if __name__ == "__main__":
    main()
