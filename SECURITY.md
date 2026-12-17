# 보안 명세 — Local 인증 및 인터넷 공개

## 1. 위협 모델 및 기본 원칙
개인/소규모 신뢰 사용자에게 공개 HTTPS 접속을 제공한다. 인터넷의 미인증 사용자, 계정 추측/OTP 무차별 시도, 세션 탈취, CSRF/XSS, 경로 조작, 사용자 간 데이터 접근, 대량 요청 및 파일 오류를 고려한다. TOTP는 피싱 방지 인증이 아니며 서비스의 모든 위험을 제거하지 않는다. 자체 인증은 편의성이 아니라 검증된 라이브러리와 테스트를 우선한다. 관리자 호스트 및 `/custom` 파일 편집 권한자는 신뢰한다. 호스트 침해/대규모 DDoS의 완전한 방어는 v1 범위 밖.

## 2. AUTH-01 — 계정과 부트스트랩
- 로그인 기본 필수, v1에서 인증 비활성화 설정은 제공하지 않는다. 공개 회원가입, 기본 비밀번호, 공개 계정 생성 API 금지.
- 최초 관리자는 컨테이너 CLI `python -m app.cli users create --username admin --role admin` (비밀번호는 비대화형 secret 파일 또는 대화형 숨김 입력). 빈 DB에서만 자동 생성 가능한 선택적 `BOOTSTRAP_ADMIN_USERNAME` + `BOOTSTRAP_ADMIN_PASSWORD_FILE` 지원. 둘 중 하나만 있으면 실패; 값은 Docker secret/권한 제한 파일에서 읽고 로그에 출력하지 않음. 이미 관리자가 있으면 비밀번호/역할을 덮어쓰지 않음. 부트스트랩 후 secret mount 제거를 문서화. 기존 DB에 아무 관리자도 없을 때 자동 계정 재생성 금지(명시적 CLI 복구만 허용). 생성 전 공개 설정 페이지는 없고 미인증 UI에서 민감한 상태 미노출.
- CLI로 계정 생성, 비활성화, 비밀번호 재설정, TOTP 초기화, 세션 폐기, 복구 코드 재발급 흐름을 제공. TOTP 초기화/비밀번호 변경은 기존 세션 및 challenge를 폐기. 비활성 계정은 즉시 로그인 및 API 이용 차단.
- 역할: reader는 작품 읽기 및 본인 설정/기록, admin은 동일 기능과 라이브러리 진단, 사용자 생성 및 권한 변경을 수행한다. 인증 사용자는 같은 라이브러리를 사용하며 독서 기록과 설정은 사용자별로 분리한다. 사용자 관리 API는 관리자 세션을 확인하고 쓰기 트랜잭션에서 권한을 재확인한다. 마지막 활성 관리자의 강등을 보호하고 역할 변경 시 대상의 세션과 로그인 challenge를 폐기한다. 호스트 관리자용 CLI도 제공한다.
- 사용자명 정규화 및 길이 제한, Unicode/case 정책 문서화; 예약 계정/중복 방지. 비밀번호 최소 15자, 최대 256자(UTF-8 바이트 상한도 적용), 공백/Unicode 허용, 조용한 truncate 금지. Argon2id(예: m=19456 KiB, t=2, p=1 이상; 실제 환경에서 안전한 비용을 벤치마크)와 랜덤 salt, 라이브러리의 rehash 기능. 로그인 실패는 계정 존재 여부를 노출하지 않는 공통 메시지와 dummy hash 등 시간차 완화. 동시 해시 작업 수 제한.

