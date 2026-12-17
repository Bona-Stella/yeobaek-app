import { el } from './api.js';

export function wheelView(label, range, value, choose, back) {
  const { min, max, step, unit, automatic } = range;
  const decimals = String(step).split('.')[1]?.length ?? 0;
  const values = Array.from({ length: Math.round((max - min) / step) + 1 }, (_, index) =>
    Number((min + index * step).toFixed(decimals)));
  if (Number.isFinite(value) && value >= min && value <= max && !values.includes(value)) {
    values.push(value);
    values.sort((left, right) => left - right);
  }
  if (automatic) values.unshift(null);

  const format = value => value === null ? '자동' : value + (unit ? ' ' + unit : '');
  let index = -1;
  const initialIndex = Math.max(0, values.indexOf(value));
  const rows = values.map((value, i) => el('div', {
    class: 'wheel-option', id: 'reading-wheel-option-' + i, role: 'option',
    'aria-selected': 'false', onclick: () => select(i),
  }, format(value)));
  const wheel = el('div', { class: 'settings-wheel', role: 'listbox', tabindex: 0,
    'aria-label': label, 'aria-describedby': 'reading-wheel-range' }, rows);
  const confirm = el('button', { class: 'primary', type: 'button', onclick: () => {
    choose(values[visibleIndex()]);
  } }, '선택');
  const heading = el('h2', { id: 'reading-wheel-title' }, label);
  const view = el('div', { class: 'settings-form' },
    el('header', {}, heading),
    el('div', { class: 'settings-wheel-body' },
      el('p', { id: 'reading-wheel-range', class: 'muted small' },
        format(min) + '부터 ' + format(max) + '까지 · ' + format(step) + ' 간격'), wheel),
    el('footer', { class: 'settings-footer' }, el('div', { class: 'actions' }, confirm,
      el('button', { type: 'button', onclick: back }, '뒤로'))));

  function visibleIndex() {
    return Math.max(0, Math.min(rows.length - 1, Math.round(wheel.scrollTop / rows[0].offsetHeight)));
  }

  function highlight(next) {
    if (next === index) return;
    rows[index]?.setAttribute('aria-selected', 'false');
    index = next;
    rows[index].setAttribute('aria-selected', 'true');
    wheel.setAttribute('aria-activedescendant', rows[index].id);
  }

  function select(next) {
    highlight(Math.max(0, Math.min(rows.length - 1, next)));
    wheel.scrollTop = index * rows[0].offsetHeight;
  }

  function center() {
    wheel.style.setProperty('--wheel-inset', Math.max(0, (wheel.clientHeight - rows[0].offsetHeight) / 2) + 'px');
    select(index);
  }

  wheel.addEventListener('scroll', () => highlight(visibleIndex()), { passive: true });
  wheel.addEventListener('keydown', event => {
    const step = { ArrowUp: -1, ArrowDown: 1, PageUp: -5, PageDown: 5 }[event.key];
    if (step) select(index + step);
    else if (event.key === 'Home') select(0);
    else if (event.key === 'End') select(rows.length - 1);
    else if (event.key === 'Enter' || event.key === ' ') confirm.click();
    else return;
    event.preventDefault();
  });
  const resize = new ResizeObserver(center);
  return {
    view,
    open() {
      highlight(initialIndex);
      center();
      resize.observe(wheel);
      wheel.focus({ preventScroll: true });
    },
    close() { resize.disconnect(); },
  };
}
