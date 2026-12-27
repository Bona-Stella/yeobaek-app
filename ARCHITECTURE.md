# 기술 아키텍처 및 구현 계약

## 1. 기술 선택
- Python 3.12 이상 지원 버전, FastAPI/Starlette + Uvicorn, SQLite (단일 프로세스/worker 기본), 서버 HTML 템플릿(Jinja2 또는 동급, 자동 escape), Vanilla JS ES modules + CSS.
- 라이브러리는 현재 유지보수 상태 및 라이선스를 구현 시 확인, 버전 고정. Argon2id, TOTP, AEAD는 검증된 패키지 사용. 파일 감시 패키지는 선택. 프런트엔드 빌드 시스템은 필요할 때만 도입하며 운영 시 Node.js 서버는 필요 없음.
- Python sqlite3 또는 가벼운 데이터 접근 계층, 명시적 SQL 마이그레이션 또는 검증된 마이그레이션 도구. 비동기 HTTP 이벤트 루프에서 대량 파일 I/O, SQLite 블로킹 작업 및 비밀번호 해시를 직접 장시간 실행하지 않는다. 작업 풀 및 동시 작업 수 제한.
- DB는 `/data` 로컬 파일시스템에 저장(WAL 사용, busy_timeout, foreign_keys ON, 명시적 트랜잭션). SMB/NFS에는 DB를 두지 않는다. 읽기 볼륨은 NAS/SMB 가능(주기적 재스캔 지원).

```text
Browser (mobile / tablet / desktop)
  │ HTTPS (운영: Caddy 등 사용자 선택 프록시)
  ▼
FastAPI — HTML pages + authenticated JSON APIs
  ├─ Local auth / TOTP / sessions / rate limiter
  ├─ Library index / scanner / safe TXT access
  ├─ Progress / settings / admin CLI
  ├─ /data: SQLite + persistent secret keys
  ├─ /novels: read-only files
  └─ /custom: trusted admin CSS / fonts
```

## 2. 권장 저장소 구조
```text
novel-reader/
  AGENTS.md
  README.md
  REQUIREMENTS.md  ARCHITECTURE.md  SECURITY.md  ACCEPTANCE.md  TASKS.md
  DECISIONS.md     PROGRESS.md
  Dockerfile       compose.yaml    .env.example    .dockerignore
  pyproject.toml   <dependency lock file>
  app/
    main.py          config.py       db.py          cli.py
    migrations/
    auth/            library/        progress/      settings/
    api/
    templates/       static/
      css/base.css          css/library.css     css/reader.css
      css/pagination.css    css/animation.css   css/responsive.css
      js/api.js             js/library.js       js/reader.js
      js/text-model.js      js/scroll-reader.js js/pagination.js
      js/animation.js       js/gestures.js      js/progress.js
      js/settings.js
  tests/
    unit/ integration/ e2e/ fixtures/
  docs/
    deployment.md  security.md  customization.md  manual-tests.md
  .github/workflows/  # 선택한 Git 호스팅에 맞춰 구성
```
모듈 이름은 권장값이다. 제품 계약과 분리 원칙을 지키는 선에서 변경 가능. 사용자 CSS는 앱 소스가 아닌 `/custom/custom.css`로 제공.

## 3. 데이터 모델

0.3.1부터 인증 DB의 users, sessions, challenges, recovery, rates와 키 검증용 key_binding을 서비스 DB와 분리한다. 인증 및 권한은 인증 DB에서 검증한다. 서비스 DB는 검증된 불변 사용자 ID로 독서 상태를 조회하며 reading_epochs의 행이 없으면 0으로 시작한다. 전체 읽기 초기화와 해당 세대 증가는 서비스 트랜잭션 하나에서 처리한다. DB 간 JOIN, 외래 키, 분산 트랜잭션을 사용하지 않는다. 계정은 비활성화하며 ID를 재사용하지 않는다. 향후 물리 삭제 시 별도 서비스 정리 절차가 필요하다.