## 3. AUTH-02 — TOTP와 복구
- TOTP 기본 필수(`TOTP_REQUIRED=true`); false는 관리자가 명시적으로 위험을 수용한 환경만 허용, 운영 공개 기준은 true. 모든 사용자 최초 로그인은 비밀번호 성공 후 등록 전용 challenge로 제한. 등록 완료 전 본문/라이브러리/일반 API에 접근 불가. 등록 시작은 재인증된 세션 및 CSRF 검증, QR을 서버/로컬에서 생성(외부 QR 서비스 금지).
- 검증된 RFC 6238 라이브러리: 6자리, 30초, 허용 시간창 ±1 step 기본. secret은 CSPRNG 생성 후 AEAD 암호화하여 DB 저장; 별도의 지속 암호화 키(`/data` 권한 0600, non-root 소유), 암호문에는 nonce 및 키 버전, 인증 태그 사용. 같은 계정의 마지막 허용 time step을 원자적으로 기록하여 동일하거나 이전 step 재사용 차단. TOTP 코드/secret은 로그/URL에 저장하지 않음. 서버 시계 NTP 동기화 안내.
- 비밀번호 성공 후 짧은 2차 인증 challenge(기본 5분), 무작위 불투명 토큰의 해시만 DB 저장; purpose 분리(등록/검증/복구), 재시도 수 제한, challenge 소모는 원자적. 등록/로그인 세션은 반드시 분리되고 인증 완료 후 세션 ID 재발급. 실패/재시도에서 TOTP 제한을 우회하지 못함.
- 일회용 복구 코드 10개 기본, 각각 충분한 엔트로피(최소 128비트 무작위), 해시 저장, 화면 1회 표시, 재사용 금지, HTTPS/no-store. 비밀번호 + 복구 코드가 필요한 흐름. 복구 성공 후 TOTP 재등록과 새 복구 코드 발행이 완료될 때까지 본문 접근 금지, 이전 TOTP/복구 코드/세션 폐기. CLI 복구 절차도 문서화. 복구 실패 제한은 TOTP와 동일하거나 더 엄격하게 공유.

## 4. AUTH-03 — 세션 및 API 인증
- 인증 완료 후 서버 DB 기반 세션. 256-bit 이상 CSPRNG 불투명 ID, DB에는 해시만 저장. 기본 최대 7일(604800초), 유휴 24시간(86400초) 중 먼저 만료; last_seen 업데이트는 쓰기 병목을 막기 위해 적절히 제한하되 만료 정책을 위반하지 않는다. 로그아웃/비밀번호 또는 TOTP 변경/비활성화에서 서버 측 폐기. 만료 challenge/session/rate records 주기 정리.
- 쿠키: Secure 기본 true, HttpOnly, SameSite=Lax 또는 Strict, Path=/, Domain 미설정(host-only), TLS 환경에서 `__Host-` prefix 고려. 제한된 인증 challenge 쿠키에도 동일 보호. HTTP 테스트는 loopback의 명시적 `COOKIE_SECURE=false` 및 `PUBLIC_ORIGIN=http://127.0.0.1:8080`에서만. 운영 HTTPS에서 false 거부. 쿠키/토큰을 localStorage 또는 URL에 저장하지 않음.
- CSRF: 세션 또는 인증 challenge에 결합된 synchronizer token 등 검증된 방식 + same-origin Origin/Referer 확인. 로그인 자체의 CSRF(로그인 전에 사용할 nonce/CSRF 포함), 등록, 복구, 로그아웃, 모든 쓰기 API 적용. Origin이 없으면 신뢰 가능한 Referer와 token 또는 안전한 정책에 따라 거부. GET으로 상태 변경하지 않음(정상 읽기 중에는 쓰기 API 분리). CORS는 기본 미허용, credential wildcard 금지.
- HTML 및 JSON API 각각의 인증 검사, TOTP 이전 challenge로 일반 세션 발급 금지. 모든 읽기/쓰기에서 server-side role/owner 확인, 본문/표지/폰트 등 보호 대상 파일은 인증 핸들러로 제공하며 `/novels` 및 `/data`를 정적 URL로 마운트하지 않는다. 로그인에 필요한 공개 정적 CSS/JS와 liveness/readiness만 예외. 인증 전 커스텀 CSS 공개는 금지(로그인 기본 CSS 사용 가능).

