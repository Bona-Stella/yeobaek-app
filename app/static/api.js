let csrf = '';
export function setCsrf(value) { csrf = value; }

export class RequestError extends Error {
  constructor(response, result) {
    super(result.error || 'request_failed');
    this.status = response.status;
    this.data = result.data;
    this.retry = response.headers.get('Retry-After');
  }
}

export async function api(path, { method = 'GET', body, keepalive, signal } = {}) {
  const headers = {};
  if (method !== 'GET') headers['X-CSRF-Token'] = csrf;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch('/api/v1' + path, {
    method, headers, body: body === undefined ? undefined : JSON.stringify(body), keepalive, signal,
    cache: 'no-store', credentials: 'same-origin',
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new RequestError(response, result);
  return result;
}

const messages = {
  invalid_credentials: '아이디 또는 비밀번호를 확인해 주세요.',
  invalid_code: '코드가 올바르지 않거나 이미 사용되었습니다.',
  code_reused: '이미 사용한 코드입니다. 인증 앱에 다음 코드가 표시되면 입력하세요.',
  totp_required: '인증 앱을 먼저 등록해 주세요.',
  invalid_current_password: '현재 비밀번호를 확인해 주세요.',
  invalid_new_password: '새 비밀번호는 15~256자, UTF-8로 최대 1024바이트까지 입력할 수 있습니다.',
  password_unchanged: '현재와 다른 비밀번호를 입력해 주세요.',
  password_mismatch: '새 비밀번호와 확인 값이 일치하지 않습니다.',
  admin_required: '관리자 권한이 필요합니다.',
  invalid_username: '아이디는 영문자 또는 숫자로 시작하며 영문자, 숫자, 점, 밑줄, 하이픈으로 3~64자를 입력할 수 있습니다.',
  username_taken: '이미 사용 중인 아이디입니다.',
  user_unavailable: '계정을 찾을 수 없습니다.',
  last_admin: '활성 관리자가 한 명 이상 필요합니다. 다른 관리자를 먼저 지정해 주세요.',
  challenge_expired: '인증 시간이 지났습니다. 다시 로그인해 주세요.',
  challenge_exhausted: '코드 입력 횟수를 초과했습니다. 잠시 후 다시 로그인해 주세요.',
  rate_limited: '요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.',
  csrf: '인증 정보가 만료되었습니다. 화면을 새로고침해 주세요.',
  sign_in_required: '로그인이 필요합니다.',
  invalid_encoding: '이 회차의 TXT 인코딩을 읽을 수 없습니다.',
  file_too_large: '이 파일은 허용 용량을 초과했습니다.',
  file_unavailable: '파일을 열 수 없습니다.',
  chapter_unavailable: '이 회차를 열 수 없습니다.',
  novel_unavailable: '작품을 열 수 없습니다.',
  file_changed: '파일이 변경 중입니다. 잠시 후 다시 시도해 주세요.',
  content_changed: '회차 본문이 변경되었습니다. 다시 열어 주세요.',
  layout_too_small: '현재 화면에서 페이지를 표시할 공간이 부족합니다.',
};
export function errorText(error) {
  return messages[error.message] || '처리하지 못했습니다. 잠시 후 다시 시도해 주세요.';
}

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'class') node.className = value;
    else if (value === true) node.setAttribute(key, '');
    else if (value !== false && value != null) node.setAttribute(key, value);
  }
  node.append(...children.flat().filter(child => child != null));
  return node;
}
