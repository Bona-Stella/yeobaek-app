import { el } from './api.js';
import { chapterTitle, lineNode, precedingBoundary } from './text-model.js';

export function metrics(stage, requested, bar, controls, viewportHeight) {
  const width = Math.min(stage.clientWidth, 1440);
  const height = Math.floor(viewportHeight - bar.offsetHeight - controls.offsetHeight);
  const probe = el('div', { class: 'reader-page page-measure' });
  const spread = el('div', { class: 'spread page-measure' });
  stage.append(probe, spread);
  const padding = parseFloat(getComputedStyle(probe).paddingLeft) + parseFloat(getComputedStyle(probe).paddingRight);
  const gap = parseFloat(getComputedStyle(spread).columnGap) || 0;
  probe.remove();
  spread.remove();
  const fitsDouble = (width - gap) / 2 - padding >= 320;
  let mode = requested;
  if (mode === 'auto') {
    mode = innerWidth < 600 ? 'scroll'
      : innerWidth >= 1000 && innerWidth > viewportHeight && fitsDouble ? 'double' : 'single';
  }
  if (mode === 'double' && !fitsDouble) mode = 'single';
  if (height <= 110 || width - padding < 100) mode = 'scroll';
  return { mode, width, height, columns: mode === 'double' ? 2 : 1, gap };
}

export class Pagination {
  constructor(stage, layout, settings, store, nextChapter) {
    this.layout = layout;
    this.settings = settings;
    this.store = store;
    this.nextChapter = nextChapter;
    this.states = new Map();
    this.probe = el('div', { class: 'reader-page page-measure', 'aria-hidden': 'true' });
    this.copy = el('div', { class: 'page-copy' });
    this.probe.append(this.copy);
    stage.append(this.probe);
    this.probe.style.width = ((layout.width - layout.gap * (layout.columns - 1)) / layout.columns) + 'px';
    const box = getComputedStyle(this.probe);
    this.usable = layout.height - parseFloat(box.paddingTop) - parseFloat(box.paddingBottom);
    this.endSpace = parseFloat(box.getPropertyValue('--page-end-space')) || 0;
    this.closed = false;
  }

  close() {
    this.closed = true;
    this.probe.remove();
  }

  ensureOpen() {
    if (this.closed) throw new DOMException('Layout closed', 'AbortError');
  }

  async state(id) {
    const existing = this.states.get(id);
    const model = existing?.model ?? await this.store.get(id);
    this.ensureOpen();
    const state = this.states.get(id) || {
      model, pages: [], line: 0, col: 0, done: false,
      lastTextLine: model.lines.findLastIndex(line => line.text.trim()),
    };
    this.states.delete(id);
    this.states.set(id, state);
    while (this.states.size > 5) this.states.delete(this.states.keys().next().value);
    return state;
  }

  fits(reserved = 0) {
    return this.copy.getBoundingClientRect().height <= this.usable - reserved + .01
      && this.copy.scrollWidth <= this.copy.clientWidth + 1;
  }

  split(line, from) {
    const probe = lineNode(line, this.settings, from, from, false);
    this.copy.append(probe);
    let low = from, high = line.text.length;
    // Test a bounded prefix first. A multi-megabyte line should never become a measurement node.
    for (let step = 64; low < high; step *= 2) {
      const proposed = Math.min(high, from + step);
      const end = precedingBoundary(line.text, proposed);
      if (end <= low && proposed !== high) continue;
      probe.textContent = line.text.slice(from, end);
      if (end > low && this.fits()) low = end;
      else { high = proposed - 1; break; }
    }
    while (low < high) {
      const mid = Math.ceil((low + high) / 2);
      const end = precedingBoundary(line.text, mid);
      if (end <= low) {
        const next = precedingBoundary(line.text, high);
        if (next <= low) break;
        probe.textContent = line.text.slice(from, next);
        if (this.fits()) low = next;
        break;
      }
      probe.textContent = line.text.slice(from, end);
      if (this.fits()) low = end;
      else high = end - 1;
    }
    probe.remove();
    return low;
  }

