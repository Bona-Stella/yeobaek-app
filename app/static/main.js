import { api, el, errorText, setCsrf } from './api.js';
import { accountSecurity } from './account-security.js';
import { adminUsers } from './admin-users.js';
import { iconControl, iconSvg } from './icons.js';
import { Reader } from './reader.js';
import { clearProgressRecovery, recoverProgress } from './progress.js';
import { applySettings, settingsDialog } from './settings.js';
import { ChapterStore, chapterTitle } from './text-model.js';
import { clearToast, showToast } from './toast.js';
import { clearViews, releaseCover, showView, useCover } from './view-cache.js';

const app = document.querySelector('#app');
let reader;
let userSettingsPanel;
let me;
let preferences;
let view = 0;
let routeController;
const chapters = new ChapterStore();

function confirmReadingReset(opener, novel = null) {
  const title = novel ? '이 작품의 읽기 기록 초기화' : '전체 읽기 기록 초기화';
  const message = novel ? '‘' + novel.title + '’의 읽던 위치와 읽음 표시를 모두 지웁니다.' :
    '내 서재 모든 작품의 읽던 위치와 읽음 표시를 지웁니다.';
  const cancel = el('button', { type: 'button', autofocus: true, onclick: () => dialog.close() }, '취소');
  const confirm = el('button', { class: 'reset-confirm', type: 'button', onclick: async () => {
    confirm.disabled = cancel.disabled = true;
    try {
      await api(novel ? '/novels/' + novel.id + '/reading-progress' : '/reading-progress', { method: 'DELETE' });
      clearViews();
      dialog.close();
      if (novel) await route();
      else clearProgressRecovery(me.username);
      showToast('읽기 기록을 초기화했습니다.');
    } catch (error) {
      showToast(errorText(error), { error: true, host: dialog });
    } finally {
      confirm.disabled = cancel.disabled = false;
    }
  } }, '초기화');
  const dialog = el('dialog', { 'aria-labelledby': 'reset-title', 'aria-describedby': 'reset-description' },
    el('h2', { id: 'reset-title' }, title),
    el('p', { id: 'reset-description', class: 'muted' }, message + ' 복구할 수 없습니다.'),
    el('div', { class: 'actions' }, cancel, confirm));
  dialog.addEventListener('cancel', event => {
    if (confirm.disabled) event.preventDefault();
  });
  dialog.addEventListener('close', () => {
    clearToast(dialog);
    dialog.remove();
    if (opener.isConnected) opener.focus();
  }, { once: true });
  document.body.append(dialog);
  dialog.showModal();
}

function headline(title, details) {
  return el('header', { class: 'page-intro' }, el('h1', {}, title),
    details ? el('p', { class: 'muted' }, details) : null);
}

async function logout() {
  try {
    await api('/auth/logout', { method: 'POST' });
    clearViews();
    chapters.clear();
    clearProgressRecovery(me.username);
    location.replace('/login');
  } catch (error) { showToast(errorText(error), { error: true }); }
}

function bookDetails(item) {
  return [item.author, item.category, item.status, item.chapter_count + '화'].filter(Boolean).join(' · ');
}

function connectSuggestions(form, input, signal, shelfSearch) {
  const clear = iconControl('clear', '검색어 지우기', { hidden: !input.value });
  clear.classList.add('search-clear');
  input.after(clear);
  clear.addEventListener('pointerdown', event => event.preventDefault());
  clear.addEventListener('click', () => {
    if (composing) input.blur();
    composing = false;
    input.value = '';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.focus({ preventScroll: true });
  });
  const results = el('div', { class: 'search-results', hidden: true, 'aria-live': 'polite' });
  form.append(results);
  let timer;
  let request;

  let composing = false;

  function cancelPending() {
    clearTimeout(timer);
    request?.abort();
  }

  function replaceResults(...children) {
    results.querySelectorAll('a').forEach(releaseCover);
    results.replaceChildren(...children);
    results.hidden = !children.length;
    results.removeAttribute('aria-busy');
  }

  function close() {
    cancelPending();
    replaceResults();
  }

  function showMatches({ items, next_offset }, q) {
    const rows = items.slice(0, 8).map(item => {
      const cover = coverFor(item);
      cover.querySelector('span').replaceChildren(iconSvg('book'));
      return el('a', { href: '/novels/' + item.id }, cover,
        el('span', {}, el('strong', {}, item.title), el('span', { class: 'small muted' }, bookDetails(item))));
    });
    if (!items.length) rows.push('검색 결과가 없습니다.');
    if (items.length > 8 || next_offset != null) {
      const url = shelfSearch ? location.href : '/?' + new URLSearchParams({ q });
      rows.push(el('a', { href: url, class: 'search-all' }, '검색 결과 전체 보기'));
    }
    replaceResults(...rows);
  }

  // The shelf already fetches filtered books. Reuse that response for its dropdown.
  let lastMatches;
  if (shelfSearch) {
    shelfSearch.lookupFailed = error => {
      if (results.hasAttribute('aria-busy')) replaceResults(errorText(error));
    };
    shelfSearch.publish = (result, q) => {
      lastMatches = { result, q };
      if (q && input.value.trim() === q && results.hasAttribute('aria-busy') && !composing) {
        showMatches(result, q);
      }
    };
  }

  function schedule() {
    cancelPending();
    const q = input.value.trim();
    if (!q || signal.aborted) return replaceResults();
    results.setAttribute('aria-busy', 'true');
    if (shelfSearch) {
      if (lastMatches?.q === q) showMatches(lastMatches.result, q);
      return;
    }
    request = new AbortController();
    const active = request.signal;
    timer = setTimeout(async () => {
      try {
        const result = await api('/novels?' + new URLSearchParams({ q, limit: 8 }), { signal: active });
        if (!active.aborted) showMatches(result, q);
      } catch (error) {
        if (!active.aborted) replaceResults(errorText(error));
      }
    }, 200);
  }

  input.addEventListener('compositionstart', () => {
    composing = true;
    cancelPending();
  });
  input.addEventListener('compositionend', () => {
    composing = false;
    if (document.activeElement === input) schedule();
  });
  input.addEventListener('input', event => {
    clear.hidden = !input.value;
    if (composing || event.isComposing) cancelPending();
    else schedule();
  });
  form.addEventListener('submit', event => {
    if (composing) event.preventDefault();
    else close();
  });
  input.addEventListener('focus', () => { if (results.hidden) schedule(); });
  results.addEventListener('click', event => {
    if (event.target.closest('a')?.href === location.href && !event.metaKey && !event.ctrlKey) {
      event.preventDefault();
      if (!shelfSearch) {
        input.value = '';
        clear.hidden = true;
      }
      close();
      input.blur();
      scrollTo(0, 0);
    }
  });
  form.addEventListener('keydown', event => {
    if (composing || event.isComposing) return;
    if (event.key === 'Escape' && (!results.hidden || results.hasAttribute('aria-busy'))) {
      event.preventDefault();
      input.focus();
      close();
    }
    if (results.hidden || results.hasAttribute('aria-busy')) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const links = [input, ...results.querySelectorAll('a')];
      const index = links.indexOf(event.target) + (event.key === 'ArrowDown' ? 1 : -1);
      links[(index + links.length) % links.length].focus();
    }
  });
  for (const type of ['pointerdown', 'focusin']) {
    document.addEventListener(type, event => { if (!form.contains(event.target)) close(); }, { signal });
  }
  signal.addEventListener('abort', close, { once: true });
}

