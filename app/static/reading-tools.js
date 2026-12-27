import { api, el, errorText } from './api.js';
import { readerOptions } from './settings.js';
import { showToast } from './toast.js';

export function locationOf(reader) {
  const { model, offset } = reader.scroll?.anchor() ?? reader.position;
  return { chapter_id: model.id, position: model.position, content_version: model.content_version,
    offset_utf16: offset, progress_pct: 100 * offset / Math.max(1, model.length) };
}

function locationLabel(item) {
  return '제' + (item.position + 1) + '화 · ' + Math.floor(item.progress_pct) + '%';
}

export function openNavigation(reader) {
  if (reader.jumping || reader.layoutPending || reader.turning || !reader.active || reader.navigation) return;
  const model = reader.active;
  const here = locationOf(reader);
  const base = '/novels/' + model.novel_id;
  const controller = new AbortController();
  const { signal } = controller;
  const dialog = el('dialog', { class: 'reading-nav', 'aria-label': '이동 및 책갈피' });
  reader.navigation = dialog;
  const message = el('p', { role: 'status', class: 'small muted' });
  const bookmarks = el('div', { class: 'bookmark-list' });

  async function run(button, task) {
    button.disabled = true;
    try { await task(); }
    catch (error) { if (!signal.aborted) message.textContent = errorText(error); }
    finally { button.disabled = false; }
  }

  function jump(item) {
    if (signal.aborted) return;
    dialog.close();
    reader.jumpTo(item);
  }

  const slider = el('input', { type: 'range', min: 0, max: 100, value: Math.floor(here.progress_pct),
    'aria-label': '회차 진행률' });
  const value = el('output', {}, slider.value + '%');
  slider.oninput = () => { value.textContent = slider.value + '%'; };
  const episode = el('input', { type: 'number', inputmode: 'numeric', required: true, min: 1,
    max: model.chapter_count, value: model.position + 1, 'aria-label': '회차 번호' });
  const go = el('button', { type: 'submit' }, '회차 이동');
  const form = el('form', { class: 'jump-row' }, episode,
    el('span', { class: 'small muted' }, '/ ' + model.chapter_count + '화'), go);
  form.onsubmit = event => {
    event.preventDefault();
    run(go, async () => {
      const { id } = await api(base + '/jump?episode=' + episode.valueAsNumber, { signal });
      jump({ chapter_id: id, offset_utf16: 0, progress_pct: 0 });
    });
  };

  async function load() {
    const { items } = await api(base + '/bookmarks', { signal });
    if (signal.aborted) return;
    message.textContent = items.length ? '' : '아직 저장한 책갈피가 없습니다.';
    bookmarks.replaceChildren(...items.map(item => {
      const label = locationLabel(item) + (item.available ? '' : ' · 파일 없음');
      const remove = el('button', { 'aria-label': label + ' 책갈피 삭제', onclick: () => run(remove, async () => {
        await api('/bookmarks/' + item.id, { method: 'DELETE', signal });
        await load();
      }) }, '삭제');
      return el('div', { class: 'jump-row' },
        el('button', { disabled: !item.available, onclick: () => jump(item) }, label), remove);
    }));
  }
  const add = el('button', { onclick: () => run(add, async () => {
    await api('/chapters/' + model.id + '/bookmarks', { method: 'POST', signal,
      body: { content_version: model.content_version, offset_utf16: here.offset_utf16 } });
    await load();
    message.textContent = '현재 위치를 저장했습니다.';
  }) }, '현재 위치 저장');
  dialog.append(
    el('div', { class: 'jump-row' }, el('h2', {}, '제' + (model.position + 1) + '화'),
      el('button', { onclick: () => dialog.close() }, '닫기')),
    el('div', { class: 'jump-row' }, slider, value, el('button', { onclick: () => {
      const percent = slider.valueAsNumber;
      jump({ ...here, offset_utf16: Math.ceil(model.length * percent / 100), progress_pct: percent });
    } }, '위치 이동')),
    form);
  if (reader.returnPoint) {
    const point = reader.returnPoint;
    dialog.append(el('button', { onclick: () => jump(point) }, '이전 위치로 · ' + locationLabel(point)));
  }
  dialog.append(el('div', { class: 'jump-row bookmark-title' }, el('h3', {}, '책갈피'), add), message, bookmarks);
  dialog.addEventListener('close', () => {
    controller.abort();
    dialog.remove();
    reader.navigation = null;
  }, { once: true });
  reader.root.append(dialog);
  dialog.showModal();
  run(add, load);
}

