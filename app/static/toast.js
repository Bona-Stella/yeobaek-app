const toast = document.querySelector('#app-status');
let timer;

export function clearToast(host) {
  if (host && toast.parentElement !== host) return;
  clearTimeout(timer);
  toast.hidden = true;
  toast.textContent = '';
  if (toast.parentElement !== document.body) document.body.append(toast);
}

export function showToast(message, { error = false, host = document.body } = {}) {
  clearTimeout(timer);
  if (toast.parentElement !== host) host.append(toast);
  toast.hidden = false;
  toast.textContent = message;
  timer = setTimeout(clearToast, error ? 4500 : 2800);
}