function shell({ search, action } = {}) {
  const onSettings = location.pathname === '/settings';
  const searchBox = el('input', {
    type: 'search', name: 'q', value: search?.query || '', maxlength: 160,
    autocomplete: 'off', autocorrect: 'off', spellcheck: 'false', enterkeyhint: 'search',
    placeholder: '제목 또는 작가', 'aria-label': '작품 검색',
  });
  const searchForm = el('form', { class: 'shelf-search', action: '/', role: 'search' },
    searchBox, iconControl('search', '검색', { type: 'submit' }));
  connectSuggestions(searchForm, searchBox, routeController.signal, search);
  search?.connect(searchForm, searchBox);
  const nav = el('nav', { 'aria-label': '서재 메뉴' },
    action ?? iconControl('scan', '작품 스캔', { onclick: event =>
      scanLibrary(event.currentTarget, routeController.signal, () => chapters.clear()) }),
    iconControl('refresh', '새로고침', { onclick: () => location.reload() }),
    me.role === 'admin' ? iconControl('users', '사용자 관리', { href: '/admin/users',
      'aria-current': location.pathname === '/admin/users' ? 'page' : null }) : null,
    me.role === 'admin' ? iconControl('library', '라이브러리 관리', { onclick: scanDialog }) : null,
    iconControl('settings', '사용자 설정', { href: '/settings', 'aria-current': onSettings ? 'page' : null }),
    iconControl('logout', '로그아웃', { onclick: logout }));
  for (const control of nav.children) {
    control.append(el('span', { class: 'topbar-action-label', 'aria-hidden': 'true' },
      control.getAttribute('aria-label')));
  }

  const phone = matchMedia('(max-width: 599px)');
  const toggle = el('summary', { class: 'topbar-toggle', 'aria-label': '서재 메뉴' },
    el('span', { 'aria-hidden': 'true' }, '⋯'));
  const actions = el('details', { class: 'topbar-actions', open: !phone.matches }, toggle, nav);
  const { signal } = routeController;
  phone.addEventListener('change', () => { actions.open = !phone.matches; }, { signal });
  document.addEventListener('pointerdown', event => {
    if (phone.matches && actions.open && !actions.contains(event.target) && !event.target.closest?.('dialog')) {
      actions.open = false;
    }
  }, { signal });
  actions.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !phone.matches || !actions.open) return;
    event.preventDefault();
    actions.open = false;
    toggle.focus();
  });

  return el('main', { class: 'shell' },
    el('header', { class: 'topbar' },
      el('a', { class: 'brand', href: '/', 'aria-label': 'YEOBAEK 서재' },
        el('img', { class: 'brand-icon', src: '/static/icons/yeobaek-192.png', width: 40, height: 40, alt: '' }),
        'YEOBAEK'), searchForm, actions));
}

function userSettings(signal, commit) {
  const main = shell();
  const reading = el('button', { type: 'button', onclick: () => {
    if (userSettingsPanel) return;
    userSettingsPanel = settingsDialog(main, preferences, me.username, updated => {
      preferences = updated;
      applySettings(preferences.settings);
    }, reading, null, () => { userSettingsPanel = null; });
  } }, '읽기 설정');
  main.append(headline('사용자 설정'), el('div', { class: 'user-settings' },
    el('section', { class: 'user-settings-row', 'aria-labelledby': 'user-reading-title' },
      el('div', {}, el('h2', { id: 'user-reading-title' }, '읽기 환경'),
        el('p', { class: 'muted small' }, '글꼴, 여백, 보기 방식과 책장 넘김을 설정합니다.')), reading),
    el('section', { class: 'user-settings-row', 'aria-labelledby': 'user-history-title' },
      el('div', {}, el('h2', { id: 'user-history-title' }, '읽기 기록'),
        el('p', { class: 'muted small' }, '모든 작품의 이어 읽기 위치와 읽음 표시를 지웁니다.')),
      el('button', { class: 'reset-confirm', type: 'button',
        onclick: event => confirmReadingReset(event.currentTarget) }, '전체 읽기 초기화')),
    accountSecurity(me, signal),
    el('section', { class: 'user-settings-row', 'aria-labelledby': 'user-account-title' },
      el('div', {}, el('h2', { id: 'user-account-title' }, '계정'),
        el('p', { class: 'muted small' }, '아이디 ', el('strong', {}, me.username))),
      el('button', { type: 'button', onclick: logout }, '로그아웃'))));
  commit(main);
}