각 DB의 application_id와 user_version을 검사하고 마이그레이션은 관리 CLI에서만 수행한다. [운영 계약과 복구 절차](docs/server-handoff.md)

아래는 논리 모델. 실제 컬럼 타입/인덱스는 마이그레이션에서 구현. 시간은 UTC, 노출 시 사용자 타임존 적용. 내부 ID는 불투명한 문자열(UUID 등), URL에 파일 경로를 직접 전달하지 않음.

| 테이블 | 핵심 필드 및 제약 |
|---|---|
| users | id, username_normalized UNIQUE, username_display, password_hash, role(admin/reader), enabled, totp_secret_ciphertext, totp_enabled, totp_last_accepted_step, created_at, updated_at |
| recovery_codes | user_id FK, code_hash, used_at, UNIQUE(user_id, code_hash) |
| auth_challenges | token_hash UNIQUE, user_id FK, purpose, expires_at, used_at, attempts; 등록 대기 TOTP 정보는 암호화 |
| sessions | token_hash UNIQUE, user_id FK, created_at, last_seen_at, expires_at, revoked_at, csrf_secret(또는 동급 서버 측 CSRF 데이터), 인증 완료 시점 |
| rate_limits | action, scope, key_digest, window/attempt state, blocked_until, updated_at; atomic 업데이트/만료 정리 |
| novels | id, relative_path UNIQUE(루트 단일 작품과 디렉터리 구분), title, optional metadata, cover_ref, available, last_scan_id |
| chapters | id, novel_id FK, relative_path UNIQUE, display_title, parsed_number nullable, sort_order, file_size, mtime_ns, content_version nullable, available, error_code nullable |
| reading_progress | user_id + chapter_id PK, content_version, offset_utf16, paragraph_index, paragraph_offset_utf16, context_before/after(길이 제한), progress_pct, completed_at nullable, revision, updated_at |
| novel_resume | user_id + novel_id PK, last_chapter_id, anchor snapshot 또는 FK/참조, revision, updated_at |
| reader_settings | user_id PK, validated settings JSON 또는 typed columns, revision, updated_at |
| scan_runs | id, started_at, finished_at, status, counts, last_error(safe summary) |

인덱스: chapters(novel_id, available, sort_order), reading_progress(user_id, updated_at), novel_resume(user_id, updated_at), sessions(expires_at), rate_limits(updated_at) 등 실제 쿼리 근거. DB FK 및 UNIQUE를 테스트한다. 사용자 삭제/비활성 시 세션 폐기; 작품/회차 삭제는 soft unavailable 처리, 자동으로 독서 기록 삭제 금지. 계정/보안 데이터와 진행률은 사용자 ID를 서버 세션에서 결정한다.

## 4. 파일 스캔과 텍스트 모델
1. 마운트 경로 존재/읽기 권한 확인. 내부 상대 경로를 파일/디렉터리 구분하여 인덱싱한다. symlink 및 특수 파일 무시. 숨김/임시 파일은 무시. 스캔 중복은 lock으로 막고 debounce 및 interval을 병행.
2. 디렉터리 이름과 파일명은 표시용으로만 사용하고 실제 경로와 구분. 자연 정렬 토큰의 숫자 변환, 명시적 회차 규칙, 안정적 tie-break. OS 파일명 원본 보존, 대소문자나 유니코드 정규화가 같은 경로를 자동 병합하지 않는다.
3. 파일 내용 전체를 시작 시 읽지 않고 stat/메타데이터 기반 인덱싱. 변경 감지 시 해당 파일의 content_version 캐시 무효화. 요청 시 안전한 file descriptor로 읽고 크기 제한, 읽기 전후 파일 상태 비교, 변동 중 파일은 재시도 응답. UTF 디코딩 및 CRLF 정규화는 한 번 일관되게 적용.
4. 정규화 본문 UTF-8 바이트의 SHA-256을 content_version으로 사용. 파일 mtime은 스캔 힌트이며 위치 버전 자체는 콘텐츠 해시. 캐시 크기 제한, 본문을 DB에 전부 복제하지 않는다. 파일 변경이 stat으로 감지되지 않을 수 있으므로 읽기 시 재검증하거나 일정 주기로 확인하는 정책을 문서화한다.
5. 본문은 논리 줄 단위로 분리. 각 줄에 paragraph_index(0 기반, 빈 줄도 포함), start_utf16, end_utf16(끝 제외, 줄바꿈은 별도 1 UTF-16 unit) 부여. 마지막 줄바꿈 및 빈 줄 보존. 서버/브라우저가 같은 인덱스를 사용하며 줄 내 오프셋도 UTF-16 code units 기준. Python `len()`은 JS의 `.length`와 다르므로 이모지/보충 평면 문자 변환 유틸리티 및 테스트 필수. surrogate pair 및 grapheme 중간을 표시 경계로 나누지 않는다.
6. 대사 여부는 정규화 줄의 판별용 trim에 대해 규칙 적용. 텍스트는 textContent/createTextNode로 렌더링하고 HTML로 해석하지 않는다. API는 JSON 또는 안전한 순수 텍스트로만 반환. 스크롤/페이지 모드에서 같은 텍스트 모델 사용.

