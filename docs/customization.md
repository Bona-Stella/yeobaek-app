# CSS 수정 가이드

호스트의 `CUSTOM_DIR` 아래에 `custom.css`를 저장하고 페이지를 새로고침합니다. 로그인한 화면에서 기본 스타일 뒤에 적용합니다. 브라우저는 변경된 글꼴과 본문 크기로 페이지를 다시 계산하고 저장된 본문 위치를 복원합니다.

```css
@font-face {
  font-family: "Reader Personal";
  src: url("/api/v1/custom/fonts/personal.woff2") format("woff2");
  font-display: swap;
}
:root {
  --custom-reader-font: "Reader Personal", "Reader Noto Serif KR", serif;
  --page-gap: 36px;
  --bubble-radius: 10px;
}
:root[data-reader-theme="light"] {
  --reader-bg: #f7f0e5;
  --reader-text: #292219;
}
```

글꼴 파일은 `custom/fonts/personal.woff2`에 두고 뷰어 설정에서 `사용자 글꼴`을 선택합니다. `.woff2`, `.woff`, `.otf`, `.ttf`를 지원합니다. 이름에는 영문, 숫자, 하이픈, 밑줄을 사용할 수 있습니다. 글꼴에는 사용 권한이 있어야 합니다.

| 변수 | 기본값 |
| --- | --- |
| `--reader-bg`, `--reader-text` | 다크 `#121212`, `#d4d4d4` |
| `--reader-font`, `--reader-font-size`, `--reader-line-height`, `--reader-letter-spacing` | 한국어 명조 우선, 19px, 1.55, .3px |
| `--page-padding`, `--page-vertical-padding`, `--page-gap` | 좁은 화면 16px, 그 외 24px. 펼침 간격 32px |
| `--bubble-bg`, `--bubble-radius`, `--bubble-tail` | 다크 `#292929`, 7px, 7px |
| `--bubble-padding-y`, `--bubble-padding-x` | 6px, 11px |
| `--page-turn-duration` | 250ms. 뷰어 설정과 시스템 동작 감소 설정을 따름 |

페이지를 측정하는 `.page-measure`와 화면의 `.reader-page`는 같은 패딩과 본문 스타일을 씁니다. 레이아웃을 수정할 때는 `.page-copy`와 `.reader-line`의 줄바꿈과 높이 계산이 양쪽에서 같아야 합니다. 특정 페이지 위치에만 영향을 주는 선택자와 `display:none`은 측정 결과가 달라지므로 주의하세요. 운영자가 제공하는 외부 CSS와 글꼴 외의 리소스는 same-origin 정책 및 CSP 범위에서만 불러옵니다.

뷰어 설정의 **상하 여백**은 1·2페이지 모드 본문의 위와 아래에 각각 적용됩니다. 한 페이지에 들어가는 줄 수를 늘리려면 휠에서 이 값을 줄입니다. 자동값은 좌우 여백을 따르며, 고정 도구 모음과 기기 안전 영역은 본문 영역과 별도로 확보합니다.
