export async function turnPage(container, current, target, direction, settings, signal) {
  if (!settings.animation || signal.aborted ||
      (!settings.ignoreReducedMotion && matchMedia('(prefers-reduced-motion: reduce)').matches)) return;

  const spread = current.getBoundingClientRect();
  const host = container.getBoundingClientRect();
  const reverse = direction < 0;
  const double = current.dataset.columns === '2';
  const width = double ? spread.width / 2 : spread.width;
  const leafIndex = double && !reverse ? 1 : 0;
  const turningFrom = spread.left + leafIndex * width;
  const stationaryFrom = spread.left + (1 - leafIndex) * width;
  const overlay = document.createElement('div');
  const useCurl = settings.turn_effect === 'curl';
  overlay.className = 'turn-overlay';
  overlay.dataset.effect = useCurl ? 'curl' : 'flip';
  overlay.dataset.direction = reverse ? 'backward' : 'forward';
  overlay.inert = true;
  overlay.setAttribute('aria-hidden', 'true');
  Object.assign(overlay.style, {
    left: spread.left - host.left + 'px', top: spread.top - host.top + 'px',
    width: spread.width + 'px', height: spread.height + 'px',
  });

  function copyPage(page, slotLeft, box = page.getBoundingClientRect()) {
    const duplicate = page.cloneNode(true);
    duplicate.style.left = box.left - slotLeft + 'px';
    duplicate.style.width = box.width + 'px';
    return duplicate;
  }

  const front = document.createElement('div');
  front.className = 'turn-face turn-face-front';
  front.append(copyPage(current.children[leafIndex], turningFrom));
  let stationary;
  if (double) {
    stationary = document.createElement('div');
    stationary.className = 'turn-stationary';
    stationary.style.left = stationaryFrom - spread.left + 'px';
    stationary.style.width = width + 'px';
    stationary.append(copyPage(current.children[1 - leafIndex], stationaryFrom));
    overlay.append(stationary);
  }

  const leaf = document.createElement('div');
  leaf.className = 'turn-leaf';
  leaf.style.left = turningFrom - spread.left + 'px';
  leaf.style.width = width + 'px';
  leaf.style.transformOrigin = (reverse ? 'right' : 'left') + ' center';
  leaf.append(front);
  overlay.append(leaf);
  const duration = getComputedStyle(container).getPropertyValue('--page-turn-duration').trim();
  const time = /^\d+(?:\.\d+)?(?:ms|s)$/.test(duration)
    ? Math.max(100, Math.min(500, Number.parseFloat(duration) * (duration.endsWith('ms') ? 1 : 1000)))
    : settings.duration;

  let back;
  if (double) {
    back = document.createElement('div');
    back.className = 'turn-face turn-face-back';
    back.hidden = true;
    const slot = current.children[1 - leafIndex].getBoundingClientRect();
    back.append(copyPage(target.children[1 - leafIndex], stationaryFrom, slot));
    leaf.append(back);
  }
  current.replaceWith(target);
  container.append(overlay);

  try {
    // Project the leaf across the spine in 2D. Keep the face selection in JS
    // so Safari never has to decide which side of a 3D layer to composite.
    await new Promise(resolve => {
      let frame;
      let began;
      let flipped = false;
      let timeout;
      function finish() {
        cancelAnimationFrame(frame);
        clearTimeout(timeout);
        signal.removeEventListener('abort', finish);
        resolve();
      }
      function draw(now) {
        began ??= now;
        const progress = Math.min(1, (now - began) / time);
        const eased = .5 - Math.cos(Math.PI * progress) / 2;
        if (double && eased >= .5 && !flipped) {
          flipped = true;
          front.hidden = true;
          back.hidden = false;
          leaf.style.left = stationaryFrom - spread.left + 'px';
          leaf.style.transformOrigin = (reverse ? 'left' : 'right') + ' center';
        }
        const face = flipped ? back : front;
        const fold = double ? Math.abs(1 - eased * 2) : 1 - eased;
        const ridge = Math.sin(Math.PI * eased);
        const skew = useCurl ? (reverse ? 1 : -1) * (flipped ? -1 : 1) * ridge * 12 : 0;
        leaf.style.transform = 'scaleX(' + Math.max(.006, fold) + ') skewY(' + skew + 'deg)';
        face.style.setProperty('--fold-shadow', String(ridge * (useCurl ? .55 : .35)));
        if (stationary && eased > .83) stationary.style.opacity = String((1 - eased) / .17);
        if (progress < 1) frame = requestAnimationFrame(draw);
        else finish();
      }
      signal.addEventListener('abort', finish, { once: true });
      timeout = setTimeout(finish, time + 320);
      frame = requestAnimationFrame(draw);
    });
  } finally {
    overlay.remove();
    if (signal.aborted && target.isConnected) target.replaceWith(current);
  }
}