async function scanDialog(event) {
  const opener = event.currentTarget;
  const status = el('p', { role: 'status' }, '스캔 상태 확인 중');
  let timer;
  let requested;
  const refresh = el('button', { onclick: async () => {
    refresh.disabled = true;
    try {
      const { scan_id } = await api('/admin/library/rescan', { method: 'POST' });
      if (!dialog.open) return;
      requested = scan_id;
      clearTimeout(timer);
      showToast('스캔을 요청했습니다.', { host: dialog });
      timer = setTimeout(() => statusUpdate().catch(() => {}), 1000);
    } catch (error) {
      if (dialog.open) showToast(errorText(error), { error: true, host: dialog });
      refresh.disabled = false;
    }
  } }, '다시 스캔');
  const dialog = el('dialog', { 'aria-labelledby': 'scan-title' }, el('h2', { id: 'scan-title' }, '라이브러리 관리'),
    status, el('div', { class: 'actions' }, refresh, el('button', { onclick: () => dialog.close() }, '닫기')));
  async function statusUpdate() {
    try {
      const data = await api('/library/status' + (requested ? '?scan_id=' + requested : ''));
      if (!dialog.open) return data;
      const last = data.latest;
      if ((data.scanning || requested) && !data.requested_status) {
        timer = setTimeout(() => statusUpdate().catch(() => {}), 1500);
      } else if (last) {
        const details = last.warnings;
        status.textContent = last.status === 'ok'
          ? '작품 ' + last.novels + '개 · 회차 ' + last.chapters + '개 · 중첩 폴더 ' + (details.nested || 0) +
              '개 · 중복 번호 ' + (details.duplicate_number || 0) + '개 · 누락 구간 ' + (details.gap_before || 0) + '개'
          : '도서 폴더를 읽을 수 없어 이전 목록을 유지했습니다.';
        if (data.requested_status === 'failed') {
          showToast('스캔을 완료하지 못했습니다.', { error: true, host: dialog });
        }
        if (data.requested_status === 'ok') {
          requested = null;
          chapters.clear();
          dialog.close();
          route();
          showToast('작품 목록을 갱신했습니다.');
        }
        requested = null;
        refresh.disabled = false;
      } else status.textContent = '스캔 기록이 없습니다.';
      return data;
    } catch (error) {
      if (dialog.open) showToast(errorText(error), { error: true, host: dialog });
      refresh.disabled = false;
      throw error;
    }
  }
  dialog.addEventListener('close', () => {
    clearTimeout(timer);
    clearToast(dialog);
    dialog.remove();
    if (opener.isConnected) opener.focus();
  });
  document.body.append(dialog);
  dialog.showModal();
  statusUpdate().catch(() => {});
}

async function scanLibrary(button, signal, onComplete) {
  button.disabled = true;
  showToast('작품 폴더를 확인하는 중입니다.');
  try {
    const { scan_id } = await api('/library/rescan', { method: 'POST', signal });
    for (let attempt = 0; attempt < 60 && !signal.aborted; attempt++) {
      const { requested_status, latest } = await api('/library/status?scan_id=' + scan_id, { signal });
      if (signal.aborted) return;
      if (requested_status === 'ok') {
        await onComplete(latest);
        if (!signal.aborted) showToast('작품 목록을 갱신했습니다.');
        return;
      }
      if (requested_status === 'failed') {
        showToast('스캔을 완료하지 못했습니다. 이전 목록을 유지합니다.', { error: true });
        return;
      }
      await new Promise(resolve => setTimeout(resolve, 1000));
    }
    if (!signal.aborted) showToast('스캔이 진행 중입니다. 완료되면 작품 목록이 자동으로 갱신됩니다.');
  } catch (error) {
    if (signal.aborted || error.name === 'AbortError') return;
    if (error.status === 401) requireLogin();
    else showToast(errorText(error), { error: true });
  } finally {
    button.disabled = false;
  }
}

async function waitForCovers(ready) {
  if (!ready.length) return;
  // One slow image must not keep the previous screen on display indefinitely.
  let timeout;
  await Promise.race([Promise.all(ready), new Promise(resolve => { timeout = setTimeout(resolve, 450); })]);
  clearTimeout(timeout);
}

function coverFor(novel, ready) {
  const cover = el('div', { class: 'cover', 'aria-hidden': 'true' }, el('span', {}, novel.title));
  if (novel.cover) {
    const img = el('img', { alt: '' });
    const loaded = useCover('/api/v1/novels/' + novel.id + '/cover', img, routeController.signal, Boolean(ready));
    if (ready) ready.push(loaded);
    cover.append(img);
  }
  return cover;
}

const readDate = new Intl.DateTimeFormat('ko-KR', {
  dateStyle: 'medium', timeStyle: 'short', hourCycle: 'h23',
});

const shelfDate = new Intl.DateTimeFormat('ko-KR', {
  year: '2-digit', month: '2-digit', day: '2-digit',
});

function resumeLabel(novel) {
  return '제' + (novel.resume_position + 1) + '화';
}

function progressLabel(percent) {
  return Number.isFinite(percent) ? Math.floor(percent) + '%' : '';
}

function lastReadTime(timestamp, format = readDate) {
  if (!Number.isFinite(timestamp)) return null;
  const date = new Date(timestamp * 1000);
  if (!Number.isFinite(date.getTime())) return null;
  return el('time', { datetime: date.toISOString() }, format.format(date));
}

const readingStates = { all: '전체 상태', unread: '미열람', reading: '읽는 중', finished: '완독', paused: '보류' };
const orders = { title: '제목순', recent: '최근 읽은 순', added: '최근 추가순' };

