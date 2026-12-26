import { api, el, errorText } from './api.js';
import { gestures, turnPage } from './animation.js';
import { iconControl } from './icons.js';
import { metrics, Pagination } from './pagination.js';
import { ProgressWriter } from './progress.js';
import { ScrollReader } from './scroll-reader.js';
import { applySettings, deviceMode, pageMotion, settingsDialog } from './settings.js';
import { normalizeAnchor } from './text-model.js';
import { showToast } from './toast.js';

export class Reader {
  constructor(container, me, preferences, store, activate) {
    this.me = me;
    this.preferences = preferences;
    this.settings = preferences.settings;
    this.events = new AbortController();
    this.layoutEvents = new AbortController();
    this.store = store;
    this.activate = activate;
    this.queue = [];
    this.controllerGeneration = 0;
    this.layoutGeneration = 0;
    this.active = null;
    this.lastMark = new Map();
    this.notice = el('div', { class: 'reader-toast', hidden: true, role: 'status' });
    this.title = el('h1', { class: 'reader-label' }, '회차 불러오는 중');
    this.back = el('a', { class: 'button', href: '/', 'aria-label': '회차 목록' }, '목록');
    this.refreshButton = iconControl('refresh', '새로고침', { onclick: () => this.refresh() });
    this.settingsButton = el('button', { onclick: () => this.openSettings() }, '설정');
    this.previous = el('button', { onclick: () => this.manual(-1), 'aria-label': '이전 회차' }, '이전 화');
    this.next = el('button', { onclick: () => this.manual(1), 'aria-label': '다음 회차' }, '다음 화');
    this.backPage = el('button', { onclick: () => this.move(-1), 'aria-label': '이전 페이지' }, '‹');
    this.nextPage = el('button', { onclick: () => this.move(1), 'aria-label': '다음 페이지' }, '›');
    this.completion = el('button', { onclick: () => this.mark(), 'aria-label': '읽음 상태 변경' }, '읽음');
    this.indicator = el('span', { class: 'indicator small', 'aria-live': 'polite' });
    this.bar = el('header', { class: 'reader-bar' }, this.back, this.title, this.refreshButton, this.settingsButton);
    this.controls = el('nav', { class: 'reader-controls', 'aria-label': '독서 탐색' },
      this.previous, this.backPage, this.indicator, this.nextPage, this.next, this.completion);
    this.stage = el('main', { class: 'reader-stage', id: 'reading' });
    this.root = el('div', { class: 'reader' }, this.bar, this.stage, this.controls, this.notice);
    this.viewportMeter = el('div', { class: 'reader-viewport-meter', 'aria-hidden': 'true' });
    this.root.append(this.viewportMeter);
    container.replaceChildren(this.root);
    this.writer = new ProgressWriter(me.progress_save_interval_ms, me.username, (id, saved) => {
      this.lastMark.set(id, this.writer.pending.get(id)?.completed ?? Boolean(saved.completed_at));
      if (this.active?.id === id) this.updateTools();
    });
    const signal = this.events.signal;
    const resize = () => this.requestLayout();
    addEventListener('resize', resize, { signal });
    addEventListener('keydown', event => {
      if (this.settingsPanel || event.altKey || event.ctrlKey || event.metaKey ||
        event.target.closest?.('input,button,a,textarea,select,[contenteditable]')) return;
      if (event.key === 'Escape') this.toggleTools(false);
      if (this.pagination && ['ArrowLeft', 'ArrowRight'].includes(event.key)) {
        event.preventDefault();
        this.move(event.key === 'ArrowRight' ? 1 : -1);
      }
    }, { signal });
    gestures(this.stage, (target, point) => {
      if (this.layoutPending || this.jumping || this.settingsPanel) return null;
      if (this.scroll) return this.scroll.swipeDirection(target, point);
      if (this.pagination && !target.closest?.('button,a,input,select,textarea,[contenteditable]')) return 'horizontal';
      return null;
    }, (direction, axis) => {
      this.lastSwipe = performance.now();
      if (axis !== 'horizontal') this.manual(1, true);
      else this.move(direction);
    }, signal);
    this.stage.addEventListener('click', event => {
      if (event.target.closest('button,a,input,select,textarea,dialog,[contenteditable]') || getSelection()?.isCollapsed === false
        || performance.now() - (this.lastSwipe ?? -1000) < 350) return;
      if (this.pagination && this.spread && !this.layoutPending && !this.jumping && !this.settingsPanel && innerWidth >= 600) {
        const { left, width } = this.stage.getBoundingClientRect();
        const fraction = (event.clientX - left) / width;
        if (fraction < .4 || fraction > .6) {
          this.move(fraction < .4 ? -1 : 1);
          return;
        }
      }
      this.toggleTools(this.root.dataset.tools !== 'hidden');
    }, { signal });
    this.back.addEventListener('click', () => this.writer.flush(true), { signal });
    this.updateTools();
  }

