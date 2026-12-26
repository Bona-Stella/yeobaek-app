import { api, el, errorText, setCsrf } from './api.js';
import { accountSecurity } from './account-security.js';
import { adminUsers } from './admin-users.js';
import { iconControl } from './icons.js';
import { Reader } from './reader.js';
import { clearProgressRecovery, recoverProgress } from './progress.js';
import { applySettings, settingsDialog } from './settings.js';
import { ChapterStore } from './text-model.js';
import { clearToast, showToast } from './toast.js';
import { clearViews, showView, useCover } from './view-cache.js';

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

function shell({ search, action } = {}) {
  const onSettings = location.pathname === '/settings';
  const searchBox = el('input', {
    type: 'search', name: 'q', value: search?.query || '', maxlength: 160,
    autocomplete: 'off', autocorrect: 'off', spellcheck: 'false', enterkeyhint: 'search',
    placeholder: '제목 또는 작가', 'aria-label': '작품 검색',
  });
  const searchForm = el('form', { class: 'shelf-search', action: '/', role: 'search' },
    searchBox, iconControl('search', '검색', { type: 'submit' }));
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

function coverFor(novel) {
  const cover = el('div', { class: 'cover', 'aria-hidden': 'true' }, el('span', {}, novel.title));
  if (novel.cover) {
    const img = el('img', { alt: '' });
    useCover('/api/v1/novels/' + novel.id + '/cover', img, routeController.signal);
    cover.append(img);
  }
  return cover;
}

const readDate = new Intl.DateTimeFormat('ko-KR', {
  dateStyle: 'medium', timeStyle: 'short', hourCycle: 'h23',
});

function lastReadTime(timestamp) {
  if (!Number.isFinite(timestamp)) return null;
  const date = new Date(timestamp * 1000);
  if (!Number.isFinite(date.getTime())) return null;
  return el('time', { datetime: date.toISOString() }, readDate.format(date));
}

function workCard(novel) {
  const state = novel.completed_at ? '읽음' : '읽는 중';
  return el('a', { href: '/novels/' + novel.id, class: 'work' }, coverFor(novel),
    el('strong', {}, novel.title),
    el('span', { class: 'small muted' }, novel.chapter_count + '화' + (novel.author ? ' · ' + novel.author : '')),
    novel.resume_chapter_id ? el('span', { class: 'small work-progress' },
      novel.resume_filename + (novel.resume_available ? ' ' + state : ' · 파일 없음')) : null);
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
      else scheduleSearch();
    });

    function beginEdit() {
      clearTimeout(timer);
      editing = true;
      request?.abort();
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
  intro.append(totalWorks);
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
    else showToast(errorText(error), { error: true });
  }

  function activeFilter() {
    return new URLSearchParams({ q: query, category });
  }

  function updateTabs() {
    for (const button of categories.querySelectorAll('button')) {
      button.setAttribute('aria-pressed', String(button.dataset.category === category));
    }
  }

  function paintWorks(result, append = false) {
    const seen = new Set();
    let cursor = append ? null : works.firstElementChild;
    for (const novel of result.items) {
      const signature = JSON.stringify(novel);
      let card = cards.get(novel.id);
      if (!card || card.signature !== signature) {
        const node = workCard(novel);
        if (card?.node === cursor) cursor = cursor.nextElementSibling;
        card?.node.remove();
        cards.set(novel.id, card = { signature, node });
      }
      seen.add(novel.id);
      if (card.node !== cursor) works.insertBefore(card.node, cursor);
      cursor = card.node.nextElementSibling;
    }
    if (!append) {
      for (const [id, { node }] of cards) {
        if (seen.has(id)) continue;
        node.remove();
        cards.delete(id);
      }
    }
    nextOffset = result.next_offset;
    nextButton.hidden = nextOffset === null;
    nextButton.disabled = false;
  }

  async function loadMore() {
    if (nextOffset === null || editing || nextButton.disabled) return;
    const active = request;
    nextButton.disabled = true;
    const options = activeFilter();
    options.set('offset', nextOffset);
    try {
      const result = await api('/novels?' + options, { signal: active.signal });
      if (!active.signal.aborted && active === request) paintWorks(result, true);
    } catch (error) { reportError(error); }
    finally { nextButton.disabled = false; }
  }

  async function refresh(force = false) {
    if (signal.aborted || editing) return;
    const filter = activeFilter();
    if (!force && paintedFilter === filter.toString() && !request.signal.aborted) return;
    request?.abort();
    request = new AbortController();
    const active = request;
    const options = new URLSearchParams(filter);
    options.set('offset', 0);
    await showView(['/novels?' + options], result => {
      if (signal.aborted || active.signal.aborted || editing) return;
      paintedFilter = filter.toString();
      params.delete('q');
      params.delete('category');
      if (query) params.set('q', query);
      if (category) params.set('category', category);
      history.replaceState(history.state, '', '/' + (params.size ? '?' + params : ''));
      updateTabs();
      recentRoot.hidden = Boolean(query || category);
      heading.textContent = query ? '검색 결과' : (category || '전체 작품');
      paintWorks(result);
      empty.hidden = Boolean(result.items.length);
      if (!empty.hidden) empty.textContent = query ? '검색 결과가 없습니다.' : category
        ? '이 분류에 등록된 작품이 없습니다.' : '서재가 비어 있습니다.';
      commit(main);
    }, { signal: active.signal, after });
  }

  async function reloadLibrary() {
    if (editing) {
      deferredReload = true;
      return;
    }
    deferredReload = false;
    function canPaint() {
      if (editing) deferredReload = true;
      return !signal.aborted && !editing;
    }
    await Promise.all([
      refresh(true),
      showView(['/novels/categories'], ({ items, total }) => {
        if (!canPaint()) return;
        if (Number.isSafeInteger(total)) {
          totalWorks.textContent = '전체 작품 ' + total.toLocaleString('ko-KR') + '개';
          totalWorks.hidden = false;
        }
        categories.hidden = !items.length && !category;
        categories.replaceChildren(...['', ...items].map(name => el('button', {
          type: 'button', 'data-category': name, onclick: () => {
            category = name;
            refresh().catch(reportError);
          },
        }, name || '전체')));
        updateTabs();
      }, { signal }),
      showView(['/novels?recent=true&limit=8'], ({ items }) => {
        if (!canPaint()) return;
        recentRoot.replaceChildren();
        if (!items.length) return;
        const entries = items.map(item => {
          let progress = null;
          if (!item.resume_available) progress = '파일 없음';
          else if (Number.isFinite(item.progress_pct)) progress = Math.floor(item.progress_pct) + '%';
          return el('a', { href: item.resume_available ? '/read/' + item.resume_chapter_id : '/novels/' + item.id },
            el('span', {}, el('strong', {}, item.title), ' · ' + item.resume_filename),
            el('span', { class: 'recent-detail small muted' }, lastReadTime(item.updated_at),
              progress ? el('span', { class: 'recent-percent' }, progress) : null));
        });
        recentRoot.append(el('h2', {}, '이어 읽기'), el('div', { class: 'recent' }, entries));
      }, { signal, after }),
    ]);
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
      if (!document.hidden && !editing) {
        const { latest } = await api('/library/status', { signal });
        if (current !== view || scanButton.disabled) return;
        if (latest?.status === 'ok' && latest.revision !== libraryRevision) {
          chapters.clear();
          await reloadLibrary();
          libraryRevision = latest.revision;
        }
      }
    } catch { /* Retry on the next background check. */ }
    schedulePoll();
  }

  async function rescan() {
    clearTimeout(pollTimer);
    await scanLibrary(scanButton, signal, async latest => {
      chapters.clear();
      await reloadLibrary();
      libraryRevision = latest?.status === 'ok' ? latest.revision : undefined;
    });
    schedulePoll();
  }

  window.addEventListener('pagehide', () => clearTimeout(pollTimer), { signal });
  window.addEventListener('pageshow', event => { if (event.persisted) schedulePoll(0); }, { signal });
  signal.addEventListener('abort', () => clearTimeout(pollTimer), { once: true });
  const initialScan = api('/library/status', { signal }).then(({ latest }) => latest?.status === 'ok' ? latest.revision : undefined)
    .catch(() => undefined);
  await reloadLibrary();
  libraryRevision = await initialScan;
  schedulePoll();
}