function choices(label, options, value) {
  const select = el('select', { 'aria-label': label }, Object.entries(options).map(
    ([key, name]) => el('option', { value: key }, name)));
  if (Object.hasOwn(options, value)) select.value = value;
  return select;
}

// A shelf edit may still be saving when the user leaves the page.
const shelfWrites = new Set();

function shelfToggle(novel, key) {
  const star = key === 'favorite';
  const button = iconControl(star ? 'star' : 'eye', '');
  button.classList.add(star ? 'favorite' : 'recent-visibility');
  let saved = novel[key];
  let desired = saved;
  let saving = false;

  function paint() {
    const label = star ? novel.title + ' 즐겨찾기' :
      desired ? '이어 읽기 표시' : '이어 읽기 숨기기';
    button.setAttribute('aria-pressed', String(desired));
    button.setAttribute('aria-label', label);
    button.title = label;
    const caption = button.querySelector('.topbar-action-label');
    if (caption) caption.textContent = label;
  }

  async function save() {
    saving = true;
    try {
      while (saved !== desired) {
        const value = desired;
        await api('/novels/' + novel.id + '/shelf', {
          method: 'PATCH', body: { [key]: value }, keepalive: true,
        });
        saved = value;
        novel[key] = value;
      }
    } catch (error) {
      desired = saved;
      paint();
      if (error.status === 401) requireLogin();
      else showToast(errorText(error), { error: true });
    } finally { saving = false; }
  }

  button.onclick = () => {
    desired = !desired;
    paint();
    if (!star && matchMedia('(max-width: 599px)').matches) button.closest('details').open = false;
    if (saving) return;
    const pending = save();
    shelfWrites.add(pending);
    pending.finally(() => shelfWrites.delete(pending));
  };
  paint();
  return button;
}

function workCard(novel, ready) {
  const state = novel.completed_at ? '읽음' : '읽는 중';
  const link = el('a', { href: '/novels/' + novel.id, class: 'work' }, coverFor(novel, ready),
    el('strong', {}, novel.title),
    el('span', { class: 'small muted' }, novel.chapter_count + '화' + (novel.author ? ' · ' + novel.author : '')),
    ['paused', 'finished'].includes(novel.reading_state)
      ? el('span', { class: 'small work-progress' }, readingStates[novel.reading_state])
      : novel.resume_chapter_id ? el('span', { class: 'small work-progress' },
      resumeLabel(novel) + (novel.resume_available ? ' ' + state : ' · 파일 없음')) : null);
  return el('div', { class: 'work-card' }, link, shelfToggle(novel, 'favorite'));
}