  reveal(position = null) {
    if (this.activate && position) this.setPosition(position, false);
    this.activate?.(this);
    this.activate = null;
  }

  toggleTools(hide) { this.root.dataset.tools = hide ? 'hidden' : 'visible'; }

  show(message, actions = []) {
    this.notice.hidden = false;
    this.notice.replaceChildren(el('p', {}, message));
    if (actions.length) this.notice.append(el('div', { class: 'actions' }, actions));
  }

  hide() { this.notice.hidden = true; }

  error(error, retry) {
    if (error.name === 'AbortError' || this.events.signal.aborted) return;
    if (error.status === 401) {
      location.assign('/login?next=' + encodeURIComponent(location.pathname));
      return;
    }
    const action = retry ? el('button', { onclick: retry }, '다시 시도') : null;
    this.show(errorText(error), action ? [action] : []);
  }

  async open(id, { push = false, fresh = false, latestPreferences, resume } = {}) {
    clearTimeout(this.layoutTimer);
    const generation = ++this.controllerGeneration;
    const wasReading = Boolean(this.position);
    const stillCurrent = () => this.controllerGeneration === generation && !this.events.signal.aborted;
    if (fresh) this.store.invalidate(id);
    this.hide();
    if (!wasReading || push) this.toggleTools(false);
    if (!wasReading) {
      this.stage.className = 'reader-stage is-scroll';
      this.stage.replaceChildren(el('p', { class: 'reader-message', role: 'status' }, '본문을 불러오는 중입니다.'));
    }
    try {
      const [model, saved, updated] = await Promise.all([
        this.store.get(id), this.writer.forDisplay(id), latestPreferences,
      ]);
      if (!stillCurrent()) return;
      if (updated?.revision >= this.preferences.revision) {
        this.preferences = updated;
        this.settings = updated.settings;
      }
      this.lastMark.set(id, Boolean(saved?.completed_at));
      const restored = normalizeAnchor(model, resume ?? saved);
      await this.layout({ model, offset: restored.offset });
      if (!stillCurrent()) return;
      if (push && location.pathname !== '/read/' + id) history.pushState(null, '', '/read/' + id);
      this.setPosition({ model, offset: restored.offset }, false);
      if (saved && (saved.resume_chapter_id !== id || saved.offset_utf16 === null ||
          saved.content_version !== model.content_version)) this.writer.record(model, restored.offset);
    } catch (error) {
      if (!stillCurrent()) return;
      if (!wasReading) {
        this.stage.replaceChildren(el('p', { class: 'reader-message' }, errorText(error)));
        if (error.status !== 401) this.reveal();
      }
      this.error(error, () => this.open(id, { push, fresh: true }));
    }
  }

  refresh() {
    if (this.events.signal.aborted) return;
    if (this.turning || this.jumping || this.layoutPending) {
      this.refreshQueued = true;
      this.refreshButton.disabled = true;
      return;
    }
    this.refreshQueued = false;
    const position = this.scroll?.anchor() ?? this.position;
    if (!position) return;
    const { model, offset } = position;
    history.replaceState({ ...history.state, readerRefresh: {
      id: model.id, username: this.me.username, content_version: model.content_version,
      offset_utf16: offset, progress_pct: model.length ? offset / model.length * 100 : 0,
    } }, '');
    this.writer.flush(true);
    location.reload();
  }

