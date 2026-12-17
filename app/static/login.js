import { api, el, errorText, setCsrf } from './api.js';
import { clearToast, showToast } from './toast.js';

const root = document.querySelector('#auth-root');
const heading = document.querySelector('#heading');
const next = new URLSearchParams(location.search).get('next') || '/';
const destination = ['/settings', '/admin/users'].includes(next) || /^\/(read|novels)\/[0-9a-f]{32}$/.test(next) ? next : '/';
const destinationLabel = { '/settings': '사용자 설정으로 이동', '/admin/users': '사용자 관리로 이동' };
let generation = 0;

function field(title, attrs) {
  return el('label', { class: 'field' }, title, el('input', { required: true, ...attrs }));
}

function form(fields, label, action) {
  const button = el('button', { class: 'primary', type: 'submit' }, label);
  return el('form', { onsubmit: async event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    button.disabled = true;
    clearToast();
    try { await action(data); }
    catch (error) { showToast(errorText(error), { error: true }); }
    finally { button.disabled = false; }
  } }, fields, button);
}

function showResult(result) {
  if (result.recovery_codes) {
    heading.textContent = '복구 코드를 저장하세요';
    const list = el('ol', { class: 'codes' }, result.recovery_codes.map(
      code => el('li', {}, el('code', {}, code))));
    root.replaceChildren(el('p', { class: 'status' }, '인증 앱을 잃어버렸을 때 사용할 수 있습니다. 각 코드는 한 번만 사용할 수 있으며 이 화면에서만 확인할 수 있습니다.'),
      list, el('a', { href: destination, class: 'button primary' },
        destinationLabel[destination] ?? '서재로 이동'));
  } else if (result.stage === 'authenticated') {
    location.replace(destination);
  } else {
    render(result);
  }
}

async function startOver() {
  try { render(await api('/auth/nonce')); }
  catch (error) { showToast(errorText(error), { error: true }); }
}

function render(state) {
  setCsrf(state.csrf);
  root.setAttribute('aria-busy', 'false');
  clearToast();
  generation++;
  if (state.stage === 'authenticated') return showResult(state);
  if (state.stage === 'login') {
    heading.textContent = '내 서재에 오신 것을 환영합니다';
    root.replaceChildren(form([
      field('아이디', { name: 'username', autocomplete: 'username', maxlength: 64 }),
      field('비밀번호', { name: 'password', type: 'password', autocomplete: 'current-password', maxlength: 256 }),
      el('label', { class: 'small' }, el('input', { name: 'recovery', type: 'checkbox' }), ' 복구 코드로 로그인'),
    ], '로그인', async data => showResult(await api('/auth/login', {
      method: 'POST', body: { username: data.get('username'), password: data.get('password'),
        recovery: data.has('recovery') },
    }))));
    root.querySelector('input').focus();
    return;
  }
  const goBack = el('button', { onclick: startOver, type: 'button' }, '로그인으로 돌아가기');
  const enroll = state.stage === 'enroll';
  const recovery = state.stage === 'recovery';
  heading.textContent = enroll ? '인증 앱 등록' : recovery ? '복구 코드 확인' : '인증 코드 확인';
  const description = el('div', { class: 'status' });
  const endpoint = enroll ? '/auth/totp/enroll/confirm' :
    recovery ? '/auth/recovery/verify' : '/auth/totp/verify';
  const verify = form([
    field(recovery ? '일회용 복구 코드' : '6자리 인증 코드', {
      name: 'code', inputmode: recovery ? 'text' : 'numeric', autocomplete: 'one-time-code',
      maxlength: recovery ? 32 : 6,
    }),
  ], '확인', async data => showResult(await api(endpoint, {
    method: 'POST', body: { code: data.get('code') },
  })));
  root.replaceChildren(description, verify, el('p', {}, goBack));
  if (enroll) {
    const current = generation;
    const load = el('button', { type: 'button', onclick: async () => {
      load.disabled = true;
      try {
        const setup = await api('/auth/totp/enroll/start', { method: 'POST' });
        if (current !== generation) return;
        description.replaceChildren('인증 앱으로 QR을 스캔하거나 키를 직접 입력하세요.',
          el('img', { src: 'data:image/png;base64,' + setup.qr, alt: '인증 앱 등록용 QR 코드' }),
          el('code', {}, setup.secret));
        verify.hidden = false;
        verify.querySelector('input').focus();
      } catch (error) {
        showToast(errorText(error), { error: true });
        load.disabled = false;
      }
    } }, '등록 키 표시');
    verify.hidden = true;
    description.append(load);
  } else {
    if (recovery) description.textContent = '복구 후 인증 앱을 다시 등록합니다.';
    verify.querySelector('input').focus();
  }
}

try { render(await api('/auth/state')); }
catch (error) { showToast(errorText(error), { error: true }); }
