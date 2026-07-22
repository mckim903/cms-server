#!/usr/bin/env python3
"""
PKM CMS v1 — Idempotent Sync Script
====================================

멱등성 보장 5중 안전장치:
  1. state.json에 last_successful_run 기록 → 그 이후 파일만 처리
  2. 각 파일 content_hash 비교 → 동일 내용 재처리 안 함
  3. INSERT OR REPLACE (notes.source_path UNIQUE) → 중복 자동 덮어쓰기
  4. INSERT OR IGNORE (tags, note_tags, entities, note_entities) → 멱등성
  5. 실패 시 state.json last_successful_run 미갱신 → 다음 실행에서 재시도

추가 안전장치:
  - Lock file로 동시 실행 방지
  - State atomic write (write .tmp → rename)
  - Note별 commit (부분 성공 허용)
  - Sync log (DB side) — 모든 실행 이력 보존
"""

import json
import os
import sys
import fcntl
import time
import hashlib
import sqlite3
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path

# ============================================================================
# Configuration
# ============================================================================
WORKSPACE = Path('/home/node/.openclaw/workspace')
CMS_DIR = WORKSPACE / '.cms'
DB_PATH = CMS_DIR / 'knowledge.db'
STATE_PATH = CMS_DIR / 'state.json'
LOCK_PATH = CMS_DIR / 'state.lock'
SCHEMA_PATH = CMS_DIR / 'schema.sql'
MEMORY_DIR = WORKSPACE / 'memory'

KST = timezone(timedelta(hours=9))


def now_kst() -> str:
    return datetime.now(KST).isoformat(timespec='seconds')


def compute_hash(content: str) -> str:
    return 'sha256:' + hashlib.sha256(content.encode('utf-8')).hexdigest()[:16]


# ============================================================================
# Lock
# ============================================================================
def acquire_lock() -> None:
    if LOCK_PATH.exists():
        age = time.time() - LOCK_PATH.stat().st_mtime
        if age > 300:  # 5 min stale
            print(f"⚠️  Stale lock ({age:.0f}s old), removing")
            LOCK_PATH.unlink()
        else:
            raise RuntimeError(f"Lock active ({age:.0f}s old), another sync running?")
    LOCK_PATH.write_text(json.dumps({
        'pid': os.getpid(),
        'started_at': now_kst()
    }))


def release_lock() -> None:
    if LOCK_PATH.exists():
        LOCK_PATH.unlink()


# ============================================================================
# State (atomic write)
# ============================================================================
def load_state() -> dict:
    if not STATE_PATH.exists():
        return {
            'last_successful_run': None,
            'last_run_status': 'never',
            'last_error': None,
            'total_runs': 0,
            'total_synced': 0,
            'source_hashes': {},  # rel_path -> {mtime, content_hash, synced_at}
        }
    return json.loads(STATE_PATH.read_text(encoding='utf-8'))


def save_state(state: dict) -> None:
    """Atomic: write to .tmp, then rename."""
    tmp = STATE_PATH.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False))
    tmp.replace(STATE_PATH)  # atomic on POSIX


# ============================================================================
# Parser
# ============================================================================
def parse_frontmatter(content: str) -> tuple[dict, str]:
    """Parse YAML frontmatter; fallback to simple key: value.
    Handles inline lists: `tags: [a, b, c]` → meta['tags'] = ['a', 'b', 'c']
    """
    if not content.startswith('---'):
        return {}, content
    parts = content.split('---', 2)
    if len(parts) < 3:
        return {}, content
    meta = {}
    for line in parts[1].strip().split('\n'):
        if ':' in line and not line.startswith(' '):
            k, v = line.split(':', 1)
            k = k.strip()
            v = v.strip()
            # Inline list: [a, b, c] → ['a', 'b', 'c']
            if v.startswith('[') and v.endswith(']'):
                v = [t.strip() for t in v[1:-1].split(',') if t.strip()]
            meta[k] = v
    body = parts[2].strip()
    return meta, body


def extract_title(meta: dict, body: str, fallback: str) -> str:
    if meta.get('title'):
        return meta['title'].strip()
    # First H1
    m = re.search(r'^#\s+(.+)$', body, re.MULTILINE)
    if m:
        return m.group(1).strip()
    return fallback


def extract_tags(meta: dict, rel_path: str) -> list[str]:
    tags = meta.get('tags', [])
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(',') if t.strip()]
    elif not isinstance(tags, list):
        tags = []
    # Safety net: strip brackets from each tag (legacy data with [mcp, memo] format)
    tags = [t.strip('[]') for t in tags if t]
    # Auto-tags
    parts = Path(rel_path).parts
    if 'memory' in parts:
        tags.append('memory')
    if rel_path.endswith('.md'):
        tags.append('markdown')
    return list(set(tags))


def extract_entities(body: str) -> list[tuple[str, str, str]]:
    """Heuristic: extract @person, #project, $concept patterns from body.
    Returns list of (type, name, relation) tuples.
    """
    entities = []
    # @person
    for m in re.finditer(r'@([\w가-힣]{2,30})', body):
        entities.append(('person', m.group(1), 'mentioned'))
    # #project
    for m in re.finditer(r'#([\w가-힣-]{2,30})', body):
        entities.append(('project', m.group(1), 'mentioned'))
    return entities