async function shelf(current, signal, commit, after) {
  const params = new URLSearchParams(location.search);
  let query = (params.get('q') || '').slice(0, 160);
  let category = (params.get('category') || '').slice(0, 32);
  let composing = false;
  let editing = false;
  let deferredReload = false;
  let timer;
  let request;
  let paintedFilter;
  let pendingFilter;
  let recentLoaded = false;
  let nextOffset = null;
  const cards = new Map();

  signal.addEventListener('abort', () => {
    clearTimeout(timer);
    request?.abort();
  }, { once: true });

  const scanButton = iconControl('scan', '작품 스캔', { onclick: rescan });
  const search = { query, connect(form, input) {
    form.addEventListener('submit', event => {
      event.preventDefault();
      if (!composing) finishSearch();
    });
    input.addEventListener('compositionstart', () => {
      composing = true;
      beginEdit();
    });
    input.addEventListener('compositionend', () => {
      composing = false;
      scheduleSearch();
    });
    input.addEventListener('input', event => {
      if (composing || event.isComposing) beginEdit();
      else if (!input.value) finishSearch();
      else scheduleSearch();
    });

    function beginEdit() {
      clearTimeout(timer);
      editing = true;
      if (pendingFilter) request?.abort();
    }

    function scheduleSearch() {
      beginEdit();
      timer = setTimeout(finishSearch, 300);
    }

    function finishSearch() {
      clearTimeout(timer);
      query = input.value.trim();
      editing = false;
      if (deferredReload) reloadLibrary().catch(reportError);
      else refresh().catch(reportError);
    }
  } };
  const main = shell({ search, action: scanButton });
  main.classList.add('shelf');
  const totalWorks = el('p', { class: 'shelf-count muted small', hidden: true });
  const intro = headline('내 서재');
  const reading = choices('읽기 상태', readingStates, params.get('reading'));
  reading.hidden = true;
  const initialSort = params.get('sort');
  const selected = Object.hasOwn(orders, initialSort) ? initialSort : 'title';
  const sortOptions = Object.entries(orders).map(([value, label]) =>
    el('label', { class: 'sort-option' },
      el('input', { type: 'radio', name: 'sort', value, checked: value === selected }),
      iconSvg(value), label, iconSvg('check')));
  const favorites = el('input', { type: 'checkbox', checked: params.get('favorites') === 'true' });
  const reset = el('button', { type: 'button', class: 'filter-reset', onclick: () => {
    filters.elements.sort.value = 'title';
    favorites.checked = false;
    reading.value = 'all';
    updateFilters();
  } }, iconSvg('refresh'), '초기화');
  const filters = el('form', { class: 'shelf-filters', method: 'dialog', onchange: updateFilters },
    el('header', {}, el('h2', { id: 'filters-title' }, '필터 · 정렬'), reset),
    el('fieldset', {}, el('legend', {}, '정렬 기준'), sortOptions),
    reading,
    el('label', { class: 'favorites-option' }, iconSvg('star'), '즐겨찾기만 보기', favorites),
    el('button', { type: 'submit', class: 'primary' }, '완료'));
  const dialog = el('dialog', { class: 'filter-dialog', 'aria-labelledby': 'filters-title' }, filters);
  const countBadge = el('span', { class: 'filter-count', hidden: true });
  const toggle = el('button', { class: 'shelf-options', 'aria-haspopup': 'dialog', onclick: () => {
    filters.elements.sort.forEach(option => { option.autofocus = option.checked; });
    dialog.showModal();
  } }, iconSvg('filters'), '필터 · 정렬', countBadge);
  dialog.addEventListener('click', event => {
    if (event.target === dialog) dialog.close();
  });
  dialog.addEventListener('close', () => clearToast(dialog));
  function updateFilters() {
    reset.disabled = !favorites.checked && filters.elements.sort.value === 'title' && reading.value === 'all';
    refresh(deferredReload).catch(reportError);
  }
  intro.append(totalWorks, toggle, dialog);
  const recentRoot = el('section', { class: 'section' });
  const categories = el('nav', { class: 'category-tabs', 'aria-label': '작품 분류', hidden: true });
  const heading = el('h2', {});
  const works = el('div', { class: 'works' });
  const empty = el('p', { class: 'muted', hidden: true });
  const nextButton = el('button', { type: 'button', hidden: true, onclick: loadMore }, '작품 더 보기');
  main.append(intro, categories, recentRoot, el('section', { class: 'section' }, heading, works, empty,
      el('div', { class: 'list-paging' }, nextButton)));

  function reportError(error) {
    if (signal.aborted || error.name === 'AbortError') return;
    if (error.status === 401) requireLogin();
    else showToast(errorText(error), { error: true, host: dialog.open ? dialog : document.body });
  }

  function activeFilter() {
    const result = new URLSearchParams({ q: query, category });
    if (!reading.hidden && reading.value !== 'all') result.set('reading', reading.value);
    if (favorites.checked) result.set('favorites', 'true');
    const sort = filters.elements.sort.value;
    if (sort !== 'title') result.set('sort', sort);
    return result;
  }

  function updateTabs() {
    for (const button of categories.querySelectorAll('button')) {
      button.setAttribute('aria-pressed', String(button.dataset.category === category));
    }
  }

  async function prepareWorks(result, append = false) {
    const ready = [];
    const firstScreen = Math.min(12, Math.max(4, Math.floor(innerWidth / 174) * 2));
    const prepared = result.items.map((novel, index) => {
      const existing = cards.get(novel.id);
      if (existing && JSON.stringify(existing.novel) === JSON.stringify(novel)) return existing;
      // Only observe offscreen covers once the filter is committed.
      return { novel, node: index < firstScreen ? workCard(novel, ready) : null };
    });
    await waitForCovers(ready);
    return () => paintWorks(result, prepared, append);
  }

  function paintWorks(result, prepared, append) {
    const seen = new Set();
    let cursor = append ? null : works.firstElementChild;
    for (const [index, novel] of result.items.entries()) {
      const card = prepared[index];
      const old = cards.get(novel.id);
      if (old !== card) {
        if (old?.node === cursor) cursor = cursor.nextElementSibling;
        if (old) {
          releaseCover(old.node);
          old.node.remove();
        }
        card.node ??= workCard(novel);
        cards.set(novel.id, card);
      }
      seen.add(novel.id);
      if (card.node !== cursor) works.insertBefore(card.node, cursor);
      cursor = card.node.nextElementSibling;
    }
    if (!append) {
      for (const [id, { node }] of cards) {
        if (seen.has(id)) continue;
        releaseCover(node);
        node.remove();
        cards.delete(id);
      }
    }
    for (const card of cards.values()) card.pinned = card.novel.favorite;
    nextOffset = result.next_offset;
    nextButton.hidden = nextOffset === null;
    nextButton.disabled = false;
  }

  async function loadMore() {
    if (nextOffset === null || editing || pendingFilter || nextButton.disabled) return;
    const active = request;
    nextButton.disabled = true;
    const options = activeFilter();
    try {
      if (shelfWrites.size) await Promise.all(shelfWrites);
      // Unpinning can move a visible book past the page boundary. Re-read
      // the overlap and append only titles we haven't already displayed.
      const unpinned = [...cards.values()].filter(card => card.pinned && !card.novel.favorite);
      let offset = Math.max(0, nextOffset - unpinned.length);
      let result;
      do {
        options.set('offset', offset);
        result = await api('/novels?' + options, { signal: active.signal });
        if (active.signal.aborted) return;
        result.items = result.items.filter(novel => !cards.has(novel.id));
        offset = result.next_offset;
      } while (!result.items.length && offset !== null);
      const paint = await prepareWorks(result, true);
      if (!active.signal.aborted && active === request) paint();
    } catch (error) { reportError(error); }
    finally { nextButton.disabled = false; }
  }

  function paintCategories({ items, total, revision, manual_enabled }) {
    reading.hidden = !manual_enabled;
    libraryRevision = revision;
    totalWorks.textContent = '전체 작품 ' + total.toLocaleString('ko-KR') + '개';
    totalWorks.hidden = false;
    categories.hidden = !items.length && !category;
    categories.replaceChildren(...['', ...items].map(name => el('button', {
      type: 'button', 'data-category': name, onclick: () => {
        category = name;
        refresh().catch(reportError);
      },
    }, name || '전체')));
  }

  function paintRecent({ items }) {
    recentLoaded = true;
    const entries = items.map(item => {
      const progress = item.resume_available ? progressLabel(item.progress_pct) : '파일 없음';
      return el('a', { 'data-novel': item.id, href: item.resume_available ? '/read/' + item.resume_chapter_id : '/novels/' + item.id },
        el('span', {}, el('strong', {}, item.title), ' · ' + resumeLabel(item)),
        el('span', { class: 'recent-detail small muted' }, lastReadTime(item.updated_at, shelfDate),
          progress ? el('span', { class: 'recent-percent' }, progress) : null));
    });
    recentRoot.replaceChildren();
    if (entries.length) recentRoot.append(el('h2', {}, '이어 읽기'), el('div', { class: 'recent' }, entries));
  }

  async function refresh(force = false) {
    if (signal.aborted || editing) return;
    const filter = activeFilter();
    const key = filter.toString();
    if (!force && !request?.signal.aborted && (pendingFilter ?? paintedFilter) === key) return;
    request?.abort();
    const active = request = new AbortController();
    pendingFilter = key;
    const options = new URLSearchParams(filter);
    options.set('offset', 0);
    if (force) options.set('include_shelf', 'true');
    const paths = ['/novels?' + options];
    const filtered = Boolean(query || category || favorites.checked || filter.has('reading'));
    if (!filtered && (force || !recentLoaded)) paths.push('/novels?recent=true&limit=8');
    try {
      await showView(paths, async (result, recent) => {
        const paint = await prepareWorks(result);
        if (signal.aborted || active.signal.aborted || editing) return;
        if (result.shelf) {
          paintCategories(result.shelf);
          deferredReload = false;
        }
        if (recent) paintRecent(recent);
        else if (force) recentLoaded = false;
        paintedFilter = key;
        for (const key of ['q', 'category', 'sort', 'favorites', 'reading']) {
          if (filter.get(key)) params.set(key, filter.get(key));
          else params.delete(key);
        }
        const count = ['sort', 'favorites', 'reading'].filter(key => filter.has(key)).length;
        countBadge.hidden = !count;
        countBadge.textContent = String(count);
        reset.disabled = !count;
        history.replaceState(history.state, '', '/' + (params.size ? '?' + params : ''));
        search.publish(result, query);
        updateTabs();
        recentRoot.hidden = filtered;
        heading.textContent = query ? '검색 결과' : (category || '전체 작품');
        paint();
        empty.hidden = Boolean(result.items.length);
        if (!empty.hidden) empty.textContent = filtered && !query ? '조건에 맞는 작품이 없습니다.' : query ? '검색 결과가 없습니다.' : category
          ? '이 분류에 등록된 작품이 없습니다.' : '서재가 비어 있습니다.';
        commit(main);
      }, { signal: active.signal, after: shelfWrites.size ? Promise.all([after, ...shelfWrites]) : after });
    } catch (error) {
      if (!active.signal.aborted && active === request) search.lookupFailed(error);
      throw error;
    } finally {
      if (active === request) pendingFilter = null;
    }
  }

  async function reloadLibrary() {
    deferredReload = true;
    if (!editing) await refresh(true);
  }

  let libraryRevision;
  let pollTimer;
  function schedulePoll(delay = 15000) {
    clearTimeout(pollTimer);
    if (current === view) pollTimer = setTimeout(() => pollScans(), delay);
  }

  async function pollScans() {
    if (current !== view || scanButton.disabled) return;
    try {
      if (!document.hidden && !editing && !pendingFilter) {
        const { latest } = await api('/library/status', { signal });
        if (current !== view || scanButton.disabled) return;
        if (latest?.status === 'ok' && latest.revision !== libraryRevision) {
          chapters.clear();
          await reloadLibrary();
        }
      }
    } catch { /* Retry on the next background check. */ }
    schedulePoll();
  }

  async function rescan() {
    clearTimeout(pollTimer);
    await scanLibrary(scanButton, signal, async () => {
      chapters.clear();
      await reloadLibrary();
    });
    schedulePoll();
  }

  window.addEventListener('pagehide', () => clearTimeout(pollTimer), { signal });
  window.addEventListener('pageshow', event => { if (event.persisted) schedulePoll(0); }, { signal });
  signal.addEventListener('abort', () => clearTimeout(pollTimer), { once: true });
  await reloadLibrary();
  schedulePoll();
}

