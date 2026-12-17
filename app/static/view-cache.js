import { api } from './api.js';

const views = new Map();
const viewRequests = new Map();
const covers = new Map();
const queuedCovers = new Map();
const coverObserver = new IntersectionObserver(entries => {
  for (const { target, isIntersecting } of entries) {
    if (!isIntersecting) continue;
    const load = queuedCovers.get(target);
    if (load) load();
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
  if (cached && !signal?.aborted) render(...cached.data);
  const request = {};
  viewRequests.set(key, request);
  let data;
  try {
    if (after) await after;
    data = await Promise.all(paths.map(path => api(path, { signal })));
  } catch (error) {
    if (signal?.aborted || started !== generation || viewRequests.get(key) !== request) return;
    if ([401, 403, 404].includes(error.status)) views.delete(key);
    if (!cached || [401, 403, 404].includes(error.status)) throw error;
  } finally {
    if (viewRequests.get(key) !== request) data = null;
    else viewRequests.delete(key);
  }
  if (!data || signal?.aborted || started !== generation) return;
  const serialized = JSON.stringify(data);
  remember(views, key, serialized === cached?.serialized ? cached : { data, serialized }, 70);
  if (serialized !== cached?.serialized) render(...data);
}

export function useCover(path, image, signal) {
  const cached = covers.get(path);
  if (cached?.url) image.src = cached.url;
  if (cached && Date.now() < cached.expires) return;
  function stop() {
    queuedCovers.delete(image);
    coverObserver.unobserve(image);
    signal.removeEventListener('abort', stop);
  }
  queuedCovers.set(image, () => {
    stop();
    loadCover(path, image, signal);
  });
  signal.addEventListener('abort', stop, { once: true });
  coverObserver.observe(image);
}

function loadCover(path, image, signal) {
  const cached = covers.get(path);
  if (cached && Date.now() < cached.expires) {
    if (cached.url) image.src = cached.url;
    return;
  }
  const started = generation;
  const pending = cached?.pending ?? fetch(path, { cache: 'no-store', credentials: 'same-origin' })
    .then(response => {
      if (!response.ok) throw new Error('cover_unavailable');
      return response.blob();
    }).then(blob => new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = reject;
      reader.readAsDataURL(blob);
    }));
  remember(covers, path, { url: cached?.url, pending }, 32);
  pending.then(url => {
    if (started !== generation) return;
    remember(covers, path, { url, expires: Date.now() + 60000 }, 32);
    if (!signal.aborted && image.getAttribute('src') !== url) image.src = url;
  }, () => {
    if (started !== generation) return;
    remember(covers, path, { expires: Date.now() + 10000 }, 32);
    if (!signal.aborted) image.removeAttribute('src');
  });
}
