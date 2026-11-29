(function () {
  'use strict';

  const STORAGE_KEY = 'nextferry_push_alerts';
  function loadAlerts() {
    try { return JSON.parse(localStorage.getItem(STORAGE_KEY)) || {}; }
    catch { return {}; }
  }

  function remember(trip, value) {
    const alerts = loadAlerts();
    if (value) alerts[trip] = value;
    else delete alerts[trip];
    localStorage.setItem(STORAGE_KEY, JSON.stringify(alerts));
  }

  function needsHomeScreen() {
    return (/iPad|iPhone|iPod/.test(navigator.userAgent) ||
      (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)) &&
      !navigator.standalone && !matchMedia('(display-mode: standalone)').matches;
  }

  async function change(action, trip, handle, extra = {}) {
    return fetch('/api/arrival-alert', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action, trip, handle, ...extra})
    });
  }

  async function subscribe(trip, minutes) {
    if (!('PushManager' in window) || !('serviceWorker' in navigator) || !('Notification' in window))
      throw new Error('This browser does not support arrival alerts.');
    if (await Notification.requestPermission() !== 'granted')
      throw new Error('Allow notifications for Next Ferry in your browser settings.');
    const response = await fetch('/live/meta.json', {cache: 'no-store'});
    const meta = response.ok && await response.json();
    if (!meta.push_key) throw new Error('Arrival alerts are temporarily unavailable.');
    const key = Uint8Array.from(atob(meta.push_key.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
    const registration = await navigator.serviceWorker.ready;
    const manager = registration.pushManager;
    let subscription = await manager.getSubscription();
    const previousKey = subscription?.options?.applicationServerKey;
    if (previousKey && new Uint8Array(previousKey).toString() !== key.toString()) {
      await subscription.unsubscribe();
      subscription = null;
    }
    subscription ||= await manager.subscribe({userVisibleOnly: true, applicationServerKey: key});
    const handle = loadAlerts()[trip]?.handle || crypto.randomUUID();
    // Preserve the handle if a response is lost after the server commits the alert.
    remember(trip, {...loadAlerts()[trip], handle});
    const saved = await change('set', trip, handle, {minutes, subscription});
    if (!saved.ok) throw new Error(saved.status === 409 ? 'This sailing is no longer available.' : 'Could not save this alert. Try again.');
    remember(trip, {handle, minutes});
  }

  async function syncAlerts() {
    for (const [trip, alert] of Object.entries(loadAlerts())) {
      if (Number(trip.split('-').pop()) + 86400 < Date.now() / 1000) remember(trip, null);
      else {
        try {
          const response = await change('status', trip, alert.handle);
          if (response.status === 404 && loadAlerts()[trip]?.handle === alert.handle) remember(trip, null);
        } catch { /* Keep saved handles while offline. */ }
      }
    }
    updateBellStates();
  }
  // ——— UI: Alert picker ———

  let openPicker;

  window.openAlertPicker = function (btn) {
    if (openPicker) {
      const sameButton = openPicker.button === btn;
      openPicker.close(false);
      if (sameButton) return;
    }

    const item = btn.closest('.sailing-item');
    const vesselName = item.dataset.vessel;
    const terminal = item.dataset.terminal;
    const departure = item.dataset.departure;

    if (!vesselName || !departure) return;

    const trip = item.dataset.trip;
    const savedAlert = loadAlerts()[trip];
    const current = savedAlert?.minutes ? savedAlert : null;

    const picker = document.createElement('form');
    picker.id = 'arrival-alert-picker';
    picker.setAttribute('role', 'dialog');
    picker.setAttribute('aria-labelledby', 'arrival-alert-title');
    picker.className = 'alert-picker';

    const title = document.createElement('div');
    title.className = 'alert-picker-title';
    title.id = 'arrival-alert-title';
    title.textContent = 'Alert when ' + vesselName + ' is near ' + terminal;
    picker.appendChild(title);

    const form = document.createElement('div');
    form.className = 'alert-picker-form';

    const input = document.createElement('input');
    input.type = 'number';
    input.className = 'alert-picker-input';
    input.min = '1';
    input.max = '60';
    input.required = true;
    input.id = 'arrival-alert-minutes';
    input.value = current ? current.minutes : '10';

    const label = document.createElement('label');
    label.htmlFor = input.id;
    label.className = 'alert-picker-label';
    label.textContent = 'minutes before arrival';

    const setBtn = document.createElement('button');
    setBtn.className = 'alert-picker-set';
    setBtn.textContent = current ? 'Update alert' : 'Set alert';
    setBtn.type = 'submit';
    picker.addEventListener('submit', async (e) => {
      e.preventDefault();
      const min = input.valueAsNumber;
      setBtn.disabled = true;
      try {
        await subscribe(trip, min);
        close();
        updateBellStates();
        showToast('Alert set for ' + terminal);
      } catch (err) {
        showToast(err.message || 'Could not save this alert. Try again.');
      } finally {
        setBtn.disabled = false;
      }
    });

    form.appendChild(input);
    form.appendChild(label);
    if (needsHomeScreen()) {
      const help = document.createElement('p');
      help.textContent = 'In Safari, tap Share, then Add to Home Screen. Open Next Ferry from its icon and set this alert again.';
      picker.appendChild(help);
    } else {
      picker.append(form, setBtn);
    }

    // Cancel / remove alert option
    if (current) {
      const cancelBtn = document.createElement('button');
      cancelBtn.className = 'alert-picker-cancel';
      cancelBtn.textContent = 'Remove alert';
      cancelBtn.type = 'button';
      cancelBtn.addEventListener('click', async () => {
        try {
          if (!(await change('remove', trip, current.handle)).ok) throw new Error();
        } catch {
          showToast('Could not remove this alert. Try again.');
          return;
        }
        remember(trip, null);
        close();
        updateBellStates();
        showToast('Alert removed');
      });
      picker.appendChild(cancelBtn);
    }

    const dismissBtn = document.createElement('button');
    dismissBtn.type = 'button';
    dismissBtn.className = 'alert-picker-dismiss';
    dismissBtn.textContent = 'Close';
    dismissBtn.addEventListener('click', () => close());
    picker.appendChild(dismissBtn);

    // Append to body with fixed positioning so overflow:hidden on parent cards
    // doesn't clip the picker on mobile.
    const listeners = new AbortController();
    const options = {signal: listeners.signal};
    function close(restoreFocus = true) {
      listeners.abort();
      picker.remove();
      btn.setAttribute('aria-expanded', 'false');
      btn.removeAttribute('aria-controls');
      if (openPicker?.button === btn) openPicker = null;
      if (restoreFocus && !openPicker) btn.focus({preventScroll: true});
    }

    function position() {
      const rect = btn.getBoundingClientRect();
      const {width, height} = picker.getBoundingClientRect();
      const below = rect.bottom + 4;
      const top = below + height <= window.innerHeight - 8 ? below : rect.top - height - 4;
      picker.style.left = Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8)) + 'px';
      picker.style.top = Math.max(8, Math.min(top, window.innerHeight - height - 8)) + 'px';
    }

    openPicker = {button: btn, close};
    btn.setAttribute('aria-expanded', 'true');
    btn.setAttribute('aria-controls', picker.id);
    picker.style.position = 'fixed';
    picker.style.maxHeight = 'calc(100dvh - 16px)';
    picker.style.overflowY = 'auto';
    document.body.appendChild(picker);
    position();
    if (needsHomeScreen()) dismissBtn.focus({preventScroll: true});
    else setBtn.focus({preventScroll: true});

    window.addEventListener('resize', position, options);
    window.addEventListener('scroll', position, {...options, capture: true});
    document.addEventListener('pointerdown', e => {
      if (!picker.contains(e.target) && !btn.contains(e.target)) close(false);
    }, options);
    picker.addEventListener('keydown', e => {
      if (e.key === 'Escape') {
        e.preventDefault();
        close();
      }
    });
    document.addEventListener('focusin', e => {
      if (!picker.contains(e.target) && !btn.contains(e.target)) close(false);
    }, options);
    // The board replaces the trigger on refresh; keep the open form and its draft.
    const reconnectTrigger = () => {
      if (btn.isConnected) return;
      const replacement = Array.from(document.querySelectorAll('.sailing-item[open]')).find(row =>
        row.dataset.vessel === vesselName && row.dataset.departure === departure && row.dataset.terminal === terminal
      )?.querySelector('.alert-btn:not(.report-btn)');
      if (!replacement) return close(false);
      btn = replacement;
      openPicker.button = btn;
      btn.setAttribute('aria-expanded', 'true');
      btn.setAttribute('aria-controls', picker.id);
      position();
    };
    document.addEventListener('htmx:afterSwap', reconnectTrigger, options);
    document.addEventListener('nextferry:rows-updated', reconnectTrigger, options);
  };

  // ——— UI: Update bell states ———

  function updateBellStates() {
    const alerts = loadAlerts();
    document.querySelectorAll('.sailing-item').forEach((item) => {
      const vessel = item.dataset.vessel;
      const departure = item.dataset.departure;
      const btn = item.querySelector('.alert-btn:not(.report-btn)');
      if (!btn || !vessel || !departure) return;

      const hasAlert = Boolean(alerts[item.dataset.trip]?.minutes);
      btn.classList.toggle('alert-active', hasAlert);
      const label = hasAlert ? 'Edit arrival alert' : 'Set arrival alert';
      btn.querySelector('.alert-btn-label').textContent = label;
      btn.title = label;
      btn.setAttribute('aria-haspopup', 'dialog');
      btn.setAttribute('aria-expanded', String(openPicker?.button === btn));
    });
  }

  // ——— Toast ———

  function showToast(message) {
    let toast = document.querySelector('.alert-toast');
    if (!toast) {
      toast = document.createElement('div');
      toast.className = 'alert-toast';
      toast.setAttribute('role', 'status');
      document.body.appendChild(toast);
    }
    toast.textContent = message;
    toast.classList.add('visible');
    setTimeout(() => toast.classList.remove('visible'), 2500);
  }

  // ——— Init ———

  // Re-apply bell states whenever HTMX swaps in new sailing content
  document.addEventListener('htmx:afterSwap', function (e) {
    if (
      e.detail.target.id === 'sailings-content' ||
      e.detail.target.id === 'tab-content'
    ) {
      updateBellStates();
    }
  });

  document.addEventListener('nextferry:rows-updated', updateBellStates);

  navigator.serviceWorker?.addEventListener('message', event => {
    if (event.data?.type === 'arrival-alert-sent') syncAlerts();
  });
  window.addEventListener('pageshow', syncAlerts);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) syncAlerts();
  });
  if (localStorage.getItem('ferry_alerts')) {
    try {
      if (JSON.parse(localStorage.getItem('ferry_alerts'))?.some?.(a => !a.notified))
        showToast('Set your saved alerts again to receive them with the app closed.');
    } catch { /* Ignore malformed legacy settings. */ }
    localStorage.removeItem('ferry_alerts');
  }
  updateBellStates();
})();
