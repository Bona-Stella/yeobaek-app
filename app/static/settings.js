import { api, el, errorText } from './api.js';
import { clearToast, showToast } from './toast.js';
import { turnPage } from './animation.js';
import { wheelView } from './settings-wheel.js';

const modes = { auto: '자동', scroll: '세로 스크롤', single: '1페이지', double: '2페이지' };
const groups = [
  ['읽기 화면', [
    ['mode', '기기 공통 보기', modes],
    ['device', '이 기기에서만 보기', { default: '기기 공통 설정 사용', ...modes }],
    ['theme', '테마', { dark: '어둡게', light: '밝게', black: 'OLED 블랙' }],
  ]],
  ['글자와 여백', [
    ['font', '글꼴', { serif: '명조', sans: '고딕', custom: '사용자 글꼴' }],
    ['font_size', '글자 크기', { min: 14, max: 36, step: 1, unit: 'px' }],
    ['line_height', '줄 간격', { min: 1.2, max: 2.5, step: .05 }],
    ['letter_spacing', '자간', { min: -.5, max: 3, step: .1, unit: 'px' }],
    ['padding', '좌우 여백', { min: 8, max: 64, step: 1, unit: 'px', automatic: true }],
    ['vertical_padding', '상하 여백', { min: 0, max: 64, step: 1, unit: 'px', automatic: true }],
  ]],
  ['말풍선', [
    ['bubbles', '대사 말풍선'],
    ['tails', '말풍선 꼬리'],
  ]],
  ['책장 넘김', [
    ['animation', '책장 넘김 효과'],
    ['motion', '이 기기에서만 넘김 효과', { system: '시스템 설정 따르기', always: '항상 켜기' }],
    ['turn_effect', '넘김 방식', { flip: '책장 넘김 (Flip)', curl: '종이 말림 (Curl)' }],
    ['duration', '넘김 시간', { min: 100, max: 500, step: 10, unit: 'ms' }],
  ]],
];

export const defaults = {
  font: 'serif', font_size: 19, line_height: 1.55, letter_spacing: .3, padding: null, vertical_padding: null,
  theme: 'dark', mode: 'auto', animation: true, turn_effect: 'flip', duration: 250, bubbles: true, tails: true,
};

const fonts = {
  serif: '"Reader Noto Serif KR", "AppleMyungjo", Batang, serif',
  sans: '"Reader Noto Sans KR", "Apple SD Gothic Neo", system-ui, sans-serif',
  custom: 'var(--custom-reader-font, "Reader Noto Serif KR", "AppleMyungjo", Batang, serif)',
};

const localOverrides = new Map();
function deviceSetting(key, username, fallback) {
  const name = 'nr-' + key + '-' + username;
  if (localOverrides.has(name)) return localOverrides.get(name) || fallback;
  try { return localStorage.getItem(name) || fallback; }
  catch { return fallback; }
}

function setDeviceSetting(key, username, value) {
  const name = 'nr-' + key + '-' + username;
  localOverrides.set(name, value);
  try {
    if (value) localStorage.setItem(name, value);
    else localStorage.removeItem(name);
  } catch { /* Keep the choice for this open tab if storage is unavailable. */ }
}

const profiles = {
  day: { theme: 'light', font_size: 18, line_height: 1.6 },
  night: { theme: 'dark', font_size: 19, line_height: 1.7 },
  sleep: { theme: 'black', font_size: 21, line_height: 1.8 },
};
const appearance = ['theme', 'font', 'font_size', 'line_height', 'letter_spacing', 'padding', 'vertical_padding',
  'bubbles', 'tails'];
const personal = [
  ['awake', '화면 꺼짐 방지'], ['episode', '현재 회차'], ['percent', '진행률'], ['clock', '현재 시간'],
  ['battery', '배터리 잔량'], ['remaining', '남은 페이지'], ['minutes', '예상 남은 시간'],
];
const deviceKeys = new Set(['device', 'motion', ...personal.map(([key]) => key)]);

export function readerOptions(username) {
  return Object.fromEntries(personal.map(([key]) => [key, deviceSetting(key, username, '') === 'on']));
}

export function localAppearance(settings, username, name = deviceSetting('profile', username, 'common')) {
  if (!Object.hasOwn(profiles, name)) return settings;
  let saved;
  try { saved = JSON.parse(deviceSetting('profile-' + name, username, '{}')); } catch { saved = {}; }
  const values = { ...settings, ...profiles[name] };
  for (const key of appearance) if (Object.hasOwn(saved ?? {}, key)) values[key] = saved[key];
  return values;
}