export function gestures(stage, axisFor, move, signal) {
  let start = null;
  const nativeTouch = 'TouchEvent' in window;
  const selected = () => window.getSelection()?.isCollapsed === false;

  function begin(id, point, target) {
    const axis = selected() ? null : axisFor(target, point);
    start = axis ? { id, x: point.clientX, y: point.clientY, axis, handled: false } : null;
  }

  function direction(point, minimum) {
    if (!start) return 0;
    const dx = point.clientX - start.x;
    const dy = point.clientY - start.y;
    if (start.axis === 'horizontal' && Math.abs(dx) >= minimum && Math.abs(dx) >= Math.abs(dy) * 1.35)
      return dx < 0 ? 1 : -1;
    if (Math.abs(dy) < minimum || Math.abs(dy) < Math.abs(dx) * 1.3) return 0;
    if (start.axis === 'horizontal') return dy > 0 ? 'show' : 'hide';
    if ((start.axis === 'down' || (start.axis === 'up' && scrollY <= 5)) && dy > 0) return 'show';
    if (start.axis === 'up' && dy < 0 || start.axis === 'vertical') return 1;
    return 0;
  }

  function apply(input, event) {
    if (event.cancelable) event.preventDefault();
    if (start.handled) return;
    start.handled = true;
    if (typeof input === 'string') move(input, 'tools');
    else move(input, start.axis);
  }

  function finish(id, point, event) {
    if (start?.id !== id) return;
    if (!selected()) {
      const swipe = direction(point, 42);
      if (swipe || start.handled) apply(swipe, event);
    }
    start = null;
  }

  const isNativeTouch = event => nativeTouch && event.pointerType === 'touch' && event.isTrusted;
  stage.addEventListener('pointerdown', event => {
    if (event.pointerType === 'mouse' || isNativeTouch(event)) return;
    if (!event.isPrimary) { start = null; return; }
    begin(event.pointerId, event, event.target);
  }, { signal });
  stage.addEventListener('pointercancel', event => {
    if (event.pointerId === start?.id && !isNativeTouch(event)) start = null;
  }, { signal });
  stage.addEventListener('pointerup', event => {
    if (event.pointerType !== 'mouse' && !isNativeTouch(event)) finish(event.pointerId, event, event);
  }, { signal });

  if (!nativeTouch) return;
  stage.addEventListener('touchstart', event => {
    if (event.touches.length !== 1) { start = null; return; }
    const touch = event.touches[0];
    begin(touch.identifier, touch, event.target);
  }, { capture: true, passive: true, signal });
  document.addEventListener('touchmove', event => {
    const touch = event.touches[0];
    if (event.touches.length !== 1 || touch.identifier !== start?.id || selected()) return;
    if (start.handled || direction(touch, 4)) {
      if (event.cancelable) event.preventDefault();
    }
    const swipe = direction(touch, 42);
    if (swipe) apply(swipe, event);
  }, { capture: true, passive: false, signal });
  document.addEventListener('touchstart', event => {
    if (event.touches.length > 1 || !stage.contains(event.target)) start = null;
  }, { capture: true, passive: true, signal });
  document.addEventListener('touchcancel', () => { start = null; }, { capture: true, signal });
  document.addEventListener('touchend', event => {
    const touch = Array.from(event.changedTouches).find(item => item.identifier === start?.id);
    if (touch) finish(touch.identifier, touch, event);
  }, { capture: true, passive: false, signal });
}
