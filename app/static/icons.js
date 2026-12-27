import { el } from './api.js';

const paths = {
  clear: 'M6 6l12 12M18 6 6 18',
  book: 'M19 17H7a2 2 0 0 0 0 4h12V3H7a2 2 0 0 0-2 2v14M9 3v14M13 7h3',
  filters: 'M3 7h4m4 0h10M3 17h10m4 0h4M11 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm6 10a2 2 0 1 1-4 0 2 2 0 1 1 4 0Z',
  title: 'M3 6h11M3 12h8M3 18h5M18 5v14m-3-3 3 3 3-3',
  recent: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v5l3 2',
  added: 'M6 3v4m12-4v4M3 10h18M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM12 13v5m-2.5-2.5h5',
  check: 'M4 12l5 5L20 6',
  star: 'M12 2.8l2.85 5.84 6.45.93-4.67 4.54 1.1 6.42L12 17.5l-5.73 3.03 1.1-6.42L2.7 9.57l6.45-.93Z',
  eye: 'M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Zm13 0a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
  search: 'M21 21l-4.3-4.3M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0Z',
  refresh: 'M20 4v5h-5M20 9a8.5 8.5 0 1 0 .2 6',
  scan: 'M8 4H4v4m12-4h4v4m0 8v4h-4M4 16v4h4M7 12h10',
  reset: 'M4 4v5h5M4 9a8.5 8.5 0 1 1-.2 6M12 8v4l2.4 1.6',
  settings: 'M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7ZM10 3h4l.5 2.5 2 .9 2.2-1.1 2 3.5-1.8 1.6v2.3l1.8 1.6-2 3.5-2.2-1.1-2 .9L14 20h-4l-.5-2.4-2-.9-2.2 1.1-2-3.5 1.8-1.6v-2.3L3.3 9l2-3.5 2.2 1.1 2-.9Z',
  logout: 'M10 4H4v16h6M10 12h10m-5-5 5 5-5 5',
  users: 'M16 19v-2a3 3 0 0 0-3-3H7a3 3 0 0 0-3 3v2m13-5a3 3 0 0 1 3 3v2M16 5a3 3 0 0 1 0 6m-3-3a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
  library: 'M4 4h4v16H4zm6 0h4v16h-4zm6 2 3-.7 3.5 14-3 .8z',
};

export function iconSvg(icon) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', paths[icon]);
  svg.append(path);
  return svg;
}

export function iconControl(icon, label, attrs = {}) {
  return el(attrs.href ? 'a' : 'button', {
    ...(attrs.href ? {} : { type: 'button' }), ...attrs,
    class: attrs.href ? 'button icon-control' : 'icon-control', 'aria-label': label, title: label,
  }, iconSvg(icon));
}
