# 보안 운영

인증과 진행률 API는 하나의 origin을 기준으로 동작합니다. TOTP를 설정한 세션만 보호 API와 파일에 접근하며, 서버 세션은 읽기 기록의 소유자와 관리자 역할을 결정합니다. 기본 배포에는 TOTP가 필요합니다. `TOTP_REQUIRED=false`는 명시적인 격리 환경 설정입니다. 이 설정에서도 이미 등록한 계정과 복구 또는 초기화 후 재등록을 기다리는 계정에는 TOTP가 적용됩니다. 공개 운영 게이트는 TOTP를 켠 상태에서 검증합니다.

DB와 보안 키 백업은 접근 권한을 제한합니다. 앱과 프록시 로그에서 Cookie, CSRF 헤더, 요청 본문과 응답 내용을 수집하지 않습니다. 프록시는 인증 및 본문 응답을 캐시하지 않습니다. 프록시 연결 수와 요청 수 제한도 사이트 운영 조건에 맞게 설정합니다. SQLite의 앱 제한은 단일 배포 단위에서 동작합니다.

구현에는 Argon2id(19 MiB, 2회, 병렬도 1), PyOTP, AES-GCM 및 고엔트로피 불투명 서버 세션을 사용합니다. 마지막 수락 TOTP 시간 단계를 계정에 기록하며 복구·챌린지 소모와 세션 발급을 SQLite 트랜잭션에 둡니다. [OWASP Password Storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) · [PyOTP 문서](https://pyauth.github.io/pyotp/)

배포 전 [수동 인수 체크리스트](manual-tests.md)에 실제 HTTPS, 프록시 주소 인식, 직접 포트 노출, 복구와 백업 결과를 기록합니다. 이미지의 운영체제 패키지 검토와 취약점 검사도 배포 후보에서 수행합니다.