  layoutKey(settings) {
    return JSON.stringify([deviceMode(settings, this.me.username), settings.font, settings.font_size,
      settings.line_height, settings.letter_spacing, settings.padding, settings.vertical_padding,
      settings.bubbles, settings.tails]);
  }

  openSettings() {
    if (this.settingsPanel) return;
    this.queue.length = 0;
    this.deferredMove = null;
    const scrollPosition = this.scroll?.anchor();
    this.settingsPanel = settingsDialog(this.root, this.preferences, this.me.username, preferences => {
      if (this.events.signal.aborted) return;
      const geometryChanged = this.layoutKey(preferences.settings) !== this.appliedLayoutKey;
      const position = scrollPosition ?? this.position;
      this.preferences = preferences;
      this.settings = preferences.settings;
      if (geometryChanged && (this.turning || this.layoutPending)) this.requestLayout(true);
      else if (geometryChanged && position) this.layout(position).catch(error => this.error(error));
      else applySettings(this.settings);
    }, this.settingsButton, this.pagination?.layout.mode ?? 'scroll', () => {
      this.settingsPanel = null;
      if (!this.events.signal.aborted) this.flushLayoutRequest();
    });
  }

  viewportSize() {
    return [this.stage.clientWidth, this.viewportMeter.offsetHeight || innerHeight];
  }

  requestLayout(fontChanged = false) {
    if (!this.position && !(fontChanged && this.layoutPending)) return;
    const [width, height] = this.viewportSize();
    if (!fontChanged && this.lastViewport && this.lastViewport[0] === width &&
        Math.abs(this.lastViewport[1] - height) < 8) return;
    if (this.turning || this.layoutPending || this.settingsPanel) {
      this.pendingLayout = { fontChanged: fontChanged || Boolean(this.pendingLayout?.fontChanged) };
      return;
    }
    clearTimeout(this.layoutTimer);
    this.layoutTimer = setTimeout(() => {
      if (this.turning || this.layoutPending || this.settingsPanel) {
        this.requestLayout(fontChanged);
        return;
      }
      const position = this.scroll?.anchor() ?? this.position;
      if (position) this.layout(position).catch(error => this.error(error));
    }, 140);
  }

  flushLayoutRequest() {
    const pending = this.pendingLayout;
    if (!pending || this.turning || this.layoutPending || this.settingsPanel) return;
    this.pendingLayout = null;
    this.requestLayout(pending.fontChanged);
  }

  async readyFont(stillCurrent) {
    const family = getComputedStyle(document.documentElement).getPropertyValue('--reader-font').trim();
    if (!family || !document.fonts?.load) return;
    const loaded = document.fonts.load('400 19px ' + family, '가나다 문장').then(() => true, () => false);
    let timeout;
    const deadline = new Promise(resolve => { timeout = setTimeout(() => resolve('timeout'), 1600); });
    const result = await Promise.race([loaded, deadline]);
    clearTimeout(timeout);
    if (result === 'timeout') {
      loaded.then(success => {
        if (success && stillCurrent()) this.requestLayout(true);
      });
    }
  }

