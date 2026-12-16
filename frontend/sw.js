// AgriGuardian service worker: Web Push notifications only (docs/drone/PRODUCT_SPEC.md §E.8).
// It deliberately has no fetch handler and caches nothing (no offline data, no map tile caching).
'use strict';

// Bumped with each frontend release so browsers install the updated worker (no caches are kept).
const SW_VERSION = '2026-12-17-upload';

const ROUTE = /^\/?#[A-Za-z0-9/_-]{0,200}$/;

/** Only in-app hash routes are opened; anything else falls back to the app root. */
function targetUrl(value) {
  const scope = self.registration.scope;
  if (typeof value !== 'string' || !ROUTE.test(value)) return scope;
  return new URL(value.replace(/^\//, ''), scope).href;
}

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

self.addEventListener('push', event => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = {}; }
  const title = typeof data.title === 'string' && data.title.trim() ? data.title.slice(0, 120) : 'AgriGuardian';
  const body = typeof data.body === 'string' ? data.body.slice(0, 300) : '';
  const url = targetUrl(data.url);
  event.waitUntil(self.registration.showNotification(title, { body, data: { url }, tag: url }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = targetUrl(event.notification.data && event.notification.data.url ? new URL(event.notification.data.url).hash : null);
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const client of windows) {
      if (client.url.startsWith(self.registration.scope) && 'focus' in client) {
        await client.focus();
        if ('navigate' in client) await client.navigate(url);
        return;
      }
    }
    await self.clients.openWindow(url);
  })());
});