  add(state) {
    this.ensureOpen();
    const { model, pages } = state;
    const fragments = [];
    const start = pages.at(-1)?.end ?? 0;
    let end = start;
    this.copy.replaceChildren();
    while (state.line <= state.lastTextLine) {
      const line = model.lines[state.line];
      const from = state.col;
      // Keep the source offsets for blank lines even when they take no space at the top of a page.
      if (!fragments.length && from === 0 && !line.text.trim()) {
        state.line++;
        end = line.logicalEnd;
        continue;
      }
      let wholeFits = false;
      if (line.text.length - from <= 8192) {
        const node = lineNode(line, this.settings, from);
        this.copy.append(node);
        const hasNextButton = model.next_id && state.line === state.lastTextLine;
        wholeFits = this.fits(hasNextButton ? this.endSpace : 0);
        if (!wholeFits) node.remove();
      }
      if (wholeFits) {
        fragments.push({ line, from, to: line.text.length, final: true });
        state.line++;
        state.col = 0;
        end = line.logicalEnd;
      } else {
        if (fragments.length) break;
        const to = this.split(line, from);
        if (to <= from || to === line.text.length && to - from === 1) throw new Error('layout_too_small');
        if (to === line.text.length) {
          // Keep at least one grapheme with the last-only tail and logical line ending.
          const lastStart = precedingBoundary(line.text, to - 1);
          if (lastStart <= from) throw new Error('layout_too_small');
          state.col = lastStart;
        } else {
          state.col = to;
        }
        fragments.push({ line, from, to: state.col, final: false });
        end = line.start + state.col;
        break;
      }
    }
    state.done = state.line > state.lastTextLine;
    if (state.done) end = model.length;
    const page = { model, index: pages.length, fragments, start, end, last: state.done };
    pages.push(page);
    this.copy.replaceChildren();
    return page;
  }

  async until(state, test) {
    let start = performance.now();
    while (!state.done && !test()) {
      this.add(state);
      if (performance.now() - start > 12) {
        await new Promise(resolve => setTimeout(resolve, 0));
        this.ensureOpen();
        start = performance.now();
      }
    }
  }

  async at(id, offset) {
    const state = await this.state(id);
    await this.until(state, () => state.pages.at(-1)?.end > offset);
    return state.pages.find(page => page.end > offset) ?? state.pages.at(-1);
  }

  async next(page) {
    const state = await this.state(page.model.id);
    await this.until(state, () => state.pages[page.index + 1]);
    return state.pages[page.index + 1] ?? null;
  }

  async previous(page) {
    if (page.index === 0) return null;
    const state = await this.state(page.model.id);
    await this.until(state, () => state.pages[page.index - 1]);
    return state.pages[page.index - 1];
  }

  async lastSpreadStart(id) {
    const state = await this.state(id);
    await this.until(state, () => false);
    const last = state.pages.length - 1;
    return state.pages[last - (last % this.layout.columns)];
  }

  async spread(page) {
    const second = this.layout.columns === 2 ? await this.next(page) : null;
    const pages = second ? [page, second] : [page];
    const spread = el('div', { class: 'spread', 'data-columns': this.layout.columns });
    spread.style.setProperty('--columns', this.layout.columns);
    spread.style.setProperty('--page-height', this.layout.height + 'px');
    for (const displayed of pages) {
      const copy = el('div', { class: 'page-copy' }, displayed.fragments.map(
        ({ line, from, to, final }) => lineNode(line, this.settings, from, to, final)));
      const end = displayed.last && displayed.model.next_id
        ? el('div', { class: 'page-end' }, el('button', {
          type: 'button', onclick: this.nextChapter,
        }, '다음 화', el('span', { 'aria-hidden': 'true' }, ' ›')))
        : null;
      spread.append(el('div', {
        class: 'reader-page', 'data-chapter': displayed.model.id,
        'data-start': displayed.start, 'data-end': displayed.end,
        role: 'group', 'aria-label': chapterTitle(displayed.model.filename) + ' · ' + (displayed.index + 1) + '페이지',
      }, copy, end));
    }
    if (this.layout.columns === 2 && !second) spread.append(el('div', { class: 'reader-page', 'aria-hidden': 'true' }));
    return { pages, spread };
  }

  warm(current) {
    const last = current.pages.at(-1);
    this.next(last).catch(() => {});
  }
}