  async layout(position, forceScroll = false) {
    clearTimeout(this.layoutTimer);
    const generation = ++this.layoutGeneration;
    this.layoutPending = true;
    this.layoutEvents.abort();
    this.layoutEvents = new AbortController();
    this.turning = false;
    this.queue.length = 0;
    this.pagination?.close();
    this.pagination = null;
    const wasScroll = Boolean(this.scroll);
    this.scroll?.close();
    this.scroll = null;
    // Keep the committed text metrics until the measured replacement is ready.
    // The off-screen page probe inherits the new settings independently.
    const oldView = this.stage.firstElementChild;
    const style = oldView && getComputedStyle(oldView);
    if (style) {
      for (const property of ['--reader-font', '--reader-font-size', '--reader-line-height',
        '--reader-letter-spacing', '--page-padding', '--page-vertical-padding', '--page-gap']) {
        oldView.style.setProperty(property, style.getPropertyValue(property));
      }
    }
    applySettings(this.settings);
    const requested = forceScroll ? 'scroll' : deviceMode(this.settings, this.me.username);
    const stillCurrent = () => generation === this.layoutGeneration && !this.events.signal.aborted;
    let layout;
    let committed = false;
    try {
      await this.readyFont(stillCurrent);
      if (!stillCurrent()) return;
      layout = metrics(this.stage, requested, this.bar, this.controls, this.viewportSize()[1]);
      if (layout.mode === 'scroll') {
        this.stage.className = 'reader-stage is-scroll';
        this.scroll = new ScrollReader(this.stage, position.model, this.settings, {
          position: current => this.setPosition(current, true),
          chrome: down => {
            if (innerWidth < 600 && !this.settingsPanel) this.toggleTools(down);
          },
          complete: model => this.writer.complete(model, true),
          navigate: () => this.manual(1, true),
        });
        this.reveal(position);
        await this.scroll.restore(position.offset);
      } else {
        const host = el('div', { class: 'page-host' });
        host.style.position = 'relative';
        const pagination = new Pagination(this.stage, layout, this.settings, this.store, () => {
          if (!this.turning && !this.settingsPanel) this.move(1, true);
        });
        this.pagination = pagination;
        const page = await pagination.at(position.model.id, position.offset);
        const next = await pagination.spread(page);
        if (!stillCurrent()) return;
        host.append(next.spread);
        this.stage.className = 'reader-stage is-paged';
        if (wasScroll) this.toggleTools(false);
        this.stage.replaceChildren(host, pagination.probe);
        this.host = host;
        this.spread = next;
        this.reveal(position);
        scrollTo(0, 0);
        pagination.warm(next);
      }
      if (!stillCurrent()) return;
      this.position = position;
      this.lastViewport = this.viewportSize();
      this.appliedLayoutKey = this.layoutKey(this.settings);
      this.updateTools();
      committed = true;
    } catch (error) {
      if (!stillCurrent() || error.name === 'AbortError') return;
      if (error.message === 'layout_too_small' && layout?.mode !== 'scroll') {
        await this.layout(position, true);
        return;
      }
      throw error;
    } finally {
      if (stillCurrent()) {
        this.layoutPending = false;
        const deferred = this.deferredMove;
        this.deferredMove = null;
        if (committed && deferred) this.move(deferred.direction, deferred.chapterOnly);
        this.flushLayoutRequest();
        if (this.refreshQueued) this.refresh();
      }
    }
  }

  setPosition(position, record) {
    const old = this.position;
    this.position = position;
    this.active = position.model;
    if (old?.model.id !== position.model.id) this.toggleTools(false);
    this.title.textContent = position.model.novel_title + ' · ' + position.model.filename;
    this.back.href = '/novels/' + position.model.novel_id;
    const changed = old?.model.id !== position.model.id || old?.offset !== position.offset;
    if (record && changed) {
      const chapterChanged = old?.model.id !== position.model.id;
      if (chapterChanged) this.writer.flush();
      this.writer.record(position.model, position.offset);
      if (chapterChanged) {
        history.pushState(null, '', '/read/' + position.model.id);
        this.writer.flush();
      }
    }
    this.updateTools();
  }

  updateTools() {
    const model = this.active;
    this.refreshButton.disabled = !model || Boolean(this.refreshQueued);
    this.previous.disabled = !model?.prev_id;
    this.next.disabled = !model?.next_id;
    this.completion.disabled = !model;
    this.backPage.hidden = this.nextPage.hidden = !this.pagination;
    this.backPage.disabled = this.nextPage.disabled = !this.spread;
    if (!model) return;
    const completed = this.lastMark.get(model.id);
    this.completion.textContent = completed ? '읽음 해제' : '읽음';
    this.completion.setAttribute('aria-pressed', String(Boolean(completed)));
    this.indicator.textContent = Math.floor((this.position?.offset ?? 0) / (model.length || 1) * 100) + '%';
  }

