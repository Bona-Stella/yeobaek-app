import { el } from './api.js';
import { chapterTitle, lineNode, precedingBoundary } from './text-model.js';

function readingY() { return Math.round((visualViewport?.height ?? innerHeight) * .2); }

function offsetAt(node, y) {
  const text = node.firstChild;
  const start = Number(node.dataset.start);
  if (!text?.length) return start;
  const range = new Range();
  let left = 0, right = text.length;
  while (left < right) {
    const mid = Math.floor((left + right) / 2);
    range.setStart(text, mid);
    range.setEnd(text, Math.min(mid + 1, text.length));
    if (range.getBoundingClientRect().bottom <= y) left = mid + 1;
    else right = mid;
  }
  return start + precedingBoundary(text.data, left);
}

export class ScrollReader {
  constructor(stage, model, settings, callbacks) {
    this.settings = settings;
    this.callbacks = callbacks;
    this.model = model;
    this.suppressed = true;
    this.closed = false;
    this.chunkNodes = new Map();
    this.node = el('article', { class: 'scroll-chapter', 'data-chapter': model.id },
      el('h2', {}, chapterTitle(model.filename)));
    stage.replaceChildren(el('div', { class: 'scroll-strip' }, this.node));
    for (let index = 0; index < model.lines.length; index += 80) {
      const lines = model.lines.slice(index, index + 80);
      const group = el('div', { class: 'scroll-lines' });
      const estimatedHeight = Math.max(lines.length, 1) * 35;
      group.style.setProperty('--estimated-lines', estimatedHeight + 'px');
      const chunk = { group, lines, height: estimatedHeight, mounted: false };
      if (model.lines.length <= 160 || index < 80) this.mountChunk(chunk);
      else group.style.height = estimatedHeight + 'px';
      this.chunkNodes.set(group, chunk);
      this.node.append(group);
    }

    this.end = el('div', { class: 'scroll-end', 'data-end-marker': true },
      el('p', {}, model.next_id ? '회차 끝' : '작품 끝'));
    if (model.next_id) {
      this.swipeTarget = el('button', {
        class: 'chapter-swipe', 'data-chapter-swipe': true,
        onclick: () => callbacks.navigate(),
      }, el('span', { 'aria-hidden': 'true' }, '↓'), ' 밀거나 눌러 다음 화');
      this.end.append(this.swipeTarget);
    }
    this.node.append(this.end);

    this.chunkObserver = new IntersectionObserver(entries => {
      for (const entry of entries) {
        const chunk = this.chunkNodes.get(entry.target);
        if (!chunk || this.suppressed) continue;
        if (entry.isIntersecting) this.mountChunk(chunk);
        else if (chunk.mounted) this.unmountChunk(chunk);
      }
    }, { rootMargin: '950px 0px' });
    if (this.chunkNodes.size > 2) {
      for (const group of this.chunkNodes.keys()) this.chunkObserver.observe(group);
    }
    this.onScroll = () => {
      if (!this.suppressed && !this.frame) this.frame = requestAnimationFrame(() => this.update());
    };
    addEventListener('scroll', this.onScroll, { passive: true });
  }

  mountChunk(chunk) {
    if (chunk.mounted) return;
    const position = chunk.group.getBoundingClientRect();
    chunk.group.replaceChildren(...chunk.lines.map(line => lineNode(line, this.settings)));
    chunk.group.style.removeProperty('height');
    chunk.mounted = true;
    if (position.height && position.bottom < 0) {
      scrollBy(0, chunk.group.getBoundingClientRect().height - position.height);
    }
  }

  unmountChunk(chunk) {
    const newHeight = chunk.group.getBoundingClientRect().height;
    if (newHeight) chunk.height = newHeight;
    chunk.group.style.height = chunk.height + 'px';
    chunk.group.replaceChildren();
    chunk.mounted = false;
  }

