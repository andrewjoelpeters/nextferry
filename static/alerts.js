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

  const busy = new Set();
  const waiting = 'Waiting for a live arrival estimate.';
  const unavailable = 'Reminders are temporarily unavailable. Check your connection and try again.';
  const requestError = 'Could not confirm the reminder. Reopen it to check or remove it.';

  async function change(action, trip, handle, extra = {}) {
    return fetch('/api/arrival-alert', {
      method: 'POST', signal: AbortSignal.timeout(12000), headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action, trip, handle, ...extra})
    });
  }

  async function prepare(trip) {
    if (!('PushManager' in window) || !('serviceWorker' in navigator) || !('Notification' in window))
      throw new Error('Open this page in a browser that supports push notifications.');
    const response = await fetch('/live/meta.json', {cache: 'no-store', signal: AbortSignal.timeout(10000)});
    if (!response.ok) throw new Error(unavailable);
    const meta = await response.json();
    const now = window.NEXTFERRY_REPLAY_NOW ?? Date.now() / 1000;
    if (!meta.push_key || now - Date.parse(meta.generated_at) / 1000 > 900) throw new Error(unavailable);
    const sailing = meta.alert_trips[trip];
    if (!sailing || ['ended', 'docked'].includes(sailing.state)) throw new Error('This arrival has ended.');
    const key = Uint8Array.from(atob(meta.push_key.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
    let timer;
    try {
      const registration = await Promise.race([navigator.serviceWorker.ready, new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error(unavailable)), 8000);
      })]);
      return {key, registration};
    } finally { clearTimeout(timer); }
  }

  async function subscribe(trip, minutes, label, {registration, key}) {
    const permission = await Notification.requestPermission();
    if (permission !== 'granted') {
      throw new Error(permission === 'denied'
        ? 'Notifications are blocked. Allow notifications for Next Ferry in device or browser settings, then try again.'
        : 'Permission was dismissed. Choose Save reminder to try again.');
    }
    const manager = registration.pushManager;
    let subscription = await manager.getSubscription();
    const previousKey = subscription?.options?.applicationServerKey;
    if (previousKey && new Uint8Array(previousKey).toString() !== key.toString()) {
      await subscription.unsubscribe();
      subscription = null;
    }
    subscription ||= await manager.subscribe({userVisibleOnly: true, applicationServerKey: key});
    const handle = loadAlerts()[trip]?.handle || crypto.randomUUID();
    remember(trip, {handle, minutes, label, pending: true});
    const saved = await change('set', trip, handle, {minutes, subscription});
    if (!saved.ok) throw new Error(saved.status === 409 ? 'This arrival has ended.' : requestError);
    remember(trip, {handle, minutes, label});
  }

  async function syncAlerts() {
    for (const [trip, alert] of Object.entries(loadAlerts())) {
      if (busy.has(trip)) continue;
      const now = window.NEXTFERRY_REPLAY_NOW ?? Date.now() / 1000;
      if (Number(trip.split('-').pop()) + 86400 < now) { remember(trip, null); continue; }
      try {
        const response = await change('status', trip, alert.handle);
        const saved = response.ok ? await response.json() : null;
        if (busy.has(trip) || JSON.stringify(loadAlerts()[trip]) !== JSON.stringify(alert)) continue;
        if (response.status === 404) remember(trip, null);
        else if (saved?.minutes) remember(trip, {handle: alert.handle, label: alert.label, minutes: saved.minutes});
      } catch { /* Keep the handle available for cancellation while offline. */ }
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
    const current = savedAlert;
    const ended = ['ended', 'docked'].includes(item.dataset.alertState);
    const tripLabel = item.dataset.tripLabel || terminal;

    const picker = document.createElement('form');
    picker.id = 'arrival-alert-picker';
    picker.setAttribute('role', 'dialog');
    picker.setAttribute('aria-labelledby', 'arrival-alert-title');
    picker.className = 'alert-picker';

    const title = document.createElement('div');
    title.className = 'alert-picker-title';
    title.id = 'arrival-alert-title';
    title.textContent = ended ? 'Arrival reminder' : 'Remind me before ' + vesselName + ' docks at ' + terminal;
    picker.appendChild(title);

    const context = document.createElement('p');
    context.textContent = tripLabel;
    picker.appendChild(context);
    const feedback = document.createElement('p');
    feedback.setAttribute('role', 'status');
    const initialMessage = ended ? 'This arrival has ended.' : item.dataset.alertState === 'waiting' ? waiting : '';
    feedback.textContent = initialMessage;
    const form = document.createElement('div');
    form.className = 'alert-picker-form';

    const input = document.createElement('input');
    input.type = 'number';
    input.className = 'alert-picker-input';
    input.min = '1';
    input.max = '60';
    input.required = true;
    input.id = 'arrival-alert-minutes';
    input.value = current?.minutes || '10';

    const label = document.createElement('label');
    label.htmlFor = input.id;
    label.className = 'alert-picker-label';
    label.textContent = 'minutes before docking';

    const setBtn = document.createElement('button');
    setBtn.className = 'alert-picker-set';
    const saveLabel = current ? 'Update reminder' : 'Save reminder';
    setBtn.textContent = saveLabel;
    setBtn.type = 'submit';
    let ready;
    async function preflight() {
      setBtn.disabled = true;
      feedback.textContent = 'Checking reminder availability…';
      try {
        ready = await prepare(trip);
        feedback.textContent = initialMessage;
        setBtn.textContent = saveLabel;
      } catch (err) {
        feedback.textContent = err instanceof TypeError || err instanceof DOMException ? unavailable : err.message;
        setBtn.textContent = 'Retry connection';
      } finally { setBtn.disabled = false; position(); }
    }
    picker.addEventListener('submit', async e => {
      e.preventDefault();
      if (!ready) return preflight();
      if (busy.has(trip)) return;
      busy.add(trip);
      setBtn.disabled = true;
      try {
        await subscribe(trip, input.valueAsNumber, tripLabel, ready);
        close();
        showToast('Reminder saved · ' + tripLabel);
      } catch (err) {
        feedback.textContent = err instanceof DOMException || err instanceof TypeError
          ? loadAlerts()[trip]?.pending ? requestError : 'Could not enable notifications. Check your notification settings and connection, then try again.'
          : err.message;
      } finally {
        busy.delete(trip);
        setBtn.disabled = false;
        cancelBtn.hidden = !loadAlerts()[trip];
        updateBellStates();
        syncAlerts();
      }
    });

    form.append(input, label);
    if (needsHomeScreen() && !ended) {
      const help = document.createElement('p');
      help.textContent = 'In Safari, tap Share, then Add to Home Screen. Open Next Ferry from its icon to finish setting your reminder.';
      picker.appendChild(help);
      localStorage.setItem('nextferry_reminder_draft', trip);
      document.querySelector('link[rel="manifest"]').href = '/api/reminder-manifest?trip=' + encodeURIComponent(trip);
      const link = document.createElement('a');
      link.href = '/?trip=' + encodeURIComponent(trip);
      link.textContent = 'Link to this sailing';
      picker.appendChild(link);
    } else if (!ended) {
      picker.append(form, setBtn);
    }
    picker.appendChild(feedback);
    // Cancel / remove alert option
    const cancelBtn = document.createElement('button');
    cancelBtn.className = 'alert-picker-cancel';
    cancelBtn.hidden = !current;
    cancelBtn.textContent = 'Remove reminder';
    cancelBtn.type = 'button';
    cancelBtn.addEventListener('click', async () => {
      const saved = loadAlerts()[trip];
      if (!saved || busy.has(trip)) return;
      busy.add(trip);
      try {
        if (!(await change('remove', trip, saved.handle)).ok) throw new Error();
      } catch {
        feedback.textContent = 'Could not confirm removal. Check your connection and try again.';
        return;
      } finally { busy.delete(trip); }
      remember(trip, null);
      close();
      updateBellStates();
      showToast('Reminder removed');
    });
    picker.appendChild(cancelBtn);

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
    if (needsHomeScreen() || ended) dismissBtn.focus({preventScroll: true});
    else {
      input.focus({preventScroll: true});
      preflight();
    }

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
      const replacement = Array.from(document.querySelectorAll('.sailing-item')).find(row =>
        row.dataset.vessel === vesselName && row.dataset.departure === departure && row.dataset.terminal === terminal
      )?.querySelector('.alert-btn:not(.report-btn)');
      if (!replacement || replacement.closest('.sailing-item').dataset.alertState !== item.dataset.alertState) return close(false);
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
    updateReminderList(alerts);
    document.querySelectorAll('.sailing-item').forEach((item) => {
      const vessel = item.dataset.vessel;
      const departure = item.dataset.departure;
      const btn = item.querySelector('.alert-btn:not(.report-btn)');
      if (!btn || !vessel || !departure) return;

      const saved = alerts[item.dataset.trip];
      const ended = ['docked', 'ended'].includes(item.dataset.alertState);
      btn.hidden = ended && !saved;
      btn.classList.toggle('alert-active', Boolean(saved));
      const label = !saved ? 'Remind me' : ended ? 'Reminder ended · manage' : saved.pending || !saved.minutes ? 'Check reminder'
        : 'Reminder on · ' + saved.minutes + ' min before docking';
      btn.querySelector('.alert-btn-label').textContent = label;
      btn.title = label;
      btn.setAttribute('aria-haspopup', 'dialog');
      btn.setAttribute('aria-expanded', String(openPicker?.button === btn));
    });
  }

  function updateReminderList(alerts) {
    let list = document.querySelector('.reminder-list');
    if (!Object.keys(alerts).length) { list?.remove(); return; }
    if (!list) {
      list = document.createElement('details');
      list.className = 'reminder-list';
      list.innerHTML = '<summary></summary><ul></ul><p role="status"></p>';
      document.querySelector('#tab-content')?.before(list);
    }
    const entries = Object.entries(alerts);
    list.querySelector('summary').textContent = 'My reminders (' + entries.length + ')';
    const ul = list.querySelector('ul');
    const snapshot = JSON.stringify(alerts);
    if (ul.dataset.snapshot === snapshot) return;
    ul.dataset.snapshot = snapshot;
    ul.replaceChildren();
    for (const [trip, saved] of entries) {
      const li = document.createElement('li');
      const link = document.createElement('a');
      link.href = '/?trip=' + encodeURIComponent(trip);
      const row = document.querySelector('.sailing-item[data-trip="' + CSS.escape(trip) + '"]');
      link.textContent = saved.label || row?.dataset.tripLabel || 'View sailing';
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.textContent = 'Remove';
      remove.setAttribute('aria-label', 'Remove reminder for ' + link.textContent);
      remove.onclick = async () => {
        if (busy.has(trip)) return;
        busy.add(trip);
        remove.disabled = true;
        try {
          if (!(await change('remove', trip, saved.handle)).ok) throw new Error();
          remember(trip, null);
          updateBellStates();
          showToast('Reminder removed');
        } catch {
          list.querySelector('[role="status"]').textContent = 'Could not confirm removal. Check your connection and try again.';
        } finally { busy.delete(trip); remove.disabled = false; }
      };
      li.append(link, saved.pending || !saved.minutes ? ' · Check status' : ' · ' + saved.minutes + ' min before docking', remove);
      ul.appendChild(li);
    }
  }

  function landOnTrip() {
    const params = new URLSearchParams(location.search);
    const draft = !needsHomeScreen() && (params.get('reminder') || localStorage.getItem('nextferry_reminder_draft'));
    const trip = params.get('trip') || draft;
    const board = document.querySelector('#sailings-content .route-section');
    if (!trip || !board || !/^\d+-\d+-\d{10}$/.test(trip)) return;
    const card = document.querySelector('.terminal-card[data-origin="' + trip.split('-')[0] + '"]');
    if (!card) return;
    if (card.classList.contains('direction-hidden'))
      card.closest('.route-section').querySelector('.reverse-direction[data-origin="' + card.dataset.origin + '"]')?.click();
    const row = card.querySelector('[data-trip="' + trip + '"]');
    if (row) {
      row.open = true;
      row.querySelector('summary').focus({preventScroll: true});
      row.scrollIntoView({block: 'center'});
      if (draft === trip) row.querySelector('.alert-btn:not(.report-btn):not([hidden])')?.click();
    } else {
      const status = document.createElement('p');
      status.setAttribute('role', 'status');
      status.textContent = 'This sailing has left the live board. Upcoming sailings are shown below.';
      card.prepend(status);
      card.scrollIntoView({block: 'start'});
    }
    if (draft === trip) localStorage.removeItem('nextferry_reminder_draft');
    params.delete('trip');
    params.delete('reminder');
    history.replaceState(null, '', location.pathname + (params.size ? '?' + params : ''));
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
      landOnTrip();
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
  window.addEventListener('online', syncAlerts);
  window.addEventListener('storage', e => { if (e.key === STORAGE_KEY) updateBellStates(); });
  updateBellStates();
  landOnTrip();
})();