export function deviceMode(settings, username) {
  return deviceSetting('mode', username, settings.mode);
}

export function pageMotion(settings, username) {
  return deviceSetting('motion', username, 'system') === 'always'
    ? { ...settings, animation: true, ignoreReducedMotion: true }
    : settings;
}

function motionDescription(settings, mode) {
  if (mode === 'scroll') return '현재 세로 스크롤 보기입니다. 책장 효과는 1페이지와 2페이지 보기에서 표시됩니다.';
  if (!settings.animation) return '현재 책장 넘김 효과가 꺼져 있습니다.';
  if (!settings.ignoreReducedMotion && matchMedia('(prefers-reduced-motion: reduce)').matches)
    return '현재 기기의 동작 줄이기에 따라 페이지가 즉시 전환됩니다.';
  return '현재 ' + (mode === 'double' ? '2페이지' : '1페이지') + ' 보기에서 책장 효과가 켜져 있습니다.';
}

function motionPreview(host, controls, signal) {
  let sample = 0;
  const spread = number => el('div', { class: 'spread', 'data-columns': '2' },
    el('div', { class: 'reader-page' }, number + '쪽'),
    el('div', { class: 'reader-page' }, number + 1 + '쪽'));
  const button = el('button', { type: 'button', onclick: async () => {
    const next = spread(sample === 0 ? 3 : 1);
    button.disabled = true;
    host.hidden = false;
    if (!host.firstElementChild) host.append(spread(1));
    const current = host.firstElementChild;
    try {
      const duration = controls.get('duration').read();
      host.style.setProperty('--page-turn-duration', duration + 'ms');
      await turnPage(host, current, next, sample === 0 ? 1 : -1, {
        animation: true, ignoreReducedMotion: true, turn_effect: controls.get('turn_effect').read(), duration,
      }, signal);
      if (!signal.aborted) sample ^= 1;
    } finally { button.disabled = false; }
  } }, '효과 미리보기');
  return button;
}

export function applySettings(settings) {
  const root = document.documentElement;
  root.dataset.readerTheme = settings.theme;
  const css = root.style;
  css.setProperty('--pref-font', fonts[settings.font]);
  css.setProperty('--pref-font-size', settings.font_size + 'px');
  css.setProperty('--pref-line-height', String(settings.line_height));
  css.setProperty('--pref-letter-spacing', settings.letter_spacing + 'px');
  css.setProperty('--pref-duration', settings.duration + 'ms');
  for (const [value, property] of [[settings.padding, '--pref-padding'],
    [settings.vertical_padding, '--pref-vertical-padding']]) {
    if (value == null) css.removeProperty(property);
    else css.setProperty(property, value + 'px');
  }
}

