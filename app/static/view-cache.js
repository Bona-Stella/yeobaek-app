import { api } from './api.js';

const views = new Map();
const viewRequests = new Map();
const covers = new Map();
const queuedCovers = new Map();
const coverObserver = new IntersectionObserver(entries => {
  for (const { target, isIntersecting } of entries) {
    if (!isIntersecting) continue;
    queuedCovers.get(target)?.load();
  }
}, { rootMargin: '200px' });
let generation = 0;

function remember(cache, key, value, limit) {
  cache.delete(key);
  cache.set(key, value);
  if (cache.size > limit) cache.delete(cache.keys().next().value);
}

export function clearViews() {
  generation++;
  views.clear();
  viewRequests.clear();
  covers.clear();
}

export async function showView(paths, render, { signal, after } = {}) {
  const key = paths.join('\n');
  const cached = views.get(key);
  const started = generation;
  if (signal?.aborted) return;
  const request = {};
  viewRequests.set(key, request);
  let data;
  try {
    if (after) await after;
    if (signal?.aborted || started !== generation) return;
    data = await Promise.all(paths.map(path => api(path, { signal })));
  } catch (error) {
    if (signal?.aborted || started !== generation || viewRequests.get(key) !== request) return;
    if ([401, 403, 404].includes(error.status)) views.delete(key);
    if (!cached || [401, 403, 404].includes(error.status)) throw error;
    data = cached;
  } finally {
    if (viewRequests.get(key) !== request) data = null;
    else viewRequests.delete(key);
  }
  if (!data || signal?.aborted || started !== generation) return;
  // Only use the last snapshot on failure. Never paint it before a successful response.
  remember(views, key, data, 70);
  await render(...data);
}

export function releaseCover(card) {
  queuedCovers.get(card.querySelector('.cover img'))?.stop();
}

export function useCover(path, image, signal, eager) {
  async function load() {
    const url = await coverUrl(path);
    if (signal.aborted) return;
    if (url) {
      image.src = url;
      try {
        await image.decode();
        return;
      } catch { /* Fall back to the title for invalid image data. */ }
    }
    if (!signal.aborted) image.remove();
  }
  if (eager || covers.get(path)?.expires > Date.now()) return load();

  function stop() {
    queuedCovers.delete(image);
    coverObserver.unobserve(image);
    signal.removeEventListener('abort', stop);
  }
  queuedCovers.set(image, { stop, load() { stop(); load(); } });
  signal.addEventListener('abort', stop, { once: true });
  coverObserver.observe(image);
}

function coverUrl(path) {
  const cached = covers.get(path);
  if (cached && Date.now() < cached.expires) return cached.url;
  if (cached?.pending) return cached.pending;
  const started = generation;
  const pending = fetch(path, { cache: 'no-store', credentials: 'same-origin' })
    .then(response => {
      if (!response.ok) throw new Error('cover_unavailable');
      return response.blob();
    }).then(blob => new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = reject;
      reader.readAsDataURL(blob);
    })).then(url => {
      if (started !== generation) return;
      remember(covers, path, { url, expires: Date.now() + 60000 }, 32);
      return url;
    }, () => {
      if (started !== generation) return;
      remember(covers, path, { expires: Date.now() + 10000 }, 32);
    });
  remember(covers, path, { pending }, 32);
  return pending;
}
