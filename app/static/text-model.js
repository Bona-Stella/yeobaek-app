import { api, el } from './api.js';

const segmenter = typeof Intl.Segmenter === 'function' ? new Intl.Segmenter('ko', { granularity: 'grapheme' }) : null;

export function chapterTitle(filename) {
  return filename.replace(/\.txt$/i, '') || filename;
}

export function boundaries(text) {
  if (segmenter) return Array.from(segmenter.segment(text), item => item.index).concat(text.length);
  const result = [0];
  for (const point of text) result.push(result.at(-1) + point.length);
  return result;
}

export function precedingBoundary(text, offset) {
  const clamped = Math.min(text.length, Math.max(0, offset));
  if (clamped === text.length) return clamped;
  return segmenter?.segment(text).containing(clamped)?.index ??
    (clamped && /[\uDC00-\uDFFF]/.test(text[clamped]) ? clamped - 1 : clamped);
}

export function normalizeAnchor(model, progress) {
  if (progress?.offset_utf16 == null) return { offset: 0, approximate: false };
  if (progress.content_version === model.content_version) {
    return { offset: precedingBoundary(model.text, progress.offset_utf16), approximate: false };
  }
  const before = progress.context_before || '';
  const after = progress.context_after || '';
  const match = before + after;
  const index = match ? model.text.indexOf(match) : -1;
  if (index >= 0 && model.text.indexOf(match, index + 1) < 0) {
    return { offset: precedingBoundary(model.text, index + before.length), approximate: false };
  }
  const start = Math.max(0, progress.paragraph_index - 4);
  const nearby = model.lines.slice(start, progress.paragraph_index + 5);
  if (after || before) {
    const clue = after || before;
    const hits = [];
    for (const line of nearby) {
      const at = line.text.indexOf(clue);
      if (at >= 0 && line.text.indexOf(clue, at + 1) < 0) {
        hits.push(line.start + at + (after ? 0 : before.length));
      } else if (at >= 0) hits.push(null, null);
    }
    if (hits.length === 1) {
      return { offset: precedingBoundary(model.text, hits[0]), approximate: true };
    }
  }
  const approximate = progress.progress_pct == null ? progress.offset_utf16 :
    Math.floor(model.length * progress.progress_pct / 100);
  return { offset: precedingBoundary(model.text, approximate), approximate: true };
}

export class ChapterStore {
  constructor(capacity = 8) {
    this.cache = new Map();
    this.capacity = capacity;
    this.controller = new AbortController();
  }

  get(id) {
    const existing = this.cache.get(id);
    if (existing && existing.expires > Date.now()) {
      this.cache.delete(id);
      this.cache.set(id, existing);
      return existing.result;
    }
    const entry = { expires: Infinity };
    entry.result = this.load(id).then(model => {
      entry.expires = Date.now() + 60000;
      return model;
    }).catch(error => {
      if (this.cache.get(id) === entry) this.cache.delete(id);
      throw error;
    });
    this.cache.set(id, entry);
    while (this.cache.size > this.capacity) this.cache.delete(this.cache.keys().next().value);
    return entry.result;
  }

  async load(id) {
    const options = { signal: this.controller.signal };
    let info;
    let start = 0;
    const lines = [];
    do {
      const path = '/chapters/' + id + '/content?start=' + start;
      const chunk = await api(start ? path : path + '&include_chapter=true', options);
      // Older servers may still be handling requests during a rolling update.
      info ??= chunk.chapter ?? await api('/chapters/' + id, options);
      if (chunk.content_version !== info.content_version || chunk.start !== start ||
          (chunk.next_start !== null && chunk.next_start <= start)) {
        throw new Error('content_changed');
      }
      for (const line of chunk.lines) {
        const previous = lines.at(-1);
        if (previous?.paragraph_index === line.paragraph_index) {
          previous.parts.push(line.text);
          previous.end = line.end;
          previous.newline = line.newline;
        } else {
          const { text, ...metadata } = line;
          lines.push({ ...metadata, parts: [text] });
        }
      }
      start = chunk.next_start;
    } while (start !== null);
    for (const line of lines) {
      line.text = line.parts.join('');
      delete line.parts;
      line.logicalEnd = line.end + Number(line.newline);
    }
    return { ...info, lines, text: lines.map(line => line.text + (line.newline ? '\n' : '')).join('') };
  }

  clear() {
    this.controller.abort();
    this.controller = new AbortController();
    this.cache.clear();
  }

  invalidate(id) { this.cache.delete(id); }
}

export function lineNode(line, settings, from = 0, to = line.text.length, final = true) {
  const bubble = line.dialogue && settings.bubbles;
  const className = 'reader-line' + (bubble ? ' dialogue' : '') + (bubble && settings.tails && final ? ' tail' : '');
  return el('p', { class: className, 'data-start': line.start + from, 'data-end': line.start + to },
    document.createTextNode(line.text.slice(from, to)));
}
