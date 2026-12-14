/* 志愿突击控制台 Service Worker：静态壳缓存（离线也能打开界面壳），接口永远走网络 */
const CACHE = 'volunteer-sniper-v1';
const SHELL = ['/static/style.css', '/static/app.js', '/static/icon-192.png', '/static/icon-512.png', '/static/manifest.webmanifest'];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).catch(() => { }));
  self.skipWaiting();
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
  );
  self.clients.claim();
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname === '/ws') return;
  // 页面与静态资源：网络优先，失败回退缓存
  e.respondWith(
    fetch(req)
      .then((resp) => {
        if (resp && resp.ok && url.pathname !== '/') {
          const clone = resp.clone();
          caches.open(CACHE).then((c) => c.put(req, clone)).catch(() => { });
        }
        return resp;
      })
      .catch(() => caches.match(req).then((m) => m || caches.match('/')))
  );
});
