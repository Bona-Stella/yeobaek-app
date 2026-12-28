# YEOBAEK 0.4.0 서버 인수 문서

## 적용 범위

[4차 운영 배포](deployment.md#release-040)는 0.3.1에서 0.4.0으로 업데이트했으며 분리된 DB를 그대로 사용한다. 이 경로에서는 `split-legacy`를 실행하지 않는다.

통합 DB에서의 첫 전환은 **통합 DB와 키를 보존하고 별도 디렉터리에 분리한 뒤 검증하는 작업**이다. 통합 스키마 2 또는 3에서 직접 전환한다. 0.3.0을 먼저 배포할 필요가 없다. 기존 이미지 단독 롤백만 지원하는 실행기에서는 계속 보류한다. 앱은 승인서 발급, 데이터 활성화, 기존 파일 삭제를 수행하지 않는다.

| 이미지 | 웹에서 사용하는 DB | 새 이미지의 관리 명령 | 최초 전환 실패 시 복귀 |
| --- | --- | --- | --- |
| 001dc78 | 통합 2 | split-legacy | 기존 이미지와 전환 직전 통합 2 및 키 |
| 0.3.0 (929b70c) | 통합 3 | split-legacy | 기존 이미지와 전환 직전 통합 3 및 키 |
| 0.3.1 · 0.4.0 | 인증 1, 서비스 4 | 두 DB를 독립적으로 검증·이전 | 두 DB를 모두 읽을 수 있는 이미지에 한해 이미지 단독 복귀 |

서비스 버전 4는 구버전의 통합 DB 2·3과 구별한다. 파일명만으로 판정하지 않는다. SQLite application_id는 인증 0x59424155, 서비스 0x59425244, 기존 통합 DB 0이다. 인증·서비스의 user_version은 서로 독립적이다.

## 이미지와 경로

- 고정 계약 파일은 `/app/deployment.json`이다. [전체 JSON 원본](../app/deployment.json)을 이미지에 복사한다. contract_version 1, application yeobaek, version 0.4.0, database_layout split이다.
- auth의 schema는 1, readable_schemas와 migratable_from은 각각 [1], reset_allowed는 false다. reader는 4, [4], [4], reset_supported는 true다. legacy.split_supported는 true, supported_schemas는 [2, 3]이다. 같은 버전은 검증 후 그대로 유지한다. 최초 분리는 migrate 명령과 구분한다.
- 작업 디렉터리는 `/srv/reader`다. 이미지 기본 UID/GID는 1000/1000이다. 실제 운영과 같은 비루트 계정으로 실행한다. 데이터 디렉터리는 소유자 전용 0700, DB와 키는 0600으로 유지한다.
- 기본 DATA_PATH는 `/data`다. 운영 파일은 `/data/auth.sqlite3`, `/data/auth.key`, `/data/reader.sqlite3`다. LIBRARY_PATH는 `/novels`, CUSTOM_PATH는 `/custom`이며 두 원본은 읽기 전용으로 마운트한다.
- 아래의 `/legacy`는 통합 DB와 키가 든 읽기 전용 복구본이다. `/candidate`와 `/rebuilt`는 관리자가 미리 만드는 서로 다른 빈 전용 디렉터리다. 출력 시에만 쓰기를 허용한다. 동일한 호스트 경로를 다른 이름으로 중복 마운트하지 않는다.
- 모든 db 명령은 오프라인 전용이다. 쓰기를 중지하고 체크포인트가 끝난 DB 또는 SQLite 백업 API로 작성한 일관된 복사본을 사용한다. 비어 있지 않은 WAL·저널이 있으면 중단한다. 부가 파일을 삭제해 검사를 통과시키지 않는다. 가동 중인 파일에 immutable 읽기를 사용하지 않는다.

## 최초 분리 및 검증

1. 현재 이미지와 연결된 36시간 이내 양쪽 매체 복원 검증과 승인 조건을 확인한다. 외부 요청과 관리자 쓰기를 막고 기존 앱을 정지한다. 직전 이미지 digest, DB, 키, 설정을 같은 세대로 별도 보관하고 복원할 수 있는지 확인한다.
2. 새 이미지의 격리된 관리 컨테이너에서 아래 명령을 순서대로 실행한다. 행마다 종료 코드 0과 JSON의 ok=true가 모두 필요하다.

```sh
DATA_PATH=/legacy python -m app.cli db inspect
python -m app.cli db split-legacy --source /legacy --output /candidate
python -m app.cli db verify-split --source /legacy --output /candidate
DATA_PATH=/candidate python -m app.cli db inspect
DATA_PATH=/candidate python -m app.cli db verify-auth
DATA_PATH=/candidate python -m app.cli db verify-reader
```

3. inspect는 구조와 버전만 보고한다. verify-split은 키 바이트와 사용자 전체의 ID, 이름, 표시명, 해시, 역할, 활성화 상태, TOTP 암호문·last_step·등록 상태, 복구 코드 잔여 집합, 요청 제한, 세션, 챌린지의 행 전체를 원본과 대조한다. 사용한 복구 코드는 잔여 집합에서 삭제된 상태로 유지된다. 원본에 키 전체의 지문이 없으므로 서버에서 기존 키와 백업 세대의 일치도 별도로 확인한다. 키 교체나 계정 재설정으로 대체하지 않는다.
4. 서비스 DB는 새 파일에 서비스 테이블만 복사한다. users.reading_epoch는 reading_epochs로 옮기고 통합 2에 없던 책갈피·서재 상태는 빈 상태로 시작한다. verify-reader는 구조·무결성과 사용 가능한 회차 수를 검사한다. 서비스 내용 전부를 원본과 대조하지는 않는다. chapters를 기존 목록과 비교하고 reindex_required=true이면 마운트를 확인한다. 빈 서재가 예상되지 않으면 전환하지 않는다.
5. 검증 후 별도 시험 복사본을 /data에 연결해 외부 트래픽 없이 새 앱을 시작한다. /readyz와 /login은 200, 익명 /api/v1/novels는 401이어야 한다. 웹 기동은 두 스키마와 무결성, 키 결합, 사용자 및 암호화된 인증 요소를 확인한다. 준비 상태는 스캔 준비, 스키마, 계정 존재, 키 일치를 재확인하고 공개 응답에는 ok만 담는다. 로그인 시험으로 인증 상태가 바뀐 복사본은 활성화하지 않는다.
6. 서버 승인 후 앱이 정지한 상태에서 검증된 세트 전체를 전환한다. 기존 디렉터리의 WAL·SHM과 새 파일을 섞지 않는다. 새 서비스의 비공개 상태 확인 후 외부 요청을 재개한다. 재개 전 실패하면 기존 이미지와 직전 세트 전체를 복원한다. **외부 쓰기 재개 후에는 과거 인증 DB를 자동 복원하지 않는다.** 비밀번호 변경이나 사용된 복구 코드, TOTP 단계가 되돌아갈 수 있다. 최신 인증 상태를 유지할 수 없으면 중지하고 별도 복구 판단을 요청한다.

## 후속 업데이트와 재구축

두 이미지 계약과 실제 inspect 결과를 대조한다. 알 수 없는 계약과 누락된 파일은 보류한다. 두 버전 모두 읽을 수 있는 동일 구조라면 이미지 단독 복귀가 가능하다. 변경이 있으면 직전 복구본을 추가하고 변경할 DB의 작업 사본만 쓰기 가능하게 둔다. 인증 변경은 별도 승인 후에만 수행한다.

```sh
DATA_PATH=/candidate python -m app.cli db migrate-reader
DATA_PATH=/candidate python -m app.cli db migrate-auth
```

각 명령은 해당 DB만 트랜잭션으로 처리하고 검증한다. 지원 목록에 없는 버전의 다운그레이드는 하지 않는다. 서비스 변경만 되돌릴 때에는 최신 인증 DB와 키를 유지하고 호환되는 서비스 복구본을 사용한다.

**서비스 전용 명령에서 종료 코드 10을 확인하고 서버가 대상별로 명시적으로 승인한 경우에만** 다음 명령을 실행한다. 앱 CLI는 승인서를 검사하지 않으므로 실행 권한과 승인 확인은 서버가 담당한다.

```sh
python -m app.cli db rebuild-reader --output /rebuilt
DATA_PATH=/rebuilt python -m app.cli db verify-reader
```

기존 DB를 지우지 않고 새 reader.sqlite3에 원본을 스캔한다. 정상 종료, reader_valid=true, reindex_required=false, chapters가 예상 회차 수와 일치하는지 확인한다. 비어 있지 않은 잘못된 마운트나 일부 누락은 회차 수만으로 판별할 수 없어 서버에서 원본 목록도 확인한다. 읽기·설정·즐겨찾기·책갈피는 복구되지 않는다. 승인된 재구축본을 최초 분리에 사용할 때만 split-legacy에 `--rebuilt-reader /rebuilt`를 추가한다. 일반적인 통합 DB 복사 오류는 승인 근거가 아니다. 서비스 작업은 인증 DB나 키를 변경하지 않는다.

## 명령 결과와 실패 처리

모든 명령의 공통 접두사는 `python -m app.cli db`다. inspect, verify-auth, verify-reader, verify-split은 읽기 전용이다. 출력은 표준 출력의 JSON 한 건이다. 예를 들어 `{"ok":false,"code":21,"error":"key_mismatch"}`는 인증 키 확인 실패다.

| 종료 코드 | 의미와 조치 |
| --- | --- |
| 0 | 성공. 보고된 버전과 회차 수 등 추가 조건 확인 |
| 10 | 식별된 서비스 DB의 미지원 상위 스키마. 서버 승인 전 재생성 금지 |
| 11 | 재구축 결과에 사용 가능한 회차 없음. 마운트와 원본 확인 |
| 20 | 인증 DB 누락, 손상, 미지원 스키마. 중단 |
| 21 | 키 누락, 형식·지문 불일치 또는 인증 요소 복호화 실패. 중단 |
| 22 | 빈 사용자 목록, 잘못된 계정 또는 인증 보존 비교 실패. 중단 |
| 30 | 경로·권한·용량·환경·입력·저널·스캔 오류 또는 미확인 구조. 중단 |
| 그 외 또는 JSON 없음 | 예기치 않은 실패. 중단 |

출력 생성이 중단되어 .yeobaek-incomplete가 남은 디렉터리는 기동하지 않는다. 표식을 지우지 말고 원인을 해결해 새 빈 디렉터리에서 재실행한다. 동일 출력 경로 덮어쓰기는 거부한다. 재시도 전에 원본과 직전 복구본을 유지한다.

신규 설치만 `python -m app.cli db bootstrap --username admin --password-file /run/secrets/admin`을 빈 /data에서 실행한다. 비밀번호 파일은 읽기 전용 0600으로 마운트하고 사용 후 분리한다. 파일 옵션 생략 시 숨김 입력을 두 번 받는다. 웹 앱은 누락된 DB나 키를 만들지 않는다.

## 검증 범위

[저장소 테스트](../tests/test_storage.py)는 합성 통합 2·3, 인증 재사용 차단, 원본 보존, 실패 처리, 계약 일치를 검사한다. [Compose 시험](../tests/compose_smoke.py)은 실제 이미지의 계약 파일과 설치·인증·복원을 검사한다. 구버전과 신규 버전 이미지를 로컬에 준비하면 다음과 같이 [독립 복귀 시험](../tests/rollback_smoke.py)을 실행한다.

```sh
old=$(git archive 001dc78 Dockerfile .dockerignore requirements.txt app | docker build -q -)
new=$(docker build -q .)
python tests/rollback_smoke.py "$old" "$new"
```

격리된 임시 디렉터리와 네트워크가 차단된 컨테이너에서 이전 이미지 기동, 분리, 새 이미지 기동, 직전 DB 복원 후 이전 이미지 기동과 관리자 비밀번호 검증을 수행한다. 실제 GHCR digest, 운영 장비, 승인서, 서버 실행기의 자동 복귀는 이 시험에 포함되지 않는다.
