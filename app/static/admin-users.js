import { api, el, errorText } from './api.js';
import { showToast } from './toast.js';

function roleSelect(value = 'reader') {
  const select = el('select', { name: 'role' },
    el('option', { value: 'reader' }, '일반 사용자'),
    el('option', { value: 'admin' }, '관리자'));
  select.value = value;
  return select;
}

export async function adminUsers(signal) {
  const list = el('ul', { class: 'admin-user-list' });
  const paging = el('div', { class: 'actions' });
  const roles = roleSelect();
  const create = el('button', { type: 'submit', class: 'primary' }, '계정 생성');
  const form = el('form', { class: 'admin-create-user', onsubmit: async event => {
    event.preventDefault();
    if (create.disabled) return;
    const payload = Object.fromEntries(new FormData(form));
    create.disabled = true;
    try {
      const account = await api('/admin/users', { method: 'POST', body: payload });
      form.reset();
      roles.value = 'reader';
      if (await load(0)) showToast(account.username + ' 계정을 만들었습니다.');
    } catch (error) { if (!signal.aborted) showToast(errorText(error), { error: true }); }
    finally { create.disabled = false; }
  } },
  el('label', { class: 'field' }, '새 사용자 아이디',
    el('input', { name: 'username', type: 'text', maxlength: 64, required: true, autocomplete: 'off',
      autocapitalize: 'none', spellcheck: 'false' })),
  el('label', { class: 'field' }, '초기 비밀번호',
    el('input', { name: 'password', type: 'password', minlength: 15, maxlength: 256,
      required: true, autocomplete: 'new-password' })),
  el('label', { class: 'field' }, '초기 권한', roles), create);

  function accountRow(account) {
    const select = roleSelect(account.role);
    let savedRole = account.role;
    const save = el('button', { type: 'submit', disabled: true }, '권한 저장');
    select.addEventListener('change', () => { save.disabled = select.value === savedRole; });
    const change = el('form', { class: 'actions', onsubmit: async event => {
      event.preventDefault();
      if (save.disabled) return;
      select.disabled = save.disabled = true;
      try {
        const result = await api('/admin/users/' + account.id + '/role', {
          method: 'PUT', body: { role: select.value },
        });
        if (result.requires_login) {
          location.replace('/login');
          return;
        }
        savedRole = result.role;
        if (!signal.aborted) showToast(account.username + '의 권한을 변경했습니다.');
      } catch (error) { if (!signal.aborted) showToast(errorText(error), { error: true }); }
      finally {
        select.disabled = false;
        save.disabled = select.value === savedRole;
      }
    } }, el('label', { class: 'field' }, account.username + ' 권한', select), save);
    const state = [account.is_current ? '현재 로그인 계정' : '', account.enabled ? '' : '비활성'].filter(Boolean);
    return el('li', {}, el('div', {}, el('strong', {}, account.username),
      state.length ? el('p', { class: 'muted small' }, state.join(' · ')) : null), change);
  }

  async function load(offset) {
    try {
      const { items, next_offset } = await api('/admin/users?offset=' + offset, { signal });
      list.replaceChildren(...items.map(accountRow));
      paging.replaceChildren(...[
        offset > 0 ? el('button', { type: 'button', onclick: () => load(Math.max(0, offset - 50)) }, '이전 목록') : null,
        next_offset !== null ? el('button', { type: 'button', onclick: () => load(next_offset) }, '다음 목록') : null,
      ].filter(Boolean));
      return !signal.aborted;
    } catch (error) {
      if (error.status === 401 && !list.isConnected) throw error;
      if (!signal.aborted) showToast(errorText(error), { error: true });
    }
  }

  await load(0);
  return el('div', { class: 'user-settings admin-accounts' },
    el('section', { class: 'admin-account-panel', 'aria-labelledby': 'admin-create-title' },
      el('h2', { id: 'admin-create-title' }, '새 계정'),
      el('p', { class: 'muted small' }, '초기 비밀번호는 15자 이상입니다. 새 사용자는 첫 로그인에서 인증 앱을 등록합니다.'),
      form),
    el('section', { class: 'admin-account-panel', 'aria-labelledby': 'admin-list-title' },
      el('h2', { id: 'admin-list-title' }, '계정과 권한'),
      el('p', { class: 'muted small' }, '일반 사용자는 서재와 본인 설정을 사용합니다. 관리자는 사용자와 라이브러리도 관리할 수 있습니다. 권한이 바뀐 계정은 다시 로그인합니다.'),
      list, paging));
}