  async restore(offset) {
    const chunk = [...this.chunkNodes.values()].findLast(part => part.lines[0].start <= offset);
    if (chunk && !chunk.mounted) this.mountChunk(chunk);
    const paragraphs = [...(chunk?.group ?? this.node).querySelectorAll('.reader-line')];
    const line = paragraphs.find((item, index) =>
      Number(item.dataset.start) <= offset &&
      (index === paragraphs.length - 1 || Number(paragraphs[index + 1].dataset.start) > offset));
    if (line && offset > 0) {
      if (chunk) chunk.group.style.contentVisibility = 'visible';
      const range = new Range();
      const text = line.firstChild;
      let y = line.getBoundingClientRect().top;
      if (text?.length) {
        const col = Math.min(text.length - 1, offset - Number(line.dataset.start));
        range.setStart(text, col);
        range.setEnd(text, col + 1);
        y = range.getBoundingClientRect().top;
      }
      scrollTo(0, scrollY + y - readingY() + 1);
      if (chunk) chunk.group.style.removeProperty('content-visibility');
    } else scrollTo(0, 0);
    await new Promise(resolve => requestAnimationFrame(resolve));
    if (this.closed) return;
    this.suppressed = false;
    for (const part of this.chunkNodes.values()) {
      const rect = part.group.getBoundingClientRect();
      if (rect.bottom >= -950 && rect.top < innerHeight + 950) this.mountChunk(part);
    }
    this.chromeY = this.scrollPosition();
  }

  anchor() {
    const y = readingY();
    const groups = this.chunkNodes.keys();
    let lines = [];
    for (const group of groups) {
      if (group.getBoundingClientRect().bottom > y) {
        const chunk = this.chunkNodes.get(group);
        if (chunk && !chunk.mounted) this.mountChunk(chunk);
        lines = group.children;
        break;
      }
    }
    for (const line of lines) {
      if (line.getBoundingClientRect().bottom > y) return { model: this.model, offset: offsetAt(line, y) };
    }
    return { model: this.model, offset: this.model.length };
  }

  scrollPosition() {
    // Ignore elastic overscroll when determining the reading direction.
    return Math.max(0, Math.min(scrollY, document.documentElement.scrollHeight - innerHeight));
  }

  update() {
    this.frame = 0;
    if (this.closed || this.suppressed) return;
    const y = this.scrollPosition();
    if (Math.abs(y - this.chromeY) >= 24) {
      this.callbacks.chrome(y > this.chromeY);
      this.chromeY = y;
    }
    this.callbacks.position(this.anchor());
    if (!this.atEnd()) {
      clearTimeout(this.completionTimer);
      this.completionTimer = null;
    } else if (!this.completed && !this.completionTimer) {
      this.completionTimer = setTimeout(() => {
        this.completionTimer = null;
        if (this.closed || !this.atEnd()) return;
        this.completed = true;
        this.callbacks.complete(this.model);
      }, 750);
    }
  }

  swipeDirection(target, point) {
    if (!this.swipeTarget) return null;
    if (target.closest?.('[data-chapter-swipe]')) return 'vertical';
    if (target.closest?.('button,a,input,select,textarea,[contenteditable]')) return null;
    const viewport = window.visualViewport;
    const top = viewport?.offsetTop ?? 0;
    const height = viewport?.height ?? innerHeight;
    const end = this.end.getBoundingClientRect();
    // A separate swipe once the footer is visible, independent of Safari's
    // reported scroll height, toolbar expansion, and elastic overscroll.
    if (end.bottom > top + height + 16 || end.bottom < top || end.top > top + height - 48) return null;
    return point.clientY >= top + height * .65 ? 'vertical' : 'up';
  }

  atEnd() {
    const viewport = window.visualViewport;
    const bottom = (viewport?.offsetTop ?? 0) + (viewport?.height ?? innerHeight);
    return this.end.getBoundingClientRect().top <= readingY()
      || (scrollY > 0 && this.end.getBoundingClientRect().bottom <= bottom + 2
        && scrollY + bottom >= document.documentElement.scrollHeight - 3);
  }

  close() {
    this.closed = true;
    this.chunkObserver.disconnect();
    this.chunkNodes.clear();
    removeEventListener('scroll', this.onScroll);
    cancelAnimationFrame(this.frame);
    clearTimeout(this.completionTimer);
  }
}