## 5. AUTH-04 — Rate Limit (SQLite)
기본 정책 (초기값이며 운영 로그/실측에 따라 조정):
| 대상 | 기본 제한 | 스코프 |
|---|---|---|
| 비밀번호 실패/시도 예산 | 5 / 300초 | 정규화 계정(존재하지 않아도 동일 정책) |
| 비밀번호 전체 시도 | 20 / 300초 | IP |
| TOTP/복구/등록 검증 실패 | 5 / 300초 | 계정, challenge |
| TOTP/복구/등록 전체 검증 시도 | 20 / 300초 | IP |
| 본문 및 일반 읽기 API | 120 / 60초 기본 | 인증 사용자 |
| 진행률/설정 저장 | 30 / 60초 기본 | 인증 사용자 |
| 수동 스캔 | 2 / 60초 | admin |
- 계정과 IP 중 하나라도 제한이면 거부, 429 + Retry-After(초). IP 단독으로만 제한하지 않는다. 동일 계정에 대해 challenge를 다시 발급받거나 새 IP를 사용해도 계정 제한이 초기화되지 않는다. 로그인 성공 후 계정 실패 카운터는 인증 완료 기준으로 초기화 가능하지만 IP 전체 예산과 TOTP 재사용 기록은 유지한다.
- SQLite atomic transaction으로 시도 예약/갱신, 여러 동시 요청이 제한을 통과하지 못하도록 설계. Argon2 계산 시간 동안 DB write lock을 잡지 않는다. 제한 시간 경과 후 재시도, 영구 잠금 금지; 5/10/15분 등 bounded backoff는 선택, 최대 15분 기본 권고. 상태는 재시작 후 유지. 키는 서버 비밀 기반 digest 등으로 개인정보 노출 최소화. TTL/정리 및 최대 레코드 수/부하 방어. 공격자가 여러 계정명으로 무한 상태 생성할 수 없도록 IP 전역 예산을 먼저 예약하고 수명/용량 제한을 적용. 빈 사용자명/과도한 길이/비정상 요청은 즉시 거부하고 요청 예산 반영.
- 별도 Redis 필요 없음(단일 컨테이너). 멀티 replica로 확장 시 재설계 필요. 대규모 DoS를 SQLite 제한으로 막는다고 주장하지 않는다. 공개 서버에서 프록시 연결/본문 크기/시간 제한과 적절한 upstream rate limit을 추가 권장.

## 6. AUTH-05 — 프록시, 신뢰 IP 및 HTTPS
- Local 로그인만 사용; `X-Authentik-*`, `X-User`, 임의의 Forward Auth 헤더로 인증하지 않는다.
- 기본 `TRUSTED_PROXY_CIDRS`는 비어 있음. 소켓 peer가 명시적으로 신뢰된 역프록시 범위 안에 있을 때만 전달 헤더 허용. Uvicorn 등의 자동 proxy headers trust가 별도 존재하면 비활성화 또는 동일 제한. 직접 요청의 X-Forwarded-For/Proto는 무시. 단일 프록시 기준으로 구현하고 ingress가 클라이언트 전달 헤더를 제거/재작성하도록 문서화. 다중 프록시 지원 시 오른쪽부터 신뢰된 hop 제거 및 실제 client IP 선택, malformed/모호한 입력 거부 또는 보수적 fallback. `*`, 모든 RFC1918 또는 전체 공유 Docker 네트워크의 무차별 신뢰 금지.
- `PUBLIC_ORIGIN`은 정확한 scheme/host/port로 검증. Host allowlist 및 origin 검사에 사용, 임의 Host/Forwarded Host로 리다이렉트 URL 구성 금지. HTTPS 프록시 뒤에서 Secure 쿠키 유지. 공개 배포는 Caddy 같은 TLS termination 뒤에 두고 backend port는 외부 공개 금지. trusted proxy가 필요한 경우 고정 IP/전용 네트워크 등 실제 운영 환경에 맞춰 구성. 내부 HTTP 연결도 신뢰된 격리 네트워크에서만 허용.