  move(direction, chapterOnly = false) {
    if (this.layoutPending) {
      if (this.spread) this.deferredMove = { direction, chapterOnly };
      return;
    }
    if (!this.pagination || !this.spread) return;
    this.queue.push({ direction, chapterOnly });
    if (!this.turning) this.drainTurns();
  }

  async drainTurns() {
    this.turning = true;
    const generation = this.layoutGeneration;
    const signal = this.layoutEvents.signal;
    const navigator = this.pagination;
    let request;
    try {
      while (this.queue.length && !signal.aborted) {
        request = this.queue.shift();
        const { direction, chapterOnly } = request;
        const current = this.spread;
        const first = current.pages[0], last = current.pages.at(-1);
        let target = null;
        if (!chapterOnly) {
          if (direction > 0) target = await navigator.next(last);
          else {
            target = await navigator.previous(first);
            if (target && navigator.layout.columns === 2) target = await navigator.previous(target) ?? target;
          }
        }
        if (!target) {
          const neighbor = direction > 0 ? last.model.next_id : first.model.prev_id;
          if (neighbor) {
            const [state, saved] = await Promise.all([navigator.state(neighbor), this.writer.forDisplay(neighbor)]);
            this.lastMark.set(neighbor, Boolean(saved?.completed_at));
            target = direction < 0 && !chapterOnly
              ? await navigator.lastSpreadStart(neighbor)
              : await navigator.at(neighbor, normalizeAnchor(state.model, saved).offset);
          }
        }
        if (signal.aborted) break;
        if (!target) {
          if (direction > 0 && last.last) {
            this.writer.complete(last.model, true);
            showToast('작품 끝입니다.');
          }
          continue;
        }
        const next = await navigator.spread(target);
        if (signal.aborted) break;
        await turnPage(this.host, current.spread, next.spread, direction, pageMotion(this.settings, this.me.username), signal);
        if (signal.aborted) break;
        if (!next.spread.isConnected) this.host.replaceChildren(next.spread);
        this.spread = next;
        this.hide();
        if (direction > 0 && last.last) this.writer.complete(last.model, true);
        this.setPosition({ model: target.model, offset: target.start }, true);
        navigator.warm(next);
      }
    } catch (error) {
      if (!signal.aborted) {
        this.queue.length = 0;
        this.error(error, () => this.move(request.direction, request.chapterOnly));
      }
    } finally {
      if (generation === this.layoutGeneration) {
        this.turning = false;
        this.flushLayoutRequest();
        if (this.refreshQueued) this.refresh();
      }
    }
  }

  async manual(direction, fromEnd = false) {
    if (this.pagination || this.layoutPending && this.spread && !this.scroll) {
      this.move(direction, true);
      return;
    }
    const target = direction > 0 ? this.active?.next_id : this.active?.prev_id;
    if (!target || this.jumping || this.layoutPending) return;
    this.jumping = true;
    try {
      if (direction > 0 && (fromEnd || this.scroll?.atEnd())) this.writer.complete(this.active, true);
      this.writer.flush();
      await this.open(target, { push: true });
      this.writer.flush();
    } finally {
      this.jumping = false;
      if (this.refreshQueued) this.refresh();
    }
  }

  mark() {
    if (!this.active || this.writer.invalidated) return;
    const completed = !this.lastMark.get(this.active.id);
    this.lastMark.set(this.active.id, completed);
    this.updateTools();
    this.writer.complete(this.active, completed);
  }

  close() {
    clearTimeout(this.layoutTimer);
    this.events.abort();
    this.settingsPanel?.close();
    this.layoutEvents.abort();
    this.scroll?.close();
    this.pagination?.close();
    this.writer.close();
  }
}
