import { api, setCsrf } from './api.js';

const STORAGE_PREFIX = 'nr-progress-pending:';
const EXPIRY = 24 * 60 * 60 * 1000;

function readAttempts(username) {
  try {
    const saved = JSON.parse(sessionStorage.getItem(STORAGE_PREFIX + username)) || {};
    return Object.fromEntries(Object.entries(saved).filter(([path, operation]) =>
      /^\/progress\/[0-9a-f]{32}(\/completion)?$/.test(path) &&
      operation?.expires > Date.now() && operation.body));
  } catch {
    return {};
  }
}

function storeAttempts(username, attempts) {
  try {
    if (Object.keys(attempts).length) sessionStorage.setItem(STORAGE_PREFIX + username, JSON.stringify(attempts));
    else sessionStorage.removeItem(STORAGE_PREFIX + username);
  } catch { /* Work in memory when browser storage is unavailable. */ }
}

function forgetAttempt(username, path, operation) {
  const attempts = readAttempts(username);
  if (attempts[path]?.stamp !== operation.stamp) return;
  delete attempts[path];
  storeAttempts(username, attempts);
}

export function clearProgressRecovery(username) {
  storeAttempts(username, {});
}

function temporary(error) {
  return !error.status || error.status === 401 || error.status === 408 ||
    error.status === 429 || error.status >= 500 || error.message === 'csrf';
}

function retryDelay(error, failures) {
  return Math.max(Math.min(60_000, 1000 * 2 ** Math.min(failures, 6)), (Number(error?.retry) || 0) * 1000);
}

async function request(path, options = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 7500);
  try { return await api(path, { ...options, signal: controller.signal }); }
  finally { clearTimeout(timeout); }
}

export function recoverProgress(username) {
  // Only replay requests left by the previous page. The open reader manages its own queue.
  const previous = readAttempts(username);
  let timer, running = false, failures = 0;
  async function replay() {
    if (running || !navigator.onLine) return;
    clearTimeout(timer);
    running = true;
    try {
      for (const [path, operation] of Object.entries(previous)) {
        if (readAttempts(username)[path]?.stamp !== operation.stamp) {
          delete previous[path];
          continue;
        }
        try {
          await request(path, { method: operation.method, body: operation.body });
        } catch (error) {
          if (temporary(error)) {
            timer = setTimeout(replay, retryDelay(error, ++failures));
            return;
          }
        }
        forgetAttempt(username, path, operation);
        delete previous[path];
        failures = 0;
      }
    } finally { running = false; }
  }
  if (Object.keys(previous).length) {
    addEventListener('online', replay);
    replay();
  }
}

export class ProgressWriter {
  constructor(interval, username, changed) {
    this.username = username;
    this.changed = changed;
    this.known = new Map();
    this.loading = new Map();
    this.pending = new Map();
    this.blockedVersions = new Map();
    this.novelRevision = null;
    this.readingEpoch = null;
    this.invalidated = false;
    this.closed = false;
    this.failures = 0;
    this.retryAt = 0;
    this.timer = setInterval(() => this.flush(), interval);
    this.onHide = () => { if (document.hidden) this.flush(true); };
    this.onExit = () => this.flush(true);
    this.onOnline = () => {
      this.retryAt = 0;
      this.flush();
    };
    document.addEventListener('visibilitychange', this.onHide);
    addEventListener('pagehide', this.onExit);
    addEventListener('online', this.onOnline);
  }

  get(id) {
    if (this.known.has(id)) return Promise.resolve(this.known.get(id));
    if (!this.loading.has(id)) {
      const pending = request('/progress/' + id).then(state => {
        this.known.set(id, state);
        this.novelRevision ??= state.novel_revision;
        this.readingEpoch ??= state.reading_epoch;
        return state;
      }).finally(() => this.loading.delete(id));
      this.loading.set(id, pending);
    }
    return this.loading.get(id);
  }

  async forDisplay(id) {
    let timer;
    try {
      return await Promise.race([
        this.get(id).catch(() => null),
        new Promise(resolve => { timer = setTimeout(() => resolve(null), 600); }),
      ]);
    } finally {
      clearTimeout(timer);
    }
  }

  record(chapter, offset) {
    if (this.closed || this.invalidated || this.blockedVersions.get(chapter.id) === chapter.content_version) return;
    const operation = this.pending.get(chapter.id);
    this.pending.delete(chapter.id);
    this.pending.set(chapter.id, { ...operation, chapter, offset });
  }

  complete(chapter, value) {
    if (this.closed || this.invalidated || this.blockedVersions.get(chapter.id) === chapter.content_version) return;
    const operation = this.pending.get(chapter.id) || { chapter };
    operation.completed = value;
    this.pending.set(chapter.id, operation);
    this.flush();
  }

