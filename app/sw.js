// Tiene in memoria solo i file dell'app, così si apre anche con poca rete. I dati arrivano sempre dal server.
const VERSIONE = "gufi-4";
const FILE = ["./", "index.html", "stile.css", "config.js", "sorveglianza.js", "app.js", "manifest.webmanifest", "icone/icona-192.png", "icone/logo.png", "font/barlow-condensed-600.woff2", "avvisi.html", "avvisi.js", "avvisi.webmanifest"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(VERSIONE).then((c) => c.addAll(FILE)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((k) => Promise.all(k.filter((n) => n !== VERSIONE).map((n) => caches.delete(n)))).then(() => self.clients.claim()),
  );
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  e.respondWith(
    fetch(e.request)
      .then((r) => {
        if (r.ok) {
          const copia = r.clone();
          caches.open(VERSIONE).then((c) => c.put(e.request, copia));
        }
        return r;
      })
      .catch(() => caches.match(e.request, { ignoreSearch: true }).then((r) => r || Response.error())),
  );
});

// Notifiche ai responsabili (pagina avvisi.html)
self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data.json(); } catch { /* messaggio vuoto */ }
  e.waitUntil(self.registration.showNotification(d.titolo || "I Gufi della Notte", { body: d.testo || "", tag: d.chiave, icon: "icone/icona-192.png", lang: "it" }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((c) => {
    const aperta = c.find((f) => f.url.includes("avvisi.html"));
    return aperta ? aperta.focus() : self.clients.openWindow("avvisi.html");
  }));
});