# ============================================================================
# Sync logic
# ============================================================================
def get_files_to_sync(state: dict) -> list[dict]:
    """Return files that need sync (mtime OR content changed)."""
    if not MEMORY_DIR.exists():
        return []
    files = []
    last_run_iso = state.get('last_successful_run')

    for md_path in sorted(MEMORY_DIR.glob('*.md')):
        rel_path = str(md_path.relative_to(WORKSPACE))
        content = md_path.read_text(encoding='utf-8')
        content_hash = compute_hash(content)
        mtime = md_path.stat().st_mtime

        prev = state.get('source_hashes', {}).get(rel_path, {})

        # 멱등성: 동일 content_hash면 skip
        if prev.get('content_hash') == content_hash:
            continue

        # 1차 안전장치: last_successful_run 이후만 (파일 mtime 기반)
        if last_run_iso:
            last_run_dt = datetime.fromisoformat(last_run_iso).timestamp()
            if mtime <= last_run_dt and prev.get('content_hash'):
                # 같은 run에 이미 처리됨 (race)
                continue

        files.append({
            'path': md_path,
            'rel_path': rel_path,
            'mtime': mtime,
            'content_hash': content_hash,
            'content': content,
        })
    return files


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_PATH.read_text(encoding='utf-8'))
    conn.commit()


def sync_one_note(conn: sqlite3.Connection, fi: dict) -> int:
    """Sync single note. Uses INSERT OR REPLACE / INSERT OR IGNORE for idempotency."""
    meta, body = parse_frontmatter(fi['content'])
    title = extract_title(meta, body, fi['path'].stem)
    tags = extract_tags(meta, fi['rel_path'])
    entities = extract_entities(body)
    now = now_kst()
    word_count = len(body.split())

    # 2차 안전장치: INSERT OR REPLACE on notes (source_path UNIQUE)
    conn.execute(
        """INSERT OR REPLACE INTO notes
           (source_path, title, body_md, content_hash, word_count, created_at, updated_at, synced_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            fi['rel_path'],
            title,
            body,
            fi['content_hash'],
            word_count,
            meta.get('created_at', now),
            meta.get('updated_at', now),
            now,
        )
    )

    # Look up note id (could be existing)
    row = conn.execute(
        "SELECT id FROM notes WHERE source_path = ?", (fi['rel_path'],)
    ).fetchone()
    note_id = row[0]

    # 3차 안전장치: INSERT OR IGNORE on tags
    for tag in tags:
        conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag,))
        tag_row = conn.execute("SELECT id FROM tags WHERE name = ?", (tag,)).fetchone()
        conn.execute(
            "INSERT OR IGNORE INTO note_tags (note_id, tag_id) VALUES (?, ?)",
            (note_id, tag_row[0])
        )

    # 4차 안전장치: INSERT OR IGNORE on entities + note_entities
    for etype, ename, relation in entities:
        conn.execute(
            "INSERT OR IGNORE INTO entities (type, name, created_at) VALUES (?, ?, ?)",
            (etype, ename, now)
        )
        erow = conn.execute(
            "SELECT id FROM entities WHERE type = ? AND name = ?", (etype, ename)
        ).fetchone()
        conn.execute(
            "INSERT OR IGNORE INTO note_entities (note_id, entity_id, relation) VALUES (?, ?, ?)",
            (note_id, erow[0], relation)
        )

    return note_id


def main() -> int:
    print(f"=== PKM CMS Sync — {now_kst()} ===")
    try:
        acquire_lock()
    except RuntimeError as e:
        print(f"❌ {e}")
        return 1

    state = load_state()
    state['total_runs'] = state.get('total_runs', 0) + 1

    # Start sync log
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON")
    init_db(conn)
    cur = conn.execute(
        "INSERT INTO sync_log (started_at, status) VALUES (?, 'running')",
        (now_kst(),)
    )
    log_id = cur.lastrowid
    conn.commit()

    started_at = time.time()
    synced = 0
    skipped = 0
    error_msg = None

    try:
        files = get_files_to_sync(state)
        print(f"📁 Files to sync: {len(files)} (skipped: unchanged content)")

        for fi in files:
            try:
                note_id = sync_one_note(conn, fi)
                conn.commit()
                state.setdefault('source_hashes', {})[fi['rel_path']] = {
                    'mtime': fi['mtime'],
                    'content_hash': fi['content_hash'],
                    'synced_at': now_kst(),
                }
                synced += 1
                print(f"  ✓ {fi['rel_path']} → id={note_id}")
            except Exception as e:
                conn.rollback()
                print(f"  ✗ {fi['rel_path']}: {e}")
                continue

        # 5차 안전장치: state.json atomic update
        state['last_successful_run'] = now_kst()
        state['last_run_status'] = 'success'
        state['last_error'] = None
        state['total_synced'] = state.get('total_synced', 0) + synced
        save_state(state)

        # Update sync log
        conn.execute(
            """UPDATE sync_log SET finished_at=?, status='success', files_seen=?,
               files_synced=?, files_skipped=?, error_message=NULL WHERE id=?""",
            (now_kst(), len(files), synced, skipped, log_id)
        )
        conn.commit()

        # Stats
        total_notes = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
        total_tags = conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0]
        total_entities = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]

        elapsed = time.time() - started_at
        print(f"\n✅ Sync OK: {synced} new/updated in {elapsed:.2f}s")
        print(f"   Total: {total_notes} notes · {total_tags} tags · {total_entities} entities")

        return 0

    except Exception as e:
        error_msg = str(e)
        # 5차 안전장치: 실패 시 last_successful_run 미갱신
        state['last_run_status'] = 'error'
        state['last_error'] = error_msg
        save_state(state)
        conn.execute(
            """UPDATE sync_log SET finished_at=?, status='error', error_message=? WHERE id=?""",
            (now_kst(), error_msg, log_id)
        )
        conn.commit()
        print(f"❌ Error: {e}")
        return 2

    finally:
        conn.close()
        release_lock()


if __name__ == '__main__':
    sys.exit(main())