  flush(keepalive = false) {
    if (this.awaitingChoice) return Promise.resolve();
    if (this.saving) return this.saving;
    if (this.invalidated || !this.pending.size || this.closed || !navigator.onLine ||
        Date.now() < this.retryAt) return Promise.resolve();
    this.saving = this.drain(keepalive).finally(() => { this.saving = null; });
    return this.saving;
  }

  async send(path, method, body, keepalive) {
    const checkpoint = {
      method, body, stamp: Date.now() + ':' + Math.random(), expires: Date.now() + EXPIRY,
    };
    const attempts = readAttempts(this.username);
    delete attempts[path];
    attempts[path] = checkpoint;
    storeAttempts(this.username, Object.fromEntries(Object.entries(attempts).slice(-20)));
    try {
      const saved = await request(path, { method, body, keepalive });
      forgetAttempt(this.username, path, checkpoint);
      return saved;
    } catch (error) {
      if (!temporary(error)) forgetAttempt(this.username, path, checkpoint);
      throw error;
    }
  }

  accept(id, saved) {
    this.known.set(id, saved);
    this.novelRevision = saved.novel_revision;
    this.lastActive = saved.resume_chapter_id;
  }

  invalidate() {
    this.invalidated = true;
    this.pending.clear();
  }

  async drain(keepalive) {
    while (this.pending.size && !this.closed) {
      const [id, entry] = this.pending.entries().next().value;
      this.pending.delete(id);
      let attempt;
      try {
        let saved = await this.get(id);
        if (saved.reading_epoch !== this.readingEpoch) {
          this.invalidate();
          return;
        }
        if (entry.offset !== undefined && (saved.offset_utf16 !== entry.offset ||
          saved.content_version !== entry.chapter.content_version || saved.resume_chapter_id !== id ||
          this.lastActive !== undefined && this.lastActive !== id)) {
          attempt = {
            content_version: entry.chapter.content_version, offset_utf16: entry.offset,
            expected_chapter_revision: saved.chapter_revision, expected_novel_revision: this.novelRevision,
            activate: true, reading_epoch: this.readingEpoch,
          };
          saved = await this.send('/progress/' + id, 'PUT', attempt, keepalive);
          this.accept(id, saved);
        }
        if (entry.completed !== undefined && Boolean(saved.completed_at) !== entry.completed) {
          attempt = {
            completed: entry.completed, expected_chapter_revision: saved.chapter_revision,
            reading_epoch: this.readingEpoch,
          };
          saved = await this.send('/progress/' + id + '/completion', 'POST', attempt, keepalive);
          this.accept(id, saved);
        }
        this.failures = 0;
        this.retryAt = 0;
        this.changed(id, saved);
      } catch (error) {
        if (error.message === 'reading_reset') {
          this.invalidate();
          return;
        }
        if (error.message === 'progress_conflict' && error.data) {
          const current = error.data;
          if (current.reading_epoch !== this.readingEpoch) {
            this.invalidate();
            return;
          }
          const recoveredWrite = attempt &&
            current.chapter_revision === attempt.expected_chapter_revision + 1 &&
            (attempt.offset_utf16 !== undefined
              ? current.offset_utf16 === attempt.offset_utf16 && current.content_version === attempt.content_version &&
                current.resume_chapter_id === id && current.novel_revision === attempt.expected_novel_revision + 1
              : Boolean(current.completed_at) === attempt.completed && current.novel_revision === this.novelRevision);
          this.known.clear();
          this.accept(id, current);
          this.changed(id, current);
          if (!recoveredWrite) {
            // Keep the remote anchor and this tab's current visual position.
            // A subsequent reading action can start from the new revision.
            this.pending.clear();
            if (attempt?.expected_novel_revision < current.novel_revision) this.onConflict?.(current);
            return;
          }
          this.requeue(id, entry);
          continue;
        }
        if (error.message === 'content_changed') {
          this.blockedVersions.set(id, entry.chapter.content_version);
          this.pending.delete(id);
          continue;
        }
        if (!temporary(error)) continue;
        this.requeue(id, entry);
        this.retryAt = Date.now() + retryDelay(error, ++this.failures);
        if (error.message === 'csrf') {
          try {
            const me = await request('/me');
            if (me.username === this.username) setCsrf(me.csrf);
            else this.invalidate();
          } catch { /* Retry when the same account becomes available. */ }
        }
        return;
      }
    }
  }

  requeue(id, entry) {
    const newer = this.pending.get(id);
    this.pending.delete(id);
    this.pending = new Map([[id, { ...entry, ...newer }], ...this.pending]);
  }

  close() {
    this.changed = () => {};
    this.flush(true).finally(() => { this.closed = true; });
    clearInterval(this.timer);
    document.removeEventListener('visibilitychange', this.onHide);
    removeEventListener('pagehide', this.onExit);
    removeEventListener('online', this.onOnline);
  }
}
