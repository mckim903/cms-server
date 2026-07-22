#!/usr/bin/env python3
"""
PKM CMS — Daily Evolve (Fold)
==============================
최근 N일 노트를 *주간 요약*으로 자동 fold.

* 입력: 최근 7일 노트 (DB)
* 출력: `.cms/folds/YYYY-Www.md` (마크다운 요약)
* 부가: 모든 노트에 `folded-YYYY-Www` 태그 추가 (멱등성)
* 결과: `.cms/evolve_state.json`

Cron: 매일 23:50 KST
"""
import json
import sqlite3
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

WORKSPACE = Path('/home/node/.openclaw/workspace')
DB_PATH = WORKSPACE / '.cms' / 'knowledge.db'
FOLDS_DIR = WORKSPACE / '.cms' / 'folds'
STATE_PATH = WORKSPACE / '.cms' / 'evolve_state.json'

KST = timezone(timedelta(hours=9))
LOOKBACK_DAYS = 7
SNIPPET_LEN = 200


def now_kst() -> str:
    return datetime.now(KST).isoformat(timespec='seconds')


def get_week() -> str:
    return datetime.now(KST).strftime('%Y-W%V')


def main() -> int:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    week = get_week()
    FOLDS_DIR.mkdir(parents=True, exist_ok=True)
    fold_path = FOLDS_DIR / f"{week}.md"
    fold_tag = f'folded-{week}'

    # Read notes from last N days
    notes = conn.execute(
        """SELECT id, source_path, title, body_md, word_count, synced_at
           FROM notes
           WHERE synced_at >= datetime('now', ?)
           ORDER BY synced_at DESC""",
        (f'-{LOOKBACK_DAYS} days',),
    ).fetchall()

    if not notes:
        print("📭 No notes in last 7 days — skip")
        return 0

    # Tags by note
    tags_map = {}
    for r in conn.execute(
        """SELECT nt.note_id, t.name
           FROM note_tags nt JOIN tags t ON t.id = nt.tag_id"""
    ).fetchall():
        tags_map.setdefault(r['note_id'], []).append(r['name'])

    # Entities by note
    entity_map = {}
    for r in conn.execute(
        """SELECT ne.note_id, e.type, e.name
           FROM note_entities ne JOIN entities e ON e.id = ne.entity_id"""
    ).fetchall():
        entity_map.setdefault(r['note_id'], []).append(f"{r['type']}:{r['name']}")

    # Build markdown fold
    lines = [
        f"# Weekly Fold — {week}",
        f"",
        f"Generated: {now_kst()}",
        f"Period: last {LOOKBACK_DAYS} days",
        f"Notes: {len(notes)}",
        f"Total words: {sum(n['word_count'] or 0 for n in notes)}",
        f"",
        f"---",
        f"",
    ]

    # Group by tag
    tag_groups = {}
    for n in notes:
        for tag in tags_map.get(n['id'], []):
            tag_groups.setdefault(tag, []).append(n)

    if tag_groups:
        lines.append(f"## 🏷  By Tag\n")
        for tag in sorted(tag_groups.keys()):
            lines.append(f"### #{tag} ({len(tag_groups[tag])})")
            for n in tag_groups[tag]:
                lines.append(f"- [{n['id']}] {n['title']} (`{n['source_path']}`)")
            lines.append("")

    # All notes detail
    lines.append(f"## 📚 All Notes\n")
    for n in notes:
        tags = tags_map.get(n['id'], [])
        entities = entity_map.get(n['id'], [])
        body = (n['body_md'] or '')[:SNIPPET_LEN].replace('\n', ' ').strip()
        lines.append(f"### [{n['id']}] {n['title']}")
        lines.append(f"- Path: `{n['source_path']}`")
        lines.append(f"- Tags: {', '.join(f'`{t}`' for t in tags) if tags else '(none)'}")
        if entities:
            lines.append(f"- Entities: {', '.join(f'`{e}`' for e in entities[:5])}")
        lines.append(f"- Words: {n['word_count']} | Synced: {n['synced_at']}")
        lines.append(f"")
        lines.append(f"> {body}{'...' if len(n['body_md'] or '') > SNIPPET_LEN else ''}")
        lines.append(f"")

    fold_path.write_text("\n".join(lines), encoding='utf-8')

    # Add fold tag to all notes (idempotent)
    conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (fold_tag,))
    fold_tag_id = conn.execute(
        "SELECT id FROM tags WHERE name = ?", (fold_tag,)
    ).fetchone()[0]
    for n in notes:
        conn.execute(
            "INSERT OR IGNORE INTO note_tags (note_id, tag_id) VALUES (?, ?)",
            (n['id'], fold_tag_id)
        )
    conn.commit()

    # Save state
    state = {
        'last_evolve_run': now_kst(),
        'week': week,
        'fold_path': str(fold_path),
        'folded_count': len(notes),
        'total_words': sum(n['word_count'] or 0 for n in notes),
        'tag_groups': len(tag_groups),
    }
    STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False))

    # Report
    print(f"📚 Daily Evolve — {week}")
    print(f"   folded: {len(notes)} note(s) → {fold_path.name}")
    print(f"   tag groups: {len(tag_groups)}")
    print(f"   total words: {state['total_words']}")

    # Telegram one-liner
    if notes:
        print(f"\n📦 CMS evolved {len(notes)} note(s) → {week}.md")

    conn.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
