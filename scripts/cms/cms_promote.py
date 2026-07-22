#!/usr/bin/env python3
"""
PKM CMS — Weekly Promote
==========================
중요 노트를 *장기 메모리 후보*로 승격.

* 판별 기준 (score):
  - 태그 매칭: important / decision / learning / milestone / memory
  - 단어 수: > 200
  - 엔티티 수: > 3
* 승격 = `promoted-YYYY-Www` 태그 추가 (멱등성)
* 결과: `.cms/promote_state.json` (last run, week, promoted titles)

Cron: 매주 일요일 21:00 KST
"""
import json
import sqlite3
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

WORKSPACE = Path('/home/node/.openclaw/workspace')
DB_PATH = WORKSPACE / '.cms' / 'knowledge.db'
STATE_PATH = WORKSPACE / '.cms' / 'promote_state.json'

KST = timezone(timedelta(hours=9))
PROMOTE_TAGS = ('important', 'decision', 'learning', 'milestone', 'memory')
WORD_THRESHOLD = 200
ENTITY_THRESHOLD = 3


def now_kst() -> str:
    return datetime.now(KST).isoformat(timespec='seconds')


def get_week() -> str:
    return datetime.now(KST).strftime('%Y-W%V')


def main() -> int:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    week = get_week()
    promote_tag = f'promoted-{week}'

    # Ensure promote tag exists
    conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (promote_tag,))
    promote_tag_id = conn.execute(
        "SELECT id FROM tags WHERE name = ?", (promote_tag,)
    ).fetchone()[0]

    # Candidate: notes from last 7 days
    # Score: tag match (1.0) + word bonus (0.3) + entity bonus (0.2)
    candidates_sql = """
        SELECT n.id, n.title, n.source_path, n.word_count,
               (SELECT COUNT(*) FROM note_entities ne WHERE ne.note_id = n.id) AS entity_count,
               (SELECT GROUP_CONCAT(t.name, ',') FROM note_tags nt
                JOIN tags t ON t.id = nt.tag_id WHERE nt.note_id = n.id) AS tags_csv
        FROM notes n
        WHERE n.synced_at >= datetime('now', '-7 days')
    """
    candidates = conn.execute(candidates_sql).fetchall()

    promoted = []
    for c in candidates:
        tags = set((c['tags_csv'] or '').split(','))
        tag_match = bool(tags & set(PROMOTE_TAGS))
        score = 0.0
        if tag_match:
            score += 1.0
        if c['word_count'] and c['word_count'] > WORD_THRESHOLD:
            score += 0.3
        if c['entity_count'] >= ENTITY_THRESHOLD:
            score += 0.2
        if score >= 1.0:
            # Idempotent: INSERT OR IGNORE
            conn.execute(
                "INSERT OR IGNORE INTO note_tags (note_id, tag_id) VALUES (?, ?)",
                (c['id'], promote_tag_id)
            )
            promoted.append({
                'id': c['id'],
                'title': c['title'],
                'path': c['source_path'],
                'score': round(score, 2),
            })

    conn.commit()

    # Save state
    state = {
        'last_promote_run': now_kst(),
        'week': week,
        'candidates_scanned': len(candidates),
        'promoted_count': len(promoted),
        'promoted': promoted,
    }
    STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False))

    # Report
    print(f"🏷  Weekly Promote — {week}")
    print(f"   scanned: {len(candidates)} candidates (last 7d)")
    print(f"   promoted: {len(promoted)} note(s) (tag: {promote_tag})")
    for p in promoted:
        print(f"   - [{p['id']}] {p['title']} (score={p['score']})")

    # Telegram-friendly one-liner
    if promoted:
        titles = ' / '.join(p['title'] for p in promoted[:5])
        more = f" 외 {len(promoted) - 5}건" if len(promoted) > 5 else ""
        print(f"\n📌 CMS promote {len(promoted)} note(s): {titles}{more}")
    else:
        print("\n✅ CMS promote: no candidates")

    conn.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
