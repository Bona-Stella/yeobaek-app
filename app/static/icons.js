import { el } from './api.js';

const paths = {
  search: 'M21 21l-4.3-4.3M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0Z',
  refresh: 'M20 4v5h-5M20 9a8.5 8.5 0 1 0 .2 6',
  scan: 'M8 4H4v4m12-4h4v4m0 8v4h-4M4 16v4h4M7 12h10',
  reset: 'M4 4v5h5M4 9a8.5 8.5 0 1 1-.2 6M12 8v4l2.4 1.6',
  settings: 'M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7ZM10 3h4l.5 2.5 2 .9 2.2-1.1 2 3.5-1.8 1.6v2.3l1.8 1.6-2 3.5-2.2-1.1-2 .9L14 20h-4l-.5-2.4-2-.9-2.2 1.1-2-3.5 1.8-1.6v-2.3L3.3 9l2-3.5 2.2 1.1 2-.9Z',
  logout: 'M10 4H4v16h6M10 12h10m-5-5 5 5-5 5',
  users: 'M16 19v-2a3 3 0 0 0-3-3H7a3 3 0 0 0-3 3v2m13-5a3 3 0 0 1 3 3v2M16 5a3 3 0 0 1 0 6m-3-3a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
  library: 'M4 4h4v16H4zm6 0h4v16h-4zm6 2 3-.7 3.5 14-3 .8z',
};

export function iconControl(icon, label, attrs = {}) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', paths[icon]);
  svg.append(path);
  return el(attrs.href ? 'a' : 'button', {
    ...(attrs.href ? {} : { type: 'button' }), ...attrs,
    class: attrs.href ? 'button icon-control' : 'icon-control', 'aria-label': label, title: label,
  }, svg);
}
