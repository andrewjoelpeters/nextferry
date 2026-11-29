/**
 * Ferry Arrival Alerts — V1
 *
 * Lets the user set a notification for when the vessel assigned to their
 * sailing is X minutes away from docking at the departure terminal.
 *
 * Data flow:
 *   1. User clicks bell on a sailing → picks "notify me N min before arrival"
 *   2. Alert stored in localStorage keyed by vessel+departure
 *   3. Polling loop fetches /ferry-data every 30s
 *   4. When vessel.ArrivingTerminalName matches the departure terminal
 *      and vessel ETA − now ≤ threshold → fire browser notification
 */

(function () {
  'use strict';

  const STORAGE_KEY = 'ferry_alerts';
  const POLL_INTERVAL_MS = 30000;

  let pollTimer = null;

  // ——— Storage helpers ———

  function loadAlerts() {
    try {
      return JSON.parse(localStorage.getItem(STORAGE_KEY)) || [];
    } catch {
      return [];
    }
  }

  function saveAlerts(alerts) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(alerts));
  }

  function alertKey(vesselName, departure) {
    return vesselName + '|' + departure;
  }

  function findAlert(vesselName, departure) {
    return loadAlerts().find(
      (a) => a.vesselName === vesselName && a.departure === departure
    );
  }

  function addAlert(vesselName, terminal, departure, minutes) {
    let alerts = loadAlerts();
    // Remove existing for same sailing
    alerts = alerts.filter(
      (a) => !(a.vesselName === vesselName && a.departure === departure)
    );
    alerts.push({ vesselName, terminal, departure, minutes, notified: false });
    saveAlerts(alerts);
    ensurePolling();
  }

  function removeAlert(vesselName, departure) {
    let alerts = loadAlerts();
    alerts = alerts.filter(
      (a) => !(a.vesselName === vesselName && a.departure === departure)
    );
    saveAlerts(alerts);
    if (alerts.length === 0) stopPolling();
  }

  function markNotified(vesselName, departure) {
    let alerts = loadAlerts();
    const alert = alerts.find(
      (a) => a.vesselName === vesselName && a.departure === departure
    );
    if (alert) alert.notified = true;
    saveAlerts(alerts);
  }

  // ——— Notification permission ———

  async function requestPermission() {
    if (!('Notification' in window)) return false;
    if (Notification.permission === 'granted') return true;
    if (Notification.permission === 'denied') return false;
    try {
      return await Notification.requestPermission() === 'granted';
    } catch {
      return false;
    }
  }

  function sendNotification(title, body) {
    if ('serviceWorker' in navigator && navigator.serviceWorker.controller) {
      navigator.serviceWorker.controller.postMessage({
        type: 'FERRY_ALERT',
        title,
        body,
      });
    } else if (Notification.permission === 'granted') {
      new Notification(title, { body, icon: '/static/icons/icon-192.png' });
    }
  }

  // ——— Polling ———

  function ensurePolling() {
    if (pollTimer) return;
    pollTimer = setInterval(checkAlerts, POLL_INTERVAL_MS);
    // Also check immediately
    checkAlerts();
  }

  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  async function checkAlerts() {
    const alerts = loadAlerts().filter((a) => !a.notified);
    if (alerts.length === 0) {
      stopPolling();
      return;
    }

    let vessels;
    try {
      const resp = await fetch('/ferry-data');
      vessels = await resp.json();
      if (!Array.isArray(vessels)) return;
    } catch {
      return;
    }

    const now = window.NEXTFERRY_REPLAY_NOW !== undefined ? new Date(window.NEXTFERRY_REPLAY_NOW * 1000) : new Date();

    for (const alert of alerts) {
      // Clean up alerts for sailings that have already departed
      const scheduledDep = new Date(alert.departure);
      if (now - scheduledDep > 30 * 60 * 1000) {
        // More than 30 min past scheduled departure — auto-remove
        removeAlert(alert.vesselName, alert.departure);
        continue;
      }

      // Find the matching vessel
      const vessel = vessels.find(
        (v) => v.VesselName === alert.vesselName && v.InService
      );
      if (!vessel) continue;

      // Check if vessel is heading TO the user's departure terminal
      if (vessel.ArrivingTerminalName !== alert.terminal) continue;

      // Parse ETA
      if (!vessel.Eta) continue;
      const eta = parseMsDate(vessel.Eta);
      if (!eta) continue;

      const minutesAway = (eta - now) / 60000;

      if (minutesAway <= alert.minutes && minutesAway > -5) {
        const rounded = Math.max(0, Math.round(minutesAway));
        sendNotification(
          alert.vesselName + ' approaching!',
          rounded === 0
            ? alert.vesselName + ' is arriving at ' + alert.terminal + ' now!'
            : alert.vesselName +
              ' is about ' +
              rounded +
              ' min from ' +
              alert.terminal
        );
        markNotified(alert.vesselName, alert.departure);
        updateBellStates();
      }
    }
  }

  // Parse WSDOT /Date(...)/ format or ISO string
  function parseMsDate(val) {
    if (!val) return null;
    if (typeof val === 'string') {
      const m = val.match(/\/Date\((-?\d+)([+-]\d{4})?\)\//);
      if (m) return new Date(parseInt(m[1], 10));
      const d = new Date(val);
      return isNaN(d) ? null : d;
    }
    return null;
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

    const current = findAlert(vesselName, departure);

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
      const granted = await requestPermission();
      if (!picker.isConnected) return;
      if (!granted) {
        showToast('Notification' in window
          ? 'Allow notifications for this site in your browser settings.'
          : 'Arrival alerts require a browser that supports notifications.');
        close();
        return;
      }
      addAlert(vesselName, terminal, departure, min);
      close();
      updateBellStates();
      showToast('Alert set: ' + vesselName + ' ' + min + 'min from dock');
    });

    form.appendChild(input);
    form.appendChild(label);
    picker.appendChild(form);
    picker.appendChild(setBtn);

    // Cancel / remove alert option
    if (current) {
      const cancelBtn = document.createElement('button');
      cancelBtn.className = 'alert-picker-cancel';
      cancelBtn.textContent = 'Remove alert';
      cancelBtn.type = 'button';
      cancelBtn.addEventListener('click', () => {
        removeAlert(vesselName, departure);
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
      openPicker = null;
      if (restoreFocus) btn.focus({preventScroll: true});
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
    input.focus({preventScroll: true});
    input.select();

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

      const hasAlert = alerts.some(
        (a) =>
          a.vesselName === vessel && a.departure === departure && !a.notified
      );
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

  // Kick off polling if there are existing alerts
  if (loadAlerts().filter((a) => !a.notified).length > 0) {
    ensurePolling();
  }

  // Initial bell state update
  updateBellStates();
})();
