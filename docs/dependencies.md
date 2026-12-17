# 의존성 및 라이선스

정확한 버전과 배포 파일 해시는 `requirements.txt`와 `requirements-dev.txt`에 고정합니다. Python 베이스 이미지의 다중 플랫폼 digest는 `Dockerfile`에 기록합니다. 작업 중 설치된 패키지 메타데이터와 라이선스 고지 문서에서 확인한 직접 런타임 의존성입니다.

| 의존성 | 라이선스 |
| --- | --- |
| FastAPI, argon2-cffi, PyOTP | MIT |
| Starlette, Uvicorn | BSD 3-Clause |
| Jinja2 | BSD |
| cryptography | Apache-2.0 또는 BSD-3-Clause |
| Segno | BSD |
| regex | Apache-2.0 및 CNRI-Python |
| Pillow | MIT-CMU |
| Watchdog | Apache-2.0 |

넘김 효과는 브라우저의 requestAnimationFrame과 CSS 2D 변환으로 구현합니다. 아래의 한국어 독서 글꼴은 앱에서 로컬로 제공합니다. 실제 이미지 배포 전 패키지의 라이선스 파일과 OS 패키지를 포함한 고지를 검토합니다.


## 독서용 글꼴

Noto Sans KR과 Noto Serif KR은 SIL Open Font License 1.1을 따릅니다. Google Fonts 저장소의 고정 리비전 `214da10a99e5a6d390cb7465c4bd217f4d3f41ce`에서 가져온 변수 글꼴을 FontTools 4.69.1로 400 굵기의 WOFF2로 변환했습니다. 전체 문자 매핑을 유지했습니다. 브라우저는 읽기 설정에서 선택한 서체를 앱 서버에서 내려받습니다. [공식 Noto 안내](https://github.com/notofonts/noto-docs/blob/main/docs/website/use.md)

| 파일 | SHA-256 | 라이선스 원문 |
| --- | --- | --- |
| `noto-sans-kr-400.woff2` | `b0b3fc1c888af1037ff6d87d645bdfa93e0c4f11c6aaf7ade82fc4a47242f0ba` | [OFL](../app/static/fonts/noto-sans-kr-OFL.txt) |
| `noto-serif-kr-400.woff2` | `b56e72247ac989c3d4a4b5396a7bb134ae28dab2cb46029238764bbe71a22dba` | [OFL](../app/static/fonts/noto-serif-kr-OFL.txt) |