const warnings = { duplicate_number: '번호 중복', gap_before: '앞 회차 번호 누락',
  unrecognized_number: '회차 번호 확인 필요', file_too_large: '용량 초과' };

function manualStatus(novel) {
  if (!novel.manual_enabled) return null;
  const status = choices('읽기 상태', { auto: '자동', paused: '보류', finished: '완독' }, novel.manual_state);
  status.onchange = async () => {
    status.disabled = true;
    try {
      await api('/novels/' + novel.id + '/shelf', { method: 'PATCH', body: { status: status.value } });
      if (status.isConnected) await route({ savedScroll: scrollY });
    } catch (error) {
      status.value = novel.manual_state || 'auto';
      showToast(errorText(error), { error: true });
    } finally { status.disabled = false; }
  };
  return status;
}

async function book(id, current, signal, commit, after) {
  let novel;
  const reset = iconControl('reset', '읽기 초기화', { disabled: true,
    onclick: event => confirmReadingReset(event.currentTarget, novel) });
  const main = shell({ action: reset });
  main.classList.add('book-page');
  const summary = el('div', { class: 'book-summary' });
  const list = el('ol', { class: 'chapter-list' });
  const actions = el('div', { class: 'list-paging' });
  const saved = history.state?.chapterPage;
  const order = choices('회차 정렬', { asc: '첫화부터', desc: '최신화부터' }, saved?.sort || 'asc');
  const number = el('input', { type: 'text', inputmode: 'numeric', pattern: '[0-9]+', maxlength: 9,
    required: true, placeholder: '회차 번호', 'aria-label': '회차 번호' });
  const jump = el('form', { class: 'chapter-jump', onsubmit: event => {
    event.preventDefault();
    page(0, Number(number.value));
  } }, number, el('button', { type: 'submit' }, '이동'));
  const tools = el('div', { class: 'chapter-tools' }, el('h2', {}, '회차 목록'), order, jump);
  main.append(summary, el('section', { class: 'section' }, tools, list, actions));
  const size = 100;
  let pageRequest = 0;
  let paintedSort = order.value;
  order.onchange = () => page(0);

  function chapterPath(offset, target) {
    const params = new URLSearchParams({ offset, sort: order.value, limit: size });
    if (target != null) params.set('number', target);
    return '/novels/' + id + '/chapters?' + params;
  }

  async function page(offset, target) {
    const selected = ++pageRequest;
    try {
      await showView([chapterPath(offset, target)], data => {
        if (current !== view || selected !== pageRequest) return;
        if (target != null && !data.target_id) {
          order.value = paintedSort;
          showToast(target + '화를 찾을 수 없습니다.', { error: true });
          return;
        }
        renderPage(data);
        number.blur();
        const row = list.querySelector('.chapter-target');
        const destination = row || tools;
        destination.scrollIntoView({ block: row ? 'center' : 'start' });
        (row?.querySelector('a') || order).focus({ preventScroll: true });
      }, { signal });
    } catch (error) {
      if (selected !== pageRequest || signal.aborted) return;
      order.value = paintedSort;
      showToast(errorText(error), { error: true });
    }
  }

  function renderPage(data) {
    const { offset, total } = data;
    paintedSort = order.value;
    history.replaceState({ ...history.state, chapterPage: { offset, sort: paintedSort } }, '');
    order.hidden = total <= 1;
    jump.hidden = total <= 1;
    list.reversed = paintedSort === 'desc';
    list.start = list.reversed ? total - offset : offset + 1;
    list.replaceChildren(...data.items.map(item => {
      const state = !item.available ? '파일 없음' : item.completed_at ? '읽음' :
        Number.isFinite(item.progress_pct) ? '읽는 중 ' + Math.floor(item.progress_pct) + '%' : '읽지 않음';
      const notes = item.warning?.split(',').filter(Boolean).map(key => warnings[key]).filter(Boolean);
      const label = chapterTitle(item.filename);
      return el('li', { 'data-reading': item.available && item.completed_at == null && Number.isFinite(item.progress_pct),
        class: item.id === data.target_id ? 'chapter-row chapter-target' :
        item.available ? 'chapter-row' : 'chapter-missing' },
        item.available ? el('a', { href: '/read/' + item.id, class: 'chapter-title' }, label)
          : el('span', { class: 'chapter-title' }, label),
        el('span', { class: 'chapter-reading small muted', title: notes?.join(' · ') },
          item.updated_at != null && (item.progress_pct != null || item.completed_at != null)
            ? lastReadTime(item.updated_at) : null,
          el('span', { class: 'chapter-state' }, [state, ...(notes || [])].join(' · '))));
    }));
    actions.hidden = total <= size;
    const ranges = {};
    for (let start = 0; start < total; start += size) {
      ranges[start] = list.reversed
        ? (total - start) + '–' + Math.max(1, total - start - size + 1)
        : (start + 1) + '–' + Math.min(start + size, total);
    }
    const range = choices('목록 구간', ranges, String(offset));
    range.onchange = () => {
      const next = Number(range.value);
      range.value = String(offset);
      page(next);
    };
    actions.replaceChildren(
      el('button', { disabled: !offset, onclick: () => page(Math.max(0, offset - size)) }, '이전 목록'),
      range,
      el('button', { disabled: data.next_offset === null, onclick: () => page(data.next_offset) }, '다음 목록'));
  }

  await showView(['/novels/' + id, chapterPath(saved?.offset || 0)], async (result, data) => {
    if (current !== view) return;
    if (data.offset && !data.items.length) {
      data = await api(chapterPath(0), { signal });
      if (signal.aborted) return;
    }
    const ready = [];
    const cover = result.cover ? coverFor(result, ready) : null;
    await waitForCovers(ready);
    if (signal.aborted) return;
    novel = result;
    const visibility = shelfToggle(result, 'hidden');
    visibility.append(el('span', { class: 'topbar-action-label', 'aria-hidden': 'true' }, visibility.title));
    reset.before(visibility);
    reset.disabled = !result.has_progress;
    const first = result.first_chapter_id;
    const introActions = result.resume_available
      ? el('a', { class: 'button primary', href: '/read/' + result.resume_chapter_id },
          [resumeLabel(result), '이어 읽기', progressLabel(result.progress_pct)].filter(Boolean).join(' '))
      : first ? el('a', { class: 'button primary', href: '/read/' + first }, '첫 회차 읽기') : null;
    const details = bookDetails(result);
    const lastRead = lastReadTime(result.updated_at);
    const intro = headline(result.title, details);
    intro.append(shelfToggle(result, 'favorite'));
    const body = el('div', { class: 'book-info' }, intro,
      result.description ? el('p', { class: 'muted book-description' }, result.description) : null,
      el('div', { class: 'book-stats small muted' },
        lastRead ? el('span', { class: 'book-last-read' }, '마지막 읽기 ', lastRead) : null,
        el('span', { class: 'work-total' }, result.reading_state === 'finished' ? '완독' :
          '전체 ' + progressLabel(result.work_pct))),
      el('div', { class: 'actions' }, introActions, manualStatus(result)));
    summary.replaceChildren(...[cover, body].filter(Boolean));
    renderPage(data);
    commit(main);
  }, { signal, after });
}

