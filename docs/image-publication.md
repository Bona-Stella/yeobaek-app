# YEOBAEK CI 및 이미지 게시

[Reader checks](../.github/workflows/check.yml)의 필수 검사 이름은 `test`입니다. `main` 대상 PR과 `main` 푸시에서 Python 테스트, 브라우저 테스트, 의존성 감사, Compose 스모크 테스트를 실행합니다. 포크 PR은 기본 `pull_request` 이벤트와 읽기 권한으로 실행합니다.

보호된 `main` 푸시에서 `test`가 성공하면 해당 커밋의 추적된 소스만 사용해 Linux AMD64 이미지를 빌드합니다. 모든 이미지 레이어에서 운영 데이터 경로와 개인 파일 유형을 검사하고 앱 디렉터리에는 앱 코드·정적 리소스만 허용합니다. Trivy의 High·Critical 취약점 또는 시크릿 발견, 검사 도구/DB 오류가 발생하면 게시가 중단됩니다. 검사를 통과한 이미지 아카이브는 SHA-256과 함께 같은 실행의 게시 작업으로 전달합니다.

게시 작업에서만 `packages: write`와 내장 `GITHUB_TOKEN`을 사용합니다. `ghcr.io/bona-stella/yeobaek-app`에 `v0.2.0` 형식의 버전 태그와 `sha-<전체 커밋 SHA>` 태그를 게시합니다. 버전 태그는 같은 앱 버전의 후속 빌드를 가리킬 수 있습니다. 특정 이미지를 고정하려면 Actions 요약에 표시되는 `ghcr.io/bona-stella/yeobaek-app@sha256:…`를 사용합니다. 두 태그의 레지스트리 digest가 일치해야 게시 작업이 성공합니다. OCI 라벨에 소스 저장소, 커밋, 앱 버전을 기록합니다.

관리자는 `main`의 필수 상태 검사 `test`를 유지하고 PR 검토와 병합을 진행합니다. 최초 게시가 끝나면 GitHub Packages에서 이미지의 공개 범위와 저장소 연결을 확인합니다. 공개로 설정한 뒤에는 인증 없이 digest로 이미지를 내려받을 수 있는지 확인합니다. GitHub의 패키지 공개 설정은 저장소 공개 범위와 별도로 관리합니다. [GHCR 패키지 공개 설정](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility)

대상 운영 주소는 `https://novel.comma.my`입니다. 이 워크플로는 레지스트리 게시 단계에서 종료됩니다.
