/* Student Mission 2.0 Service Worker (PWA)
 * Network-first for HTML/static assets; NEVER caches authenticated /api/ calls.
 */
const CACHE_NAME = "sm2-static-v1";
const PRECACHE_URLS = [
  "/",
  "/student",
  "/static/css/styles.css",
  "/static/assets/logo-mark.png",
  "/static/assets/logo-full.png",
  "/static/manifest.webmanifest"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(PRECACHE_URLS).catch(() => {}))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/_vercel/")) return;

  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res.ok && (url.pathname.startsWith("/static/") || ["/", "/student", "/admin", "/privacy", "/terms", "/scholarship", "/verify"].includes(url.pathname))) {
          const clone = res.clone();
          caches.open(CACHE_NAME).then((c) => c.put(req, clone)).catch(() => {});
        }
        return res;
      })
      .catch(() => caches.match(req).then((cached) => cached || caches.match("/student")))
  );
});
