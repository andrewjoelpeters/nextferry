const CACHE_NAME = 'nextferry-v4';
const SHELL_ASSETS = [
  '/',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener('push', event => {
  const message = event.data?.json();
  if (!message || message.expires * 1000 <= Date.now()) return;
  event.waitUntil((async () => {
    await self.registration.showNotification(message.title, {
      body: message.body, icon: '/static/icons/icon-192.png',
      badge: '/static/icons/icon-192.png', tag: message.tag, data: {trip: message.trip}
    });
    for (const client of await self.clients.matchAll({type: 'window'}))
      client.postMessage({type: 'arrival-alert-sent', trip: message.trip});
  })());
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const trip = event.notification.data?.trip;
  const target = new URL('/', self.location.origin);
  if (/^\d+-\d+-\d{10}$/.test(trip)) target.searchParams.set('trip', trip);
  event.waitUntil((async () => {
    const windows = await clients.matchAll({type: 'window'});
    const existing = windows.find(client => client.url === target.href) || windows[0];
    if (existing) {
      const landed = existing.url === target.href ? existing : await existing.navigate(target.href);
      if (landed) return landed.focus();
    }
    return clients.openWindow(target.href);
  })());
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET' || new URL(event.request.url).pathname === '/live/meta.json') return;
  // Network-first for all requests (real-time data app)
  event.respondWith(
    fetch(event.request)
      .then((response) => {
        // Cache successful GET responses for offline fallback
        if (event.request.method === 'GET' && response.ok) {
          const clone = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
        }
        return response;
      })
      .catch(() => caches.match(event.request))
  );
});
