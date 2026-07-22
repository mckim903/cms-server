# PKM CMS — Personal Knowledge Management

> 단일 사용자용 SQLite 기반 노트 시스템. FTS5 전문 검색 + 멱등성 sync + MCP server.

## ✨  특징

- *멱등성 5중 안전장치*: state.json + content_hash + INSERT OR REPLACE/IGNORE + lock + atomic write
- *FTS5 전문 검색*: unicode61 토크나이저 (한글/영어/하이픈 OK)
- *MCP server*: stdio JSON-RPC 2.0, 5 tools (`cms_search`, `cms_recent`, `cms_get_note`, `cms_stats`, `cms_notes_by_tag`)
- *자동 cron*: 6h sync · 매일 fold · 주간 promote
- *단일 파일 DB*: `knowledge.db` 한 개로 백업/이전/공유 쉬움

## 📂  구조

```
scripts/cms/
├── sync.py          ← idempotent sync 엔진
├── cms_cli.py       ← CLI (sync/search/stats/tag/...)
├── mcp_server.py    ← MCP server (stdio JSON-RPC 2.0)
├── cms_promote.py   ← 주간 장기 메모리 승격
├── cms_evolve.py    ← 일일 자동 fold
└── cms              ← shell wrapper

.cms/
├── schema.sql       ← DDL
├── knowledge.db     ← SQLite (gitignored)
├── state.json       ← sync state (gitignored)
└── folds/           ← 주간 fold (gitignored)

memory/              ← 마크다운 노트 (gitignored — 개인)
```

## 🚀  빠른 시작

```bash
# 1. DB 초기화
mkdir -p .cms memory
python3 scripts/cms/sync.py  # 자동 schema 적용

# 2. 노트 작성
cat > memory/test.md << 'EOF'
---
title: 테스트
tags: [demo, test]
---
# 테스트

본문 내용. #tag @entity 자동 추출됨.
EOF

# 3. Sync
./scripts/cms/cms sync

# 4. 검색
./scripts/cms/cms search "테스트"
```

## 🔧  CLI 명령

```bash
./scripts/cms/cms sync                # 수동 sync
./scripts/cms/cms search "키워드"     # FTS5 검색
./scripts/cms/cms recent --days 7     # 최근 노트
./scripts/cms/cms stats               # DB 통계
./scripts/cms/cms tag <name>          # 태그별 노트
./scripts/cms/cms list --days 30      # 기간별 목록
./scripts/cms/cms state               # sync 상태
./scripts/cms/cms log --limit 10      # sync 이력
```

## 🔌  MCP server

`openclaw.json` 설정:

```json
{
  "mcp": {
    "servers": {
      "pkm-cms": {
        "enabled": true,
        "command": "python3",
        "args": ["/path/to/scripts/cms/mcp_server.py"]
      }
    }
  }
}
```

*Tools* (5):
- `cms_search(query, limit=10)`
- `cms_recent(days=7, limit=20)`
- `cms_get_note(id)`
- `cms_stats()`
- `cms_notes_by_tag(tag)`

## ⏰  Cron 예시

```yaml
# 6시간마다 sync
schedule: { kind: "every", everyMs: 21600000 }
# 매일 23:50 fold
schedule: { kind: "cron", expr: "50 23 * * *", tz: "Asia/Seoul" }
# 일요일 21:00 promote
schedule: { kind: "cron", expr: "0 21 * * 0", tz: "Asia/Seoul" }
```

## 🛡  멱등성 5중 안전장치

1. *state.json* `last_successful_run` — 다음 run은 그 이후만 처리
2. *content_hash* (sha256[:16]) — 동일 내용 skip
3. *INSERT OR REPLACE* on `notes` (source_path UNIQUE) — 중복 덮어쓰기
4. *INSERT OR IGNORE* on `tags`, `note_tags`, `entities`, `note_entities` — 멱등성
5. *실패 시 state 미갱신* — 다음 run이 재시도

추가:
- Lock file (`state.lock`) — 동시 실행 방지
- Atomic state write (`.tmp` → `rename`)
- Per-note commit — 부분 성공 허용
- `sync_log` 테이블 — 모든 실행 이력 보존

## 📊  Schema (요약)

```sql
notes         (id, source_path UNIQUE, title, body_md, content_hash,
               word_count, created_at, updated_at, synced_at)
tags          (id, name UNIQUE)
note_tags     (note_id, tag_id)  -- composite PK
entities      (id, type, name)   -- composite UNIQUE
note_entities (note_id, entity_id) -- composite PK
notes_fts     (FTS5 virtual table on title+body_md)
sync_log      (id, started_at, finished_at, files_scanned,
               files_synced, files_failed, status, error)
```

## 📜  License

MIT