## 5. API 계약 (v1)
경로는 권장 표준이며 구현 문서에 실제 계약/스키마를 고정. 세션 기반 same-origin JSON API, 모든 콘텐츠/설정/진행률/관리 API 인증. URL의 사용자 ID로 본인 판단하지 않는다. 쓰기 요청 CSRF 검증. API 실패는 HTML 로그인 redirect 대신 JSON 상태 코드(401/403/404/409/413/429 등)와 안정적인 error code. rate limit 시 Retry-After 제공. 목록 pagination 상한, 응답 크기 제한. HTML 진입은 인증 화면으로 전환 가능. 보안 오류 세부 정보 미노출.

| Method / path | 역할 |
|---|---|
| GET /healthz | 최소 liveness 상태, 비민감 정보만 |
| GET /readyz | 최소 readiness, 마운트/DB 상태; 민감한 경로/계정 미노출 |
| POST /api/v1/auth/login | 계정/비밀번호 확인, TOTP challenge 또는 등록 전용 상태 |
| POST /api/v1/auth/totp/enroll/start | 제한된 등록 세션에서 secret/QR 발급 |
| POST /api/v1/auth/totp/enroll/confirm | 최초 코드 검증, 복구 코드 1회 표시, 세션 전환 |
| POST /api/v1/auth/totp/verify | challenge + 코드 확인 |
| POST /api/v1/auth/recovery/verify | challenge + 일회용 복구 코드, 재등록 정책 적용 |
| POST /api/v1/auth/logout | 세션 폐기 |
| GET /api/v1/me | 본인 계정, 역할, CSRF 토큰 등 필요한 비민감 정보 |
| GET /api/v1/novels?offset=&limit= | 작품 목록 및 본인 최근 독서 정보 |
| GET /api/v1/novels/{novel_id} | 작품 상세/이어 읽기 위치 |
| GET /api/v1/novels/{novel_id}/chapters?offset=&limit= | 순서화된 회차 목록과 본인 상태 |
| GET /api/v1/novels/{novel_id}/cover | 안전하게 검증된 표지(기능 포함 시) |
| GET /api/v1/chapters/{chapter_id} | 메타, 이전/다음 실제 회차 ID, content_version, 길이 |
| GET /api/v1/chapters/{chapter_id}/content?start=&limit= | 정규화 본문 범위, offset 및 line metadata |
| GET /api/v1/progress/{chapter_id} | 본인 위치 및 revision |
| PUT /api/v1/progress/{chapter_id} | 위치 변경; chapter 및 novel resume 동시 revision 검증 |
| POST /api/v1/progress/{chapter_id}/completion | 명시적 읽음/읽지 않음; revision 검사 |
| GET /api/v1/settings | 본인 읽기 설정 |
| PUT /api/v1/settings | 스키마와 revision 검증 후 설정 저장 |
| POST /api/v1/admin/library/rescan | admin 전용, 중복 스캔 방지, 202 또는 현재 작업 |
| GET /api/v1/admin/library/status | admin 전용, 안전한 진단 정보 |

