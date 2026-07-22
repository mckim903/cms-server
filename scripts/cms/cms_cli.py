#!/usr/bin/env python3
"""
PKM CMS v1 — CLI
================

Usage:
  cms sync                  Run sync (idempotent)
  cms list [--days N]       List recent notes
  cms search <query>        Full-text search (FTS5)
  cms stats                 Show DB stats
  cms state                 Show sync state
  cms tag <name>            Show notes with tag
  cms recent [--days N]     Show recent notes
  cms log                   Show sync log
"""

import sys
import sqlite3
import argparse
from pathlib import Path

WORKSPACE = Path('/home/node/.openclaw/workspace')
DB_PATH = WORKSPACE / '.cms' / 'knowledge.db'
STATE_PATH = WORKSPACE / '.cms' / 'state.json'


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def cmd_sync(args):
    import subprocess
    r = subprocess.run(
        ['python3', str(WORKSPACE / 'scripts/cms/sync.py')],
        cwd=WORKSPACE
    )
    sys.exit(r.returncode)


def cmd_list(args):
    days = args.days or 30
    conn = get_conn()
    rows = conn.execute(
        """SELECT id, source_path, title, word_count, synced_at
           FROM notes
           WHERE synced_at >= datetime('now', ?)
           ORDER BY synced_at DESC""",
        (f'-{days} days',)
    ).fetchall()
    print(f"📚 {len(rows)} notes (last {days} days)")
    for r in rows:
        print(f"  [{r['id']:3d}] {r['synced_at'][:16]} | {r['title'][:50]}")
        print(f"        {r['source_path']} ({r['word_count']} words)")
    conn.close()


def cmd_search(args):
    query = ' '.join(args.query)
    conn = get_conn()
    rows = conn.execute(
        """SELECT n.id, n.source_path, n.title, snippet(notes_fts, 1, '«', '»', '…', 30) AS snip
           FROM notes_fts
           JOIN notes n ON n.id = notes_fts.rowid
           WHERE notes_fts MATCH ?
           ORDER BY rank
           LIMIT ?""",
        (query, args.limit or 10)
    ).fetchall()
    print(f"🔍 Search: '{query}' → {len(rows)} results")
    for r in rows:
        print(f"\n  [{r['id']:3d}] {r['title'][:60]}")
        print(f"        {r['source_path']}")
        print(f"        {r['snip']}")
    conn.close()


def cmd_stats(args):
    conn = get_conn()
    n = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
    t = conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0]
    e = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    e_by_type = conn.execute(
        "SELECT type, COUNT(*) c FROM entities GROUP BY type"
    ).fetchall()
    runs = conn.execute("SELECT COUNT(*), MAX(started_at) FROM sync_log").fetchone()
    print(f"📊 PKM CMS Stats")
    print(f"   Notes:    {n}")
    print(f"   Tags:     {t}")
    print(f"   Entities: {e}")
    if e_by_type:
        print(f"   Entities by type:")
        for r in e_by_type:
            print(f"     - {r['type']}: {r['c']}")
    print(f"   Sync runs: {runs[0]} (last: {runs[1] or 'never'})")
    if STATE_PATH.exists():
        import json
        s = json.loads(STATE_PATH.read_text())
        print(f"   Last successful: {s.get('last_successful_run')}")
        print(f"   Total synced:    {s.get('total_synced')}")
    conn.close()


def cmd_state(args):
    if not STATE_PATH.exists():
        print("❌ state.json not found")
        return
    import json
    s = json.loads(STATE_PATH.read_text())
    print(f"🗂  Sync State")
    print(f"   last_successful_run: {s.get('last_successful_run')}")
    print(f"   last_run_status:     {s.get('last_run_status')}")
    print(f"   last_error:          {s.get('last_error')}")
    print(f"   total_runs:          {s.get('total_runs')}")
    print(f"   total_synced:        {s.get('total_synced')}")
    print(f"   tracked files:       {len(s.get('source_hashes', {}))}")


def cmd_tag(args):
    name = args.name
    conn = get_conn()
    rows = conn.execute(
        """SELECT n.id, n.source_path, n.title, n.synced_at
           FROM notes n
           JOIN note_tags nt ON nt.note_id = n.id
           JOIN tags t ON t.id = nt.tag_id
           WHERE t.name = ?
           ORDER BY n.synced_at DESC""",
        (name,)
    ).fetchall()
    print(f"🏷  Tag #{name}: {len(rows)} notes")
    for r in rows:
        print(f"  [{r['id']:3d}] {r['title'][:60]} ({r['source_path']})")
    conn.close()


def cmd_recent(args):
    days = args.days or 7
    conn = get_conn()
    rows = conn.execute(
        """SELECT id, source_path, title, word_count, synced_at
           FROM notes
           WHERE synced_at >= datetime('now', ?)
           ORDER BY synced_at DESC""",
        (f'-{days} days',)
    ).fetchall()
    print(f"📅 Recent {days} days: {len(rows)} notes")
    for r in rows:
        print(f"  [{r['id']:3d}] {r['synced_at'][:16]} | {r['title'][:50]}")
    conn.close()


def cmd_log(args):
    conn = get_conn()
    rows = conn.execute(
        """SELECT id, started_at, finished_at, status, files_seen,
                  files_synced, files_skipped, error_message
           FROM sync_log ORDER BY id DESC LIMIT ?""",
        (args.limit or 10,)
    ).fetchall()
    print(f"📋 Sync Log (last {args.limit or 10} runs)")
    for r in rows:
        print(f"  [{r['id']:3d}] {r['started_at'][:19]} | {r['status']:8s} | "
              f"seen={r['files_seen']} synced={r['files_synced']} skipped={r['files_skipped']}")
        if r['error_message']:
            print(f"        error: {r['error_message']}")
    conn.close()


def main():
    parser = argparse.ArgumentParser(description='PKM CMS CLI')
    sub = parser.add_subparsers(dest='cmd', required=True)

    sub.add_parser('sync').set_defaults(func=cmd_sync)

    p = sub.add_parser('list')
    p.add_argument('--days', type=int)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser('search')
    p.add_argument('query', nargs='+')
    p.add_argument('--limit', type=int)
    p.set_defaults(func=cmd_search)

    sub.add_parser('stats').set_defaults(func=cmd_stats)
    sub.add_parser('state').set_defaults(func=cmd_state)

    p = sub.add_parser('tag')
    p.add_argument('name')
    p.set_defaults(func=cmd_tag)

    p = sub.add_parser('recent')
    p.add_argument('--days', type=int)
    p.set_defaults(func=cmd_recent)

    p = sub.add_parser('log')
    p.add_argument('--limit', type=int)
    p.set_defaults(func=cmd_log)

    args = parser.parse_args()
    args.func(args)


if __name__ == '__main__':
    main()