function requireLogin() {
  clearViews();
  chapters.clear();
  location.assign('/login?next=' + encodeURIComponent(location.pathname));
}

async function route({ savedScroll = 0 } = {}) {
  const current = ++view;
  routeController?.abort();
  routeController = new AbortController();
  const { signal } = routeController;
  userSettingsPanel?.close();
  clearToast();
  const previous = reader;
  if (previous) preferences = previous.preferences;
  const flush = previous ? Promise.race([
    previous.writer.flush(true), new Promise(resolve => setTimeout(resolve, 500)),
  ]) : undefined;
  const after = shelfWrites.size ? Promise.all([flush, ...shelfWrites]) : flush;
  let committed = false;

  function commit(content, incoming = null) {
    if (signal.aborted || committed) return;
    committed = true;
    reader?.close();
    reader = incoming;
    // A fresh reader URL has no parent entries yet.
    if (incoming?.active && history.state?.depth !== 2) {
      const url = location.href;
      history.replaceState({ depth: 0 }, '', '/');
      history.pushState({ depth: 1 }, '', '/novels/' + incoming.active.novel_id);
      history.pushState({ depth: 2 }, '', url);
    }
    app.replaceChildren(content);
    if (!incoming) scrollTo(0, savedScroll);
  }

  applySettings(preferences.settings);
  try {
    const path = /^\/(read|novels)\/([0-9a-f]{32})$/.exec(location.pathname);
    if (path?.[1] === 'read') {
      const staging = el('div', { class: 'route-staging', 'aria-hidden': 'true', inert: true });
      document.body.append(staging);
      const pending = new Reader(staging, me, preferences, chapters, incoming => commit(incoming.root, incoming));
      signal.addEventListener('abort', () => {
        if (reader !== pending) pending.close();
        staging.remove();
      }, { once: true });
      const latestPreferences = current === 1 ? null : api('/settings', { signal }).catch(error => {
        if (error.status === 401) throw error;
      });
      const saved = history.state?.readerRefresh;
      const resume = current === 1 && saved?.username === me.username && saved?.id === path[2] ? saved : null;
      if (saved) {
        const { readerRefresh, ...state } = history.state;
        history.replaceState(state, '');
      }
      try { await pending.open(path[2], { latestPreferences, resume }); }
      finally { staging.remove(); }
    } else if (path?.[1] === 'novels') await book(path[2], current, signal, commit, after);
    else if (location.pathname === '/') await shelf(current, signal, commit, after);
    else if (location.pathname === '/settings') userSettings(signal, commit);
    else {
      const main = shell();
      if (location.pathname === '/admin/users') {
        main.append(headline('사용자 관리', me.role === 'admin' ? null : '관리자 권한이 필요합니다.'));
        if (me.role === 'admin') main.append(await adminUsers(signal));
      } else main.append(headline('페이지를 찾을 수 없습니다'));
      commit(main);
    }
  } catch (error) {
    if (signal.aborted) return;
    if (error.status === 401) requireLogin();
    else {
      if (!app.firstElementChild?.matches('.shell, .reader')) {
        const main = shell();
        main.append(headline('화면을 불러오지 못했습니다'), el('button', { onclick: () => route() }, '다시 시도'));
        commit(main);
      } else if (error.status === 404 && location.pathname.startsWith('/novels/')) {
        const main = shell();
        main.append(headline(errorText(error)));
        committed = false;
        commit(main);
      }
      showToast(errorText(error), { error: true });
    }
  }
}