본문 범위는 UTF-16 offset/length 기준, surrogate pair/grapheme 경계에서 조정하고 실제 반환 시작/끝 및 next_start를 명시한다. 정상 회차는 한 요청에 제공 가능하도록 하되 최대 chunk(예: 256 Ki UTF-16 units) 기본값을 둔다. 줄을 가로지르는 청크에서도 전체 줄 대사 판별 정보와 줄 내 offset을 보존한다. 일반적인 수천 글자 회차에서는 단일 요청. 제공하는 next/prev ID는 현재 정렬 결과의 인접 회차이며 unavailable 제외. 사용자 설정/진행률/본문은 Cache-Control: no-store. 프런트엔드는 현재/인접 회차를 메모리에서만 임시 보관.

### 진행률 요청 예시 (설계 계약)
```json
{
  "content_version": "sha256-hex",
  "offset_utf16": 1248,
  "paragraph_index": 37,
  "paragraph_offset_utf16": 8,
  "context_before": "앞쪽 짧은 문맥",
  "context_after": "뒤쪽 짧은 문맥",
  "expected_chapter_revision": 4,
  "expected_novel_revision": 12,
  "activate": true
}
```
서버가 offset 범위 및 버전 검증, progress_pct 계산(길이 0 처리), DB UTC timestamp 및 새 revision 반환. context는 앞뒤 각 64 UTF-16 units 이하로 제한(실제 본문/경계에 맞게 검증 또는 서버 계산). 데이터가 없으면 revision 0. 완료 상태는 일반 위치 PUT으로 해제되지 않는다. 요청은 순차 전송 또는 멱등 처리(ID 선택)로 재전송 문제를 방지. 네트워크 성공 응답을 받지 못한 경우 최신 상태를 GET하여 내용 일치 여부를 확인한다.

## 6. 진행률 동기화 및 복원
- 기준: 스크롤 모드는 viewport 상단에서 약간 아래의 reading line(기본 20% 지점), 페이지 모드는 현재 펼침 첫 페이지의 첫 유효 본문 문자. 회차 제목/빈 페이지/이전 회차가 가려진 부분은 앵커에서 제외. 사용자가 실제 읽고 있는 화면의 위치만 저장.
- 한 사용자+작품에서 chapter revision과 novel_resume revision을 함께 검증/갱신하는 트랜잭션. 이전 기기/탭의 stale update는 409로 반환. 타임스탬프/클라이언트 시간/단순 최대 offset으로 무조건 덮어쓰지 않는다. 프리페치 activate 금지. 다른 작품의 진행률은 독립적.
- 409 응답이 이전 요청의 처리 결과와 일치하면 확인 응답으로 정리합니다. 다른 기기의 위치가 최신이면 서버 위치를 보존하고 오래된 저장을 폐기합니다. 읽는 화면은 유지하며 다음 실제 읽기 동작부터 최신 revision으로 저장합니다. 초기화 이전 위치는 새로 열 때까지 저장하지 않습니다.
- 진행률은 백그라운드에서 기본 5초 주기로 모아 저장하고 일시적인 실패는 재접속 또는 점진적으로 늘어나는 간격으로 재시도합니다. 회차 이동은 저장 완료를 기다리지 않습니다. 응답 대기 중이거나 실패한 쓰기의 위치와 revision만 현재 탭의 sessionStorage에 보관해 같은 탭을 다시 열 때 재시도합니다. 본문·문맥은 저장하지 않으며 로그아웃 시 보류 요청을 제거합니다. 브라우저 탭이 종료되는 경우 전송은 최선 노력으로 처리합니다.
- 복원: 동일 content_version이면 offset에 대응하는 문단/그라핌 또는 해당 페이지를 찾음. 내용 변경 시 문맥 앞뒤의 유일한 일치 위치 → 주변 문단 기준 일치 → 범위 내 비율/오프셋 근사 순으로 시도하며 근사 복원은 안내. 복원 과정의 스크롤 이벤트로 이전 상태를 덮어쓰지 않도록 suppress-save. 문맥과 오프셋은 콘텐츠 변경 시 정확성을 보장하지 않음.
- 완료: 스크롤 모드는 실제 끝 도달 후 짧은 체류(기본 0.75초) 또는 명시적 다음 이동/완료; 페이지 모드는 최종 페이지에서 다음 넘김 시 또는 명시적 완료. 완료 시 별도 타임스탬프, 다시 읽기는 해제하지 않음.

