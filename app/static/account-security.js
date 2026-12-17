import { api, el, errorText, setCsrf } from './api.js';
import { showToast } from './toast.js';

function passwordField(label, name, autocomplete) {
  return el('label', { class: 'field' }, label, el('input', {
    name, type: 'password', autocomplete, required: true, maxlength: 256,
    minlength: autocomplete === 'new-password' ? 15 : null,
  }));
}

function codeField(label, name = 'code') {
  return el('label', { class: 'field' }, label, el('input', {
    name, type: 'text', inputmode: 'numeric', autocomplete: 'one-time-code',
    required: true, pattern: '[0-9]{6}', maxlength: 6,
  }));
}

export function accountSecurity(me, signal) {
  const panel = el('div', { class: 'account-security-panel', id: 'account-security-panel', hidden: true });
  const status = el('p', { class: 'muted small', role: 'status' });
  const password = el('button', { type: 'button', 'aria-controls': panel.id,
    onclick: () => show(password, '비밀번호 변경', passwordForm()) }, '비밀번호 변경');
  const totp = el('button', { type: 'button', 'aria-controls': panel.id, onclick: loadSetup });
  const recovery = el('button', { type: 'button', 'aria-controls': panel.id, onclick: () => {
    show(recovery, '복구 코드 재발급', form([
      el('p', { class: 'muted small' }, '새 코드 10개를 발급하면 이전 복구 코드는 만료됩니다.'),
      codeField('현재 인증 앱 코드', 'current_code'),
    ], '새 복구 코드 발급', async data => {
      const result = await api('/auth/recovery/reissue', { method: 'POST', body: { code: data.get('current_code') } });
      showRecovery(result, '복구 코드를 재발급했습니다.');
    }));
  } }, '복구 코드 재발급');
  let opener;

  function update() {
    status.textContent = me.totp_enabled ? '인증 앱을 사용 중입니다.' : '등록된 인증 앱이 없습니다.';
    totp.textContent = me.totp_enabled ? '인증 앱 변경' : '인증 앱 등록';
    password.setAttribute('aria-expanded', String(opener === password));
    totp.setAttribute('aria-expanded', String(opener === totp));
    recovery.hidden = !me.totp_enabled;
    recovery.setAttribute('aria-expanded', String(opener === recovery));
  }

  function show(button, title, content) {
    opener = button;
    panel.hidden = false;
    panel.replaceChildren(el('h3', {}, title), content);
    update();
  }

  function close(message) {
    panel.replaceChildren();
    panel.hidden = true;
    const target = opener;
    opener = null;
    update();
    if (message && !signal.aborted) showToast(message);
    target?.focus({ preventScroll: true });
  }

  function form(fields, actionLabel, action) {
    const submit = el('button', { type: 'submit', class: 'primary' }, actionLabel);
    const cancel = el('button', { type: 'button', onclick: () => close() }, '취소');
    const form = el('form', { class: 'account-security-form', onsubmit: async event => {
      event.preventDefault();
      if (submit.disabled) return;
      submit.disabled = cancel.disabled = password.disabled = totp.disabled = recovery.disabled = true;
      try { await action(new FormData(form)); }
      catch (problem) {
        if (form.isConnected) showToast(errorText(problem), { error: true });
      } finally { submit.disabled = cancel.disabled = password.disabled = totp.disabled = recovery.disabled = false; }
    } }, fields, el('div', { class: 'actions' }, submit, cancel));
    return form;
  }

  function currentFields() {
    return [
      passwordField('현재 비밀번호', 'current_password', 'current-password'),
      me.totp_enabled ? codeField('현재 인증 앱 코드') : null,
    ];
  }

  function currentCredentials(data) {
    return { current_password: data.get('current_password'), code: data.get('code') ?? '' };
  }

  function passwordForm() {
    return form([
      ...currentFields(),
      passwordField('새 비밀번호', 'new_password', 'new-password'),
      passwordField('새 비밀번호 확인', 'confirmation', 'new-password'),
      el('p', { class: 'muted small' }, '15자 이상 입력하세요. 변경하면 다른 기기에서 로그아웃됩니다.'),
    ], '비밀번호 저장', async data => {
      const new_password = data.get('new_password');
      if (new_password !== data.get('confirmation')) throw new Error('password_mismatch');
      const result = await api('/auth/password', {
        method: 'PUT', body: { ...currentCredentials(data), new_password },
      });
      setCsrf(result.csrf);
      close('비밀번호를 변경했습니다. 다른 기기에서 로그아웃되었습니다.');
    });
  }

  function showRecovery(result, message) {
    setCsrf(result.csrf);
    if (!opener || !panel.isConnected) return;
    panel.replaceChildren(el('h3', {}, '새 복구 코드'),
      el('p', { class: 'muted small' }, '일회용 복구 코드를 안전한 곳에 저장하세요. 이전 코드와 다른 기기의 로그인은 만료되었습니다.'),
      el('ol', { class: 'codes' }, result.recovery_codes.map(code => el('li', {}, el('code', {}, code)))),
      el('button', { type: 'button', class: 'primary', onclick: () => close(message) }, '저장했어요'));
  }

  async function loadSetup() {
    if (totp.disabled) return;
    totp.disabled = true;
    const loading = el('p', { role: 'status', class: 'muted small' }, '등록 QR을 불러오는 중입니다.');
    show(totp, '새 인증 앱 연결', loading);
    try {
      const setup = await api('/auth/totp/setup', { method: 'POST' });
      if (!loading.isConnected) return;
      panel.replaceChildren(el('h3', {}, '새 인증 앱 연결'),
        el('p', { class: 'muted small' }, '인증 앱에서 QR을 스캔하거나 아래 등록 키를 입력하세요.'),
        el('img', { class: 'account-totp-qr', src: 'data:image/png;base64,' + setup.qr, alt: '인증 앱 등록용 QR 코드' }),
        el('p', {}, el('code', { class: 'account-totp-key' }, setup.secret)),
        form([
          me.totp_enabled ? codeField('기존 인증 앱 코드', 'current_code') : null,
          codeField('새 인증 앱 코드'),
        ], '인증 앱 등록 완료', async data => {
          const result = await api('/auth/totp/setup/confirm', { method: 'POST',
            body: { code: data.get('code'), current_code: data.get('current_code') ?? '' } });
          me.totp_enabled = true;
          update();
          showRecovery(result, '인증 앱을 등록했습니다.');
        }));
    } catch (problem) {
      if (loading.isConnected) {
        close();
        showToast(errorText(problem), { error: true });
      }
    } finally { totp.disabled = false; }
  }

  addEventListener('pagehide', () => { if (opener) close(); }, { signal });
  update();
  return el('section', { class: 'user-settings-row', 'aria-labelledby': 'user-security-title' },
    el('div', {}, el('h2', { id: 'user-security-title' }, '계정 보안'), status),
    el('div', { class: 'actions' }, password, totp, recovery), panel);
}