export function settingsDialog(background, initial, username, onChange, opener, currentMode, onClose) {
  let state = initial;
  let closed = false;
  let saving = false;
  let picker;
  const events = new AbortController();
  const { signal } = events;
  const controls = new Map();
  let device = deviceSetting('mode', username, 'default');
  let motion = deviceSetting('motion', username, 'system');
  const save = el('button', { class: 'primary', type: 'submit' }, '저장');
  const preview = el('div', { class: 'motion-preview', hidden: true, 'aria-label': '책장 넘김 예시' });
  const title = el('h2', { id: 'settings-title', tabindex: -1 }, '읽기 설정');
  const enable = el('button', { type: 'button', onclick: () => {
    if (saving) return;
    setDeviceSetting('motion', username, 'always');
    if (currentMode === 'scroll') setDeviceSetting('mode', username, 'single');
    close();
    onChange(state);
  } }, '이 기기에서 효과 켜기');
  const restore = el('button', { type: 'button', onclick: () => {
    profile.value = 'common';
    fill(defaults, 'default', 'system', {});
    showToast('기본값을 불러왔습니다. 저장하면 적용됩니다.', { host: panel });
  } }, '기본값 복원');
  const currentMotion = pageMotion(state.settings, username);
  enable.hidden = !currentMode || motion === 'always' || currentMode !== 'scroll' && currentMotion.animation &&
    !matchMedia('(prefers-reduced-motion: reduce)').matches;
  const motionInfo = el('div', { class: 'settings-motion' },
    currentMode ? el('p', { class: 'small muted' }, motionDescription(currentMotion, currentMode)) : null,
    el('div', { class: 'actions' }, enable, motionPreview(preview, controls, signal)), preview);
  const sections = groups.map(([label, fields]) => el('section', { class: 'settings-group' },
    el('h3', {}, label), label === '책장 넘김' ? motionInfo : null,
    el('div', { class: 'settings-fields' }, fields.map(makeField))));
  const profile = el('select', { 'aria-label': '독서 프리셋' },
    ...Object.entries({ common: '공통 설정', day: '주간', night: '야간', sleep: '취침' })
      .map(([key, name]) => el('option', { value: key }, name)));
  profile.value = deviceSetting('profile', username, 'common');
  profile.addEventListener('change', () => {
    const chosen = localAppearance(state.settings, username, profile.value);
    for (const key of appearance) controls.get(key).write(chosen[key]);
  });
  sections[0].querySelector('.settings-fields').prepend(el('label', { class: 'field' }, '독서 프리셋', profile));
  sections[0].append(el('p', { class: 'small muted' },
    '주간·야간·취침의 글자, 여백, 말풍선, 테마는 이 기기에 따로 저장됩니다.'));
  sections.push(el('section', { class: 'settings-group' },
    el('h3', {}, '이 기기의 독서 정보'),
    el('p', { class: 'small muted' }, '도구를 숨겼을 때 표시합니다. 남은 분량은 회차 기준이며 스크롤 보기에서는 화면 수로 추정합니다.'),
    el('div', { class: 'settings-fields' }, personal.map(([key, label]) => {
      const field = makeField([key, label]);
      if ((key === 'awake' && !navigator.wakeLock) || (key === 'battery' && !navigator.getBattery)) {
        field.querySelector('select').disabled = true;
        field.append(el('small', { class: 'muted' }, '이 브라우저에서 지원하지 않음'));
      }
      return field;
    }))));
  const scrollArea = el('div', { class: 'settings-scroll' }, sections);
  const form = el('form', { class: 'settings-form' },
    el('header', {}, title),
    scrollArea,
    el('footer', { class: 'settings-footer' }, el('div', { class: 'actions' },
      save, restore, el('button', { type: 'button', onclick: close }, '닫기'))));
  const panel = el('section', { class: 'settings-panel', role: 'dialog', 'aria-modal': 'true',
    'aria-labelledby': 'settings-title' }, form);
  const frame = el('div', { class: 'settings-viewport' }, panel);
  const overlay = el('div', { class: 'settings-overlay' }, frame);

  function makeField([key, label, options]) {
    const id = 'reading-setting-' + key;
    const heading = el('label', { for: id }, label);
    const note = key === 'vertical_padding' ? el('small', { class: 'muted', id: id + '-help' },
      '1·2페이지 보기에서 값을 줄이면 본문을 더 넣을 수 있습니다.') : null;
    if (options?.min !== undefined) {
      let value;
      const shown = el('span', {});
      const button = el('button', { id, type: 'button', class: 'settings-select',
        'aria-haspopup': 'listbox', 'aria-describedby': note?.id, onclick: () => {
          if (saving || picker) return;
          const scrollTop = scrollArea.scrollTop;
          const back = () => {
            picker.close();
            picker.view.remove();
            picker = null;
            delete panel.dataset.picker;
            form.hidden = false;
            scrollArea.scrollTop = scrollTop;
            panel.setAttribute('aria-labelledby', title.id);
            button.focus({ preventScroll: true });
          };
          picker = wheelView(label, options, value, chosen => {
            write(chosen);
            back();
          }, back);
          picker.back = back;
          form.hidden = true;
          panel.dataset.picker = 'open';
          panel.setAttribute('aria-labelledby', 'reading-wheel-title');
          panel.append(picker.view);
          picker.open();
        },
      }, shown);
      function write(next) {
        value = next ?? null;
        const text = value === null ? '자동' : value + (options.unit ? ' ' + options.unit : '');
        shown.textContent = text;
        button.setAttribute('aria-label', label + ' · ' + text);
      }
      controls.set(key, { read: () => value, write });
      return el('div', { class: 'field' }, heading, button, note);
    }
    const entries = Object.entries(options ?? { true: '켜기', false: '끄기' });
    const select = el('select', { id, class: 'settings-select' },
      entries.map(([value, name]) => el('option', { value }, name)));
    controls.set(key, {
      read: () => options ? select.value : select.value === 'true',
      write: value => { select.value = entries.some(([key]) => key === String(value)) ? String(value) : entries[0][0]; },
    });
    return el('div', { class: 'field' }, heading, select);
  }

  function fill(values, deviceMode, deviceMotion, options = readerOptions(username)) {
    for (const [key, control] of controls) {
      if (deviceKeys.has(key) && !['device', 'motion'].includes(key)) { control.write(Boolean(options[key])); continue; }
      control.write(key === 'device' ? deviceMode : key === 'motion' ? deviceMotion : values[key] ?? defaults[key]);
    }
  }

  function sizePanel() {
    const viewport = window.visualViewport;
    frame.style.setProperty('--settings-top', (viewport?.offsetTop ?? 0) + 'px');
    frame.style.setProperty('--settings-height', (viewport?.height ?? innerHeight) + 'px');
    frame.style.setProperty('--settings-left', (viewport?.offsetLeft ?? 0) + 'px');
    frame.style.setProperty('--settings-width', (viewport?.width ?? innerWidth) + 'px');
  }

  function close() {
    if (closed) return;
    closed = true;
    picker?.close();
    events.abort();
    clearToast(panel);
    overlay.remove();
    background.inert = false;
    document.documentElement.classList.remove('reader-settings-open');
    if (opener.isConnected) opener.focus({ preventScroll: true });
    onClose();
  }

  fill(localAppearance(state.settings, username, profile.value), device, motion);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (saving) return;
    saving = save.disabled = restore.disabled = enable.disabled = true;
    showToast('저장하는 중입니다.', { host: panel });
    const values = { ...state.settings };
    const selected = profile.value;
    const overrides = {};
    const local = {};
    for (const [key, control] of controls) {
      if (deviceKeys.has(key)) local[key] = control.read();
      else if (selected !== 'common' && appearance.includes(key)) overrides[key] = control.read();
      else values[key] = control.read();
    }
    const request = new AbortController();
    const timeout = setTimeout(() => request.abort(), 8000);
    try {
      if (JSON.stringify(values) !== JSON.stringify(state.settings)) {
        state = await api('/settings', { method: 'PUT', body: { settings: values, expected_revision: state.revision },
          signal: request.signal });
      }
      device = local.device;
      motion = local.motion;
      for (const [key] of personal) setDeviceSetting(key, username, local[key] ? 'on' : null);
      setDeviceSetting('profile', username, selected);
      if (selected !== 'common') setDeviceSetting('profile-' + selected, username, JSON.stringify(overrides));
      setDeviceSetting('mode', username, device === 'default' ? null : device);
      setDeviceSetting('motion', username, motion === 'system' ? null : motion);
      close();
      if (background.isConnected) {
        onChange(state);
        showToast('읽기 설정을 저장했습니다.');
      }
    } catch (error) {
      if (closed) return;
      if (error.message === 'settings_conflict') {
        state = error.data;
        fill(localAppearance(state.settings, username, profile.value), device, motion);
        showToast('다른 기기에서 설정을 변경했습니다. 최신 값을 불러왔습니다.', { host: panel });
      } else showToast(error.name === 'AbortError' ? '저장 응답이 지연되고 있습니다. 다시 시도해 주세요.'
        : errorText(error), { error: true, host: panel });
    } finally {
      clearTimeout(timeout);
      saving = save.disabled = restore.disabled = enable.disabled = false;
    }
  }, { signal });

  panel.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      event.preventDefault();
      if (picker) picker.back();
      else close();
    }
    if (event.key !== 'Tab') return;
    const items = [...panel.querySelectorAll('button:not(:disabled),select,[tabindex="0"]')]
      .filter(item => item.getClientRects().length);
    const edge = event.shiftKey ? items[0] : items.at(-1);
    if (document.activeElement === edge || document.activeElement === title && event.shiftKey) {
      event.preventDefault();
      (event.shiftKey ? items.at(-1) : items[0])?.focus();
    }
  }, { signal });
  window.visualViewport?.addEventListener('resize', sizePanel, { signal });
  window.visualViewport?.addEventListener('scroll', sizePanel, { signal });
  addEventListener('resize', sizePanel, { signal });
  document.documentElement.classList.add('reader-settings-open');
  background.inert = true;
  document.body.append(overlay);
  sizePanel();
  title.focus({ preventScroll: true });
  return { close };
}