## 7. 렌더링 및 페이지 분할 엔진
모드 간 독립적으로 데이터가 갈라지지 않게 단일 `TextModel`(회차, 줄, UTF-16 위치, 대사 정보)을 사용. 레이아웃 엔진 출력은 `Page { chapterId, startOffset, endOffset, fragments[] }` 및 spread(최대 2 Page). 모든 경계는 원문 범위이며 [start,end) 관계. 각 펼침에는 같은 회차의 페이지만 표시합니다.

### ScrollReader
- 스크롤 본문에는 현재 회차만 렌더링합니다. 회차 끝이 보인 뒤 시작한 세로 스와이프 또는 다음 화 버튼 입력을 받아 다음 회차를 엽니다. 탐색 실패 시 재시도를 제공합니다.
- 긴 회차는 단락 묶음으로 가상화합니다. IntersectionObserver로 먼 묶음을 같은 높이의 자리표시자로 대체하며, 재삽입 시 독서 앵커를 보존합니다. 이전 회차로는 별도 탐색 버튼 또는 브라우저 뒤로 가기로 이동합니다.

### PaginationEngine
- 화면 크기, 페이지 패딩, gap, 실제 폰트 메트릭, 줄 간격, 자간, 말풍선 ON/OFF를 사용해 본문 영역 측정. visualViewport/ResizeObserver와 font loading 완료/변경을 감지. URL/상태 업데이트는 debounce하여 연속 resize에서 불필요한 재계산 방지.
- 측정 전용 offscreen DOM은 실제 본문과 동일한 클래스/스타일/폭(디스플레이 none 금지), 높이 검사는 getBoundingClientRect/scrollHeight 등 실측. 빈 줄, 문단 여백, 말풍선 패딩 및 꼬리까지 포함. 먼저 완전한 문단 배치; 한 페이지보다 긴 문단은 grapheme 단위 Range/이진 탐색 등 안전한 실측을 이용해 줄 경계에서 분할. 실제 글리프/줄바꿈 오버플로를 검사. 최소 한 grapheme 진행을 보장하고 너무 작은 뷰포트에서는 single/scroll 안전 폴백.
- 길이가 긴 말풍선은 내용 손실 없이 분할하고 중간 조각의 꼬리 제거, 마지막 조각에만 꼬리. 대사 배경을 유지하며 콘텐츠 범위는 원문과 1:1 대응. 빈 줄/줄바꿈이 페이지 경계에서 누락 또는 추가되지 않도록 논리 범위를 보존.
- Unicode Intl.Segmenter 활용 가능, 폴백도 surrogate pair를 분할하지 않도록 구현. DOM은 text nodes로 구성. 페이지 범위 연결 검증 및 테스트용 pagination inspector(개발 모드)를 제공.
- 계산은 현재 및 인접 회차만(페이지 캐시 제한), 가능하면 idle/분할 작업으로 메인 스레드 응답성 유지. 레이아웃 generation ID로 오래된 async 결과 폐기. 새 레이아웃 전에 현재 앵커 확정, 새 페이지 중 그 앵커를 포함한 페이지/펼침을 표시하고 저장 억제 해제. 전체 회차를 페이지화해서 메모리에 쌓지 않는다.
- Auto 판정과 명시적 모드 전환은 REQUIREMENTS READ-03. 모드별 별도 독서 위치 사용 금지. 페이지 수는 레이아웃의 결과일 뿐 저장 식별자 아님.