// Browser history mirrors the shelf → book → reader hierarchy. Chapter changes
// replace the current reader entry, including jumps and bookmark restores.
let pendingHome;
function navigate(url, novelId) {
  if (url.href === location.href) return false;
  const depth = history.state?.depth ?? 0;
  if (depth === 2 && url.pathname.startsWith('/novels/')) {
    history.back();
    return true;
  }
  if (url.pathname === '/' && depth > 0) {
    pendingHome = url;
    history.go(-depth);
    return true;
  }
  history.replaceState({ ...history.state, savedScroll: scrollY }, '');
  if (url.pathname.startsWith('/read/')) {
    if (depth === 0 && novelId) history.pushState({ depth: 1 }, '', '/novels/' + novelId);
    history.pushState({ depth: 2 }, '', url.href);
  } else if (depth === 0 && url.pathname !== '/') {
    history.pushState({ depth: 1 }, '', url.href);
  } else {
    history.replaceState({ depth }, '', url.href);
  }
  route();
  return true;
}

function restoreRoute(event) {
  let savedScroll = event.state?.savedScroll;
  if (pendingHome) {
    if (pendingHome.href !== location.href) {
      history.replaceState({ depth: 0 }, '', pendingHome.href);
      savedScroll = 0;
    }
    pendingHome = null;
  }
  route({ savedScroll });
}

try {
  [me, preferences] = await Promise.all([api('/me'), api('/settings')]);
  setCsrf(me.csrf);
  recoverProgress(me.username);
  history.scrollRestoration = 'manual';
  if (history.state?.depth == null && !location.pathname.startsWith('/read/')) {
    const url = location.href;
    const home = location.pathname === '/';
    history.replaceState({ depth: 0 }, '', home ? url : '/');
    if (!home) history.pushState({ depth: 1 }, '', url);
  }
  addEventListener('popstate', restoreRoute);
  app.addEventListener('click', event => {
    if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest('a[href]');
    if (!link || link.target || link.hasAttribute('download') || link.origin !== location.origin) return;
    if (link.pathname === '/' || link.pathname === '/settings' || link.pathname === '/admin/users' ||
        /^\/(read|novels)\/[0-9a-f]{32}$/.test(link.pathname)) {
      event.preventDefault();
      navigate(new URL(link.href), link.dataset.novel);
    }
  });
  app.addEventListener('submit', event => {
    if (event.defaultPrevented || !event.target.matches('.shelf-search')) return;
    event.preventDefault();
    const query = new FormData(event.target).get('q').trim();
    const url = new URL('/', location.origin);
    if (query) url.searchParams.set('q', query);
    navigate(url);
  });
  const verifySession = async event => {
    if (!event.persisted) return;
    try {
      const session = await api('/me');
      if (session.username !== me.username || session.csrf !== me.csrf || session.role !== me.role) location.reload();
    } catch (error) { if (error.status === 401) requireLogin(); }
  };
  addEventListener('pageshow', verifySession);
  await route();
} catch (error) {
  if (error.status === 401) requireLogin();
  else app.replaceChildren(el('p', { class: 'reader-message', role: 'status' }, errorText(error)));
}