const warnings = { duplicate_number: '번호 중복', gap_before: '앞 회차 번호 누락',
  unrecognized_number: '회차 번호 확인 필요', file_too_large: '용량 초과' };

async function book(id, current, signal, commit, after) {
  let novel;
  const reset = iconControl('reset', '읽기 초기화', { disabled: true,
    onclick: event => confirmReadingReset(event.currentTarget, novel) });
  const main = shell({ action: reset });
  const summary = el('div', { class: 'book-summary' });
  const list = el('ol', { class: 'chapter-list' });
  const actions = el('div', { class: 'list-paging' });
  main.append(summary, el('section', { class: 'section' }, el('h2', {}, '회차 목록'), list, actions));
  let pageRequest = 0;

  async function page(offset) {
    const selected = ++pageRequest;
    await showView(['/novels/' + id + '/chapters?offset=' + offset], data => {
      if (current === view && selected === pageRequest) renderPage(data, offset);
    }, { signal });
  }

  function renderPage(data, offset) {
    list.start = offset + 1;
    list.replaceChildren(...data.items.map(item => {
      const state = !item.available ? '파일 없음' : item.completed_at ? '읽음' :
        Number.isFinite(item.progress_pct) ? '읽는 중 ' + Math.floor(item.progress_pct) + '%' : '읽지 않음';
      const notes = item.warning?.split(',').filter(Boolean).map(key => warnings[key]).filter(Boolean);
      const label = item.filename;
      return el('li', {}, item.available ? el('a', { href: '/read/' + item.id }, label) : el('span', {}, label),
        el('span', { class: 'chapter-reading small muted', title: notes?.join(' · ') },
          item.updated_at != null && (item.progress_pct != null || item.completed_at != null)
            ? lastReadTime(item.updated_at) : null,
          el('span', { class: 'chapter-state' }, [state, ...(notes || [])].join(' · '))));
    }));
    actions.replaceChildren(
      el('button', { disabled: !offset, onclick: () => page(Math.max(0, offset - 100)).catch(
        error => showToast(errorText(error), { error: true })) }, '이전 목록'),
      el('span', { class: 'small muted', role: 'status' }, (offset + 1) + '–' + (offset + data.items.length)),
      el('button', { disabled: data.next_offset === null, onclick: () => page(data.next_offset).catch(
        error => showToast(errorText(error), { error: true })) }, '다음 목록'));
  }

  await showView(['/novels/' + id, '/novels/' + id + '/chapters?offset=0'], (result, data) => {
    if (current !== view) return;
    novel = result;
    reset.disabled = !result.has_progress;
    const first = data.items.find(item => item.available);
    const introActions = result.resume_available
      ? el('a', { class: 'button primary', href: '/read/' + result.resume_chapter_id }, result.resume_filename + ' 이어 읽기')
      : first ? el('a', { class: 'button primary', href: '/read/' + first.id }, '첫 회차 읽기') : null;
    const details = [result.author, result.category, result.status, result.chapter_count + '화'].filter(Boolean).join(' · ');
    const lastRead = lastReadTime(result.updated_at);
    const body = el('div', {}, headline(result.title, details),
      result.description ? el('p', { class: 'muted book-description' }, result.description) : null,
      lastRead ? el('p', { class: 'muted small book-last-read' }, '마지막 읽기 ', lastRead) : null,
      introActions);
    summary.replaceChildren(...[result.cover ? coverFor(result) : null, body].filter(Boolean));
    if (!pageRequest) renderPage(data, 0);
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
  const after = previous ? Promise.race([
    previous.writer.flush(true), new Promise(resolve => setTimeout(resolve, 500)),
  ]) : undefined;
  let committed = false;

  function commit(content, incoming = null) {
    if (signal.aborted || committed) return;
    committed = true;
    reader?.close();
    reader = incoming;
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

function navigate(url) {
  if (url.href === location.href) return false;
  history.replaceState({ ...history.state, savedScroll: scrollY }, '');
  history.pushState(null, '', url.href);
  route();
  return true;
}

try {
  [me, preferences] = await Promise.all([api('/me'), api('/settings')]);
  setCsrf(me.csrf);
  recoverProgress(me.username);
  history.scrollRestoration = 'manual';
  addEventListener('popstate', event => route({ savedScroll: event.state?.savedScroll }));
  app.addEventListener('click', event => {
    if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest('a[href]');
    if (!link || link.target || link.hasAttribute('download') || link.origin !== location.origin) return;
    if (link.pathname === '/' || link.pathname === '/settings' || link.pathname === '/admin/users' ||
        /^\/(read|novels)\/[0-9a-f]{32}$/.test(link.pathname)) {
      event.preventDefault();
      navigate(new URL(link.href));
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