## 7. SEC — 입력, 경로 및 데이터 보호
- Path traversal: 클라이언트는 불투명 ID만 전달. DB 인덱스의 상대 경로도 신뢰하지 않고 root 기준 검증. `..`, 절대경로, NUL, symlink, 특수 파일/디렉터리 등 차단. Linux에서 root dirfd 기준 `openat`/Python `os.open(..., dir_fd=..., O_NOFOLLOW)` 방식으로 경로 각 구성요소 확인하고 실제 열린 fd의 `fstat`로 regular file 확인. resolve 검사 후 일반 open만 사용하는 TOCTOU 취약 설계 금지. 읽기 크기 상한과 변경 중 파일 감지. 같은 원칙을 표지/메타데이터/커스텀 CSS/폰트에 적용.
- XSS: TXT/파일명/메타데이터/사용자명은 textContent 또는 auto-escaped templates. `innerHTML`, eval 등 사용자 데이터 주입 금지. JSON 응답 Content-Type 명시, inline script로 원문 삽입 금지. 표지 포맷/MIME/크기 확인, SVG 금지; 검증된 이미지 처리 라이브러리 사용 및 decompression bomb 제한. 폰트/스타일은 신뢰 관리자 파일만, 일반 사용자 업로드 금지.
- HTTP 보안 헤더: CSP `default-src 'self'; script-src 'self'`(필요 시 nonce; unsafe-eval/unsafe-inline script 금지), `object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'`; 이미지/폰트/connect/style 정책은 기능에 맞춰 최소 권한. `X-Content-Type-Options: nosniff`, 적절한 Referrer-Policy, Permissions-Policy, HTTPS에서 HSTS(프록시와 중복/충돌 방지). 본문/표지/사용자 정보/인증 응답은 `Cache-Control: no-store` 및 필요 시 `Vary: Cookie`; proxy cache 금지. 외부 링크나 리소스 자동 요청 없음. CSS의 외부 URL/스크립트 위험을 CSP로 제한.
- SQL parameter binding/검증된 ORM, schema validation 및 최대 길이/개수/페이지 크기, API JSON 크기 제한(기본 64 KiB), 타임아웃/동시성 제한, 해시 및 파일 IO 비용 제한. 파일 업로드 API 없음. 클라이언트 전달 offset/percentage/role/owner 값 무조건 신뢰 금지.
- 운영 로그: 요청 ID, 상태 코드, 관리자 작업, 인증 실패/제한 등 최소 정보. 비밀/토큰/복구 코드/본문/문맥/비밀번호/인증 QR 비노출. 오류 페이지에 stack trace/경로 비노출. 로그 로테이션, 데이터 디렉터리 0700/키 0600(또는 동등한 권한), backup도 동일하게 보호. 의존성 취약점 검사 결과 기록, 해결하지 않은 중요한 취약점은 공개 배포 차단.
- 컨테이너: non-root, cap_drop ALL, no-new-privileges, 가능하면 read_only root filesystem + tmpfs /tmp, `/novels` 및 `/custom` ro, `/data` rw, Docker socket 미마운트, host network/privileged 금지. 필요 권한만 부여. 단일 컨테이너 CPU/memory 제한은 설치 환경에 맞게 선택.

## 8. 인터넷 공개 게이트
ACCEPTANCE의 인증/인가/CSRF/XSS/path traversal/rate limit/프록시 위조/세션 무효화/볼륨 보존 테스트 통과, 실제 HTTPS에서 쿠키 및 TOTP 시험, 노출 포트 점검, 관리자 복구 및 DB+키 백업 복원 시험, 의존성 취약점 검토. 브라우저에서 미검증 또는 테스트하지 못한 환경/기능 명시. 자동 테스트 통과만으로 절대적인 보안 보장하지 않는다. 소스 공개와 콘텐츠 공유는 별개이며 운영자는 소설 이용 권한을 확인한다.