### Animation / gestures
- 애니메이션 엔진은 `render(current, target, direction, duration, signal)` 또는 동등한 계약. 페이지 전환의 원본/목표 spread가 준비되면 시각 효과만 담당. 상태 전환은 Reader controller만 커밋. 라이브러리는 교체 가능해야 함.
- CSS의 2D 변환과 그림자를 사용해 넘기는 쪽 페이지만 접고 펼칩니다. 두 페이지 모드에서는 중앙 책등을 축으로 삼고, 넘김 중 앞뒷면 선택을 브라우저의 3D 합성에 맡기지 않습니다. ON/OFF, 100~500ms 및 시스템 동작 줄이기를 적용합니다.
- 터치 기기는 Touch Events로 스와이프를 처리하며, 펜과 포인터 입력은 Pointer Events를 사용합니다. 기본 가로 이동 threshold 약 40 CSS px, 세로 이동과 비교해 의도 분리; pointercancel/멀티터치/텍스트 선택/설정 UI는 취소. 필요 시 손가락 추적을 구현하되 필수는 스와이프 완료 후 빠른 자연스러운 넘김. 터치 스크롤/브라우저 기본 접근성 유지.
- `idle → preparing → animating → commit` 상태 머신, request queue/안전한 합산, 현재 layout generation과 target 검사. 연속 스와이프는 같은 방향 요청을 정확히 처리하고 경계를 넘지 않는다. 화면 회전/모드 전환/취소 시 중단 신호 및 일관된 committed anchor 복원. 애니메이션 OFF 또는 에러 시 즉시 전환. 중복 이벤트/두 번 commit 금지. UI 표시/프로그레스/URL은 committed 상태에만 맞춘다.

## 8. CSS 및 UI
기본 변수: `--reader-bg`, `--reader-text`, `--reader-font`, `--reader-font-size`, `--reader-line-height`, `--reader-letter-spacing`, `--page-padding`, `--page-gap`, `--bubble-bg`, `--bubble-radius`, `--bubble-tail`, `--bubble-padding-y`, `--bubble-padding-x`, `--page-turn-duration`. 기본값 REQUIREMENTS 참조. 변수 이름/사용 예시 및 필수 레이아웃 클래스를 customization.md에 기록. 사용자 설정 값은 서버의 허용 범위 검증 후 적용. 외부 custom.css는 마지막 링크로 제공, 관리자 소유만 허용, 없는 파일은 빈 CSS 또는 링크 생략. CSP 때문에 동적 스타일을 주입할 경우 nonce/안전한 CSSOM 접근 등을 검토하고 script unsafe-inline은 허용하지 않는다. 사용자 CSS도 same-origin 정책 안에서 로드.

## 9. 운영 계약
- `.env.example`의 키를 명시적으로 읽고 타입/범위 검증. 오타/불일치 및 위험한 설정은 시작 시 실패 또는 명확한 오류. 비밀은 파일 기반, 환경변수/로그에 값 노출 방지.
- compose.example.yaml을 바탕으로 실제 Dockerfile/compose.yaml 구현. 기본 `127.0.0.1:8080` 바인딩, 운영 역프록시 네트워크에서는 호스트 포트 생략. `/data` 및 `/custom` 소유권/읽기 권한은 설치 문서에 안내. non-root numeric UID/GID로 실행, 루트 권한 자동 재귀 chown 금지.
- 단일 worker 운영, DB/WAL 동시 쓰기 안전. 여러 replica는 v1 범위 밖. 마이그레이션은 재실행 안전, 스키마가 더 최신이면 실패. 헬스체크와 종료 시 스캔/DB 정상 정리.
- 운영 README에는 관리자 CLI, 복구 코드, TOTP 재등록, 커스텀 폰트, reverse proxy, rate limit, 백업(일관된 SQLite backup API 또는 서비스 중지), 데이터/보안 키 함께 복원, 소스 라이선스/의존성 고지, 제한사항을 포함.
