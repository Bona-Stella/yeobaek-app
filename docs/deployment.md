# 배포 및 복구

GitHub Actions와 GHCR 이미지 확인은 [CI 및 이미지 게시](image-publication.md)를 참고하세요. 아래 운영 명령은 서버 관리자가 직접 실행합니다.

<a id="release-040"></a>

## 4차 운영 배포 · v0.4.0

2026-12-29 02:59:01 KST에 운영 서버가 `APPLIED`를 반환했습니다. [이미지 게시](https://github.com/Bona-Stella/yeobaek-app/actions/runs/52177712633)와 [운영 배포](https://github.com/Bona-Stella/yeobaek-app/actions/runs/52352921600)에서 커밋과 이미지 digest가 일치합니다.

| 항목 | 확인 결과 |
| --- | --- |
| 배포 소스 | [`968e02e1ca487a6ec504557f46d768fb566800f5`](https://github.com/Bona-Stella/yeobaek-app/commit/968e02e1ca487a6ec504557f46d768fb566800f5) |
| 운영 이미지 | `ghcr.io/bona-stella/yeobaek-app@sha256:436332f381d88af84231054e6c7b2f8f0cf161d037593ef9040fb5e76152ec19` |
| DB 호환성 | v0.3.1과 동일한 인증 스키마 1, 서비스 스키마 4. 추가 마이그레이션 없음 |
| 운영 HTTPS | `GET /readyz`는 200과 `{"ok":true}`, 비로그인 `GET /api/v1/me`는 401 반환 |

같은 버전의 태그가 다시 게시될 수 있으므로 4차 배포 이미지를 재확인할 때는 위 digest를 사용합니다.

## 통합 DB에서 처음 전환하는 경우

통합 DB 2와 3은 별도 작업 디렉터리로 직접 분리합니다. 웹 기동 중에는 마이그레이션하지 않습니다. [서버 인수 문서](server-handoff.md)의 검증과 전환 직전 복구본, 이미지와 데이터를 함께 복원하는 실행기 지원이 준비될 때까지 최초 전환을 보류합니다.

## 보호된 운영 배포

1. `main`에 병합한 뒤 `Reader checks`의 성공한 실행 요약에서 `Source`의 전체 커밋 SHA와 `Deployable image`의 레지스트리 digest를 확인합니다. [이미지 게시 문서](image-publication.md)
2. 운영 서버의 관리자 절차에 따라 해당 커밋과 digest의 승인서를 만들고 `request_id`를 확인합니다. 후속 배포에는 현재 운영 이미지와 일치하는 36시간 이내의 복원 검증 영수증이 필요합니다.
3. **YEOBAEK production CD → Run workflow**에서 `main`을 선택합니다. `operation`은 `deploy`로 지정하고 승인서의 `request_id`, 전체 `commit`, `digest`를 입력합니다. `digest`에는 `sha256:…` 값을 입력합니다. [운영 배포 워크플로](../.github/workflows/deploy.yml)
4. 실행 로그의 `APPLIED` 영수증과 운영 HTTPS의 `/readyz` 응답을 확인합니다. 연결이 끊겼다면 `operation`을 `status`로 지정하고 같은 `request_id`를 사용해 결과를 조회합니다. 상태 조회에서는 `commit`과 `digest`를 비워 둡니다.

## 볼륨과 환경변수

| 컨테이너 경로 | 호스트 기본값 | 접근 |
| --- | --- | --- |
| `/data` | `./data` | 앱 계정이 읽고 쓰는 로컬 디스크. 디렉터리 모드 0700, `auth.key` 모드 0600 |
| `/novels` | `./novels` | TXT와 선택 메타데이터. 읽기 전용 |
| `/custom` | `./custom` | 신뢰할 수 있는 관리자가 제공하는 CSS와 글꼴. 읽기 전용 |

기존 디렉터리와 소유권을 확인한 후 `DATA_DIR`, `NOVELS_DIR`, `CUSTOM_DIR`에 지정합니다. `PUID`·`PGID`는 앱이 액세스할 수 있는 non-root 사용자와 그룹의 숫자 ID입니다. SQLite의 WAL 파일과 DB는 SMB/NFS 밖에 둡니다. 도서 볼륨은 별도로 구성할 수 있습니다. 파일 변경 감시와 60초 기본 주기 스캔이 함께 적용됩니다. 기존 설치에서 주기를 바꾸려면 `.env`의 `SCAN_INTERVAL=60`을 적용합니다. NAS의 이벤트 전달이 불안정하면 `WATCH_LIBRARY=false`로 설정하고 주기 스캔을 사용합니다. 초기·주기 스캔과 재요청은 같은 스캐너를 사용합니다.

서버는 열린 파일의 inode, 크기, mtime, ctime을 사용해 제한된 본문 모델 캐시를 재사용합니다. 파일 상태가 바뀌면 다음 요청에서 다시 읽고 SHA-256 콘텐츠 버전을 계산합니다. 파일을 수정할 때 편집본을 닫은 다음 반영하면 읽는 중 변경 오류를 줄일 수 있습니다. 같은 경로의 회차 ID는 유지됩니다. 시작 전에 마운트를 확인하고 새 마운트로 교체한 뒤에는 서비스를 재시작합니다.

## HTTPS 역프록시

같은 호스트의 Caddy를 예로 들면 `.env`에 `PUBLIC_ORIGIN=https://reader.example.com`, `COOKIE_SECURE=true`, `TOTP_REQUIRED=true`, `HOST_BIND=127.0.0.1`을 지정합니다.

```caddyfile
reader.example.com {
    request_body {
        max_size 64KB
    }
    reverse_proxy 127.0.0.1:8080 {
        header_up X-Forwarded-For {http.request.remote.host}
        transport http {
            dial_timeout 5s
            response_header_timeout 30s
        }
    }
}
```

TLS 프록시와 Reader가 별도 컨테이너라면 배포용 Compose에서 호스트 포트를 제거하고 프록시용 사설 네트워크에서만 연결합니다. 프록시가 원래 Host를 보존하고 단일 클라이언트 IP를 다시 기록해야 합니다. 앱 로그와 IP 제한에서 클라이언트 IP 구분이 필요할 때만 `TRUSTED_PROXY_CIDRS`에 Reader에서 실제로 관찰한 프록시 소켓 주소의 좁은 CIDR(예: `192.0.2.20/32`)을 지정합니다. Caddy가 호스트에서 연결하더라도 컨테이너 측 peer가 루프백이라는 가정을 피하고 실제 환경에서 확인합니다. 기본값은 전달 헤더를 무시합니다. 백엔드 포트가 외부에서 연결되지 않는지 확인합니다. [Caddy 역프록시](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy) · [요청 크기 제한](https://caddyserver.com/docs/caddyfile/directives/request_body) `GET /healthz`, `GET /readyz`는 간단한 OK 상태만 반환합니다.

## 계정과 TOTP 복구

```sh
docker compose exec novel-reader python -m app.cli users create --username reader --role reader
docker compose exec novel-reader python -m app.cli users disable --username reader
docker compose exec novel-reader python -m app.cli users enable --username reader
docker compose exec novel-reader python -m app.cli users password --username reader
docker compose exec novel-reader python -m app.cli users revoke-sessions --username reader
docker compose exec novel-reader python -m app.cli users reset-totp --username reader
docker compose exec novel-reader python -m app.cli users reissue-recovery --username reader
```

비밀번호를 입력받는 명령에 `--password-file`을 지정할 수 있습니다. 접근 권한을 제한한 파일을 앱 UID에만 읽기 가능하게 제공하세요. 아이디는 앞뒤 공백 제거, NFKC, 대소문자 접기 후 영문 소문자와 숫자, 점, 밑줄, 하이픈 3–64자로 비교합니다. 비밀번호는 15–256자, 최대 UTF-8 1024바이트입니다. Unicode와 공백은 그대로 사용합니다.

최초 설치 시 [로컬 시작 절차](../README.md)에 따라 웹 기동 전에 명시적으로 bootstrap을 실행합니다. 기존 설치에서 계정이나 키가 누락되면 서비스를 중지하고 복구본을 확인합니다.

인증 앱을 잃으면 로그인 화면에서 `복구 코드로 로그인`을 선택합니다. 비밀번호와 복구 코드를 제출한 다음 새 인증 앱을 등록합니다. 이전 세션과 해당 계정의 TOTP 비밀값, 이전 복구 코드는 폐기됩니다. 복구 코드도 잃었다면 호스트 관리자에게 `reset-totp`를 요청합니다. `reissue-recovery`는 새 코드 10개를 터미널에 한 번 출력하고 세션과 이전 코드를 폐기합니다.

## 백업과 업데이트

Compose를 중지하고 `DATA_DIR` 전체를 접근 제한된 백업 위치에 복사합니다. `auth.sqlite3`, `reader.sqlite3`, `auth.key`를 같은 시점의 세트으로 보관합니다. 부가 파일이 있으면 함께 보존합니다. 도서와 CSS는 별도 정책으로 백업하세요.

1. `docker compose stop`으로 서비스를 중지합니다.
2. 현재 데이터 디렉터리를 별도로 보존합니다. 백업을 빈 데이터 경로에 복사하고 원래 UID/GID와 권한을 확인합니다.
3. `docker compose up -d --wait`로 시작하고 로그인, TOTP, 이어 읽기, 설정을 확인합니다.

위 복원 절차는 외부 쓰기를 재개하기 전 같은 세대의 이미지와 데이터를 검증할 때 사용합니다. 쓰기 재개 후 과거 인증 DB를 자동 복원하면 안 됩니다. 한 데이터 디렉터리에 Reader 인스턴스 하나만 연결합니다.
