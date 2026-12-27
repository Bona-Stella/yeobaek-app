# HTTP API

HTML 진입점은 `/`, `/novels/{id}`, `/read/{id}`, `/settings`, `/login`입니다. JSON API는 `/api/v1` 아래에 있으며 [아키텍처의 API 목록](../ARCHITECTURE.md#5-api-계약-v1)을 사용합니다. 쿠키로 세션을 확인하고 모든 쓰기에는 같은 origin과 `X-CSRF-Token`이 필요합니다. 클라이언트는 `GET /auth/state`로 현재 로그인 단계를 알아내며 `GET /auth/nonce`로 새 로그인 CSRF 토큰을 받을 수 있습니다. 사용자 인증 후 `GET /me`에서 세션용 토큰과 `totp_enabled`를 받습니다.

비밀번호를 바꿀 때는 `PUT /auth/password`에 `current_password`, `new_password`와 등록된 인증 앱이 있으면 `code`를 보냅니다. 인증 앱 등록·교체 QR은 로그인 후 본문 없이 `POST /auth/totp/setup`으로 받습니다. 새 앱에서 생성한 `code`와 교체 시 기존 앱의 `current_code`를 같은 세션의 `POST /auth/totp/setup/confirm`으로 보냅니다. `POST /auth/recovery/reissue`에 현재 인증 앱의 `code`를 보내면 복구 코드를 재발급합니다. 등록 완료와 복구 코드 재발급은 새 일회용 코드 10개를 반환합니다. 보안 변경이 완료되면 현재 세션과 CSRF 토큰을 갱신하고 이전 로그인 세션을 만료시킵니다.

목록은 `{items, next_offset}`를 사용합니다. 작품 검색의 `q`는 제목과 작가에 적용되고 `category`와 함께 사용할 수 있습니다. `GET /novels/categories`는 현재 열람 가능한 작품에 지정된 분류를 `items`로, 미분류 작품까지 합친 전체 작품 수를 `total`로 반환합니다. 작품 목록의 `recent=true`는 본인의 이어 읽기를 가장 최근에 저장된 순서로 반환합니다. `updated_at`은 Unix 초이며 소수점 이하를 포함할 수 있습니다. 회차 목록과 회차 상세는 `filename`에 확장자를 포함한 파일명을 반환합니다. 작품 응답은 이어 읽을 회차의 파일명을 `resume_filename`에 반환합니다. 이어 읽기 기록이 없으면 이 값은 `null`입니다. 회차 목록에는 해당 사용자 읽기 기록이 남은 제거 회차가 `available: 0`으로 포함될 수 있습니다. 표지, CSS, 글꼴은 각각 인증된 리소스 URL로 접근합니다.

`GET /novels/{id}/chapters`는 `sort=asc`(기본) 또는 `sort=desc`로 정렬합니다. `number`를 지정하면 파일에서 인식한 번호가 일치하는 첫 번째 열람 가능 회차가 포함된 구간을 반환합니다. 응답에는 전체 목록 길이 `total`, 구간 시작 위치 `offset`, 대상 회차 `target_id`가 포함됩니다. 대상이 없으면 `target_id`는 `null`입니다. 작품 상세의 `first_chapter_id`는 정렬과 무관하게 첫 번째 열람 가능 회차를 가리킵니다.

서재에서 `GET /novels?include_shelf=true`를 요청하면 `shelf`에 전체 분류 목록(`items`), 전체 작품 수(`total`), 최근 스캔의 변경 식별자(`revision`)가 함께 반환됩니다. 검색 조건은 작품 목록에만 적용합니다. 최근 스캔이 없거나 실패했으면 `revision`은 `null`입니다.

`GET /chapters/{id}/content?include_chapter=true`는 본문과 같은 버전의 회차 상세 정보를 `chapter`에 함께 반환합니다. 뷰어는 첫 번째 본문 요청에서만 이 옵션을 사용합니다. 두 옵션 모두 생략하면 기존 응답 형식을 유지합니다.

본문 응답에는 `start`, `end`, `length`, `next_start`, `content_version`, `lines`가 있습니다. 범위는 UTF-16이며 끝 위치를 포함하지 않습니다. `lines`의 각 항목에는 `paragraph_index`, `line_start`, `start`, `end`, `text`, `dialogue`, `line_end`, `newline`이 있습니다. `newline`이 true면 해당 범위에 논리 LF 하나를 포함합니다. 요청 범위를 그라핌 경계에 맞춰 조정합니다. 요청을 이어갈 때는 응답의 `next_start`를 사용하세요.

### 개인 서재 및 책갈피

- `GET /novels`는 `reading=all|unread|reading|paused|finished`, `favorites=true`, `sort=title|recent|added`를 지원합니다. 작품의 `reading_state`는 화면에 적용할 상태, `manual_state`는 활성화된 수동 지정값, `work_pct`는 실제 회차 기록의 평균입니다. `recent=true`는 숨긴 작품을 제외합니다.
- `PATCH /novels/{id}/shelf`는 현재 계정의 `favorite`, `hidden`을 부분 변경합니다. `app/api.py`의 `MANUAL_READING_STATE` 기본값은 `False`입니다. 이때 `manual_enabled=false`이며 기존 수동 지정값은 보존하고 회차 기록으로 상태를 계산합니다. `status`는 초기화용 `auto`만 허용하며 `paused`와 `finished` 지정은 422로 거부합니다. 기능을 켜고 서버를 재시작하면 수동 지정과 상태 필터가 다시 표시됩니다. `GET /novels/{id}/jump?episode=1`은 정렬된 첫 회차의 ID를 반환합니다.
- `POST /chapters/{id}/bookmarks`에 현재 `content_version`과 `offset_utf16`을 보냅니다. 중복 위치는 한 번만 저장됩니다. `GET /novels/{id}/bookmarks`는 현재 계정의 책갈피 목록을 반환하며 `DELETE /bookmarks/{id}`로 삭제합니다. 쓰기 성공 응답은 204입니다.
- 회차 상세의 `chapter_count`는 이동 가능한 전체 회차 수, `next_size`는 다음 TXT의 바이트 수입니다.

### 읽기 기록

진행률 PUT은 회차와 작품 revision을 함께 검증합니다. 서버가 UTF-16 좌표와 파일 버전을 검증한 다음 문맥, 문단 좌표, 비율을 계산합니다. 완료 여부 변경에는 완료 API와 현재 회차 revision을 사용합니다. 설정 PUT의 본문은 `{settings, expected_revision}`입니다. 경합에서는 409와 현재 상태를 반환합니다.

JSON 오류는 `{error, data?}`입니다. 대표 코드는 `sign_in_required`(401), `csrf` 및 `admin_required`(403), `chapter_unavailable`(404), `progress_conflict` 및 `content_changed`(409), `file_too_large`(413), `invalid_encoding`(422), `rate_limited`(429)입니다. 제한 응답에는 초 단위 `Retry-After`가 포함됩니다.

읽기 초기화는 `DELETE /novels/{id}/reading-progress` 또는 `DELETE /reading-progress`로 요청합니다. 요청 계정의 회차 진행률과 이어 읽기를 해당 범위에서 지우고 204를 반환합니다. 진행률 조회의 `reading_epoch`를 위치 저장과 완료 변경에 함께 보냅니다. 초기화 전에 열린 뷰어가 이전 값으로 저장하면 409 `reading_reset`이 반환됩니다.

로그인 사용자는 `POST /library/rescan`으로 작품 폴더 스캔을 예약하고 `scan_id`를 받습니다. `GET /library/status?scan_id=...`는 예약한 스캔 완료 시 `requested_status`를 반환합니다. 읽기 기록은 스캔 트랜잭션과 별도로 유지됩니다.

사용자 관리 HTML은 `/admin/users`입니다. 관리자는 `GET /admin/users`로 계정과 권한을 조회하며 `POST /admin/users`에 `username`, `password`, `role`을 보내 새 계정을 만듭니다. `PUT /admin/users/{id}/role`에는 `{"role":"reader"}` 또는 `{"role":"admin"}`을 보냅니다. 권한 변경 시 대상의 이전 세션과 진행 중인 로그인 인증이 만료됩니다. 마지막 활성 관리자의 권한 변경은 409를 반환합니다.