const clock = new Intl.DateTimeFormat('ko-KR', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });

export class ReadingInfo {
  constructor(reader) {
    this.reader = reader;
    this.node = el('div', { class: 'reading-info', hidden: true, 'aria-hidden': 'true' });
    reader.root.append(this.node);
    const signal = reader.events.signal;
    document.addEventListener('visibilitychange', () => this.wake(), { signal });
    window.addEventListener('pagehide', () => this.release(), { signal });
    window.addEventListener('pageshow', () => this.wake(), { signal });
    signal.addEventListener('abort', () => {
      this.release();
      this.updates?.abort();
    }, { once: true });
  }

  configure() {
    this.updates?.abort();
    this.updates = new AbortController();
    const { signal } = this.updates;
    this.options = readerOptions(this.reader.me.username);
    this.wake();
    if (this.options.clock) {
      const timer = setInterval(() => this.render(), 10000);
      signal.addEventListener('abort', () => clearInterval(timer), { once: true });
    }
    if (this.options.battery && navigator.getBattery) {
      navigator.getBattery().then(battery => {
        if (signal.aborted) return;
        this.battery = battery;
        battery.addEventListener('levelchange', () => this.render(), { signal });
        this.render();
      }).catch(() => {});
    }
    this.render();
  }

  release() {
    this.lock?.release().catch(() => {});
    this.lock = null;
  }

  async wake() {
    if (!this.options?.awake || document.hidden) return this.release();
    if (!navigator.wakeLock || this.lock || this.requesting) return;
    this.requesting = true;
    try {
      const lock = await navigator.wakeLock.request('screen');
      this.lock = lock;
      lock.addEventListener('release', () => { if (this.lock === lock) this.lock = null; }, { once: true });
      if (document.hidden || this.reader.events.signal.aborted || !this.options.awake) this.release();
    } catch {
      if (!this.reader.events.signal.aborted) showToast('화면 꺼짐 방지를 사용할 수 없습니다.');
    } finally { this.requesting = false; }
  }

  render() {
    const { position, pagination, spread } = this.reader;
    const options = this.options;
    if (!position || !options) return;
    const { model, offset } = position;
    const parts = [];
    if (options.episode) parts.push('제' + (model.position + 1) + '화');
    if (options.percent) parts.push(Math.floor(offset / Math.max(1, model.length) * 100) + '%');
    if (options.remaining) {
      const last = pagination && spread?.pages.at(-1);
      if (last) {
        const measured = pagination.states.get(model.id);
        const remaining = measured?.done ? measured.pages.length - last.index - 1 :
          Math.ceil((model.length - last.end) * (last.index + 1) / Math.max(1, last.end));
        parts.push((measured?.done ? '' : '약 ') + remaining + '쪽 남음');
      } else {
        const left = Math.max(0, document.documentElement.scrollHeight - innerHeight - scrollY);
        parts.push('약 ' + Math.ceil(left / innerHeight) + '화면 남음');
      }
    }
    if (options.minutes) parts.push('약 ' + Math.ceil((model.length - offset) / 500) + '분');
    if (options.clock) parts.push(clock.format(new Date()));
    if (options.battery && this.battery) parts.push('배터리 ' + Math.round(this.battery.level * 100) + '%');
    const line = parts.join('  ·  ');
    if (this.node.textContent !== line) {
      this.node.textContent = line;
      this.node.hidden = !line;
    }
  }
}
