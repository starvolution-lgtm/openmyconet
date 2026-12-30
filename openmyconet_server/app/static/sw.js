// OpenMycoNet Service Worker — Offline-Fähigkeit
const CACHE = 'openmyconet-v41';

// Nach wie vielen ms ein haengender Netzwerk-Request abgebrochen wird. Ohne
// dieses Limit blockiert ein "cache first, dann fetch" bei schlechtem Mobilfunk
// bis zum Browser-Netzwerk-Timeout (~2 min) -- die Navigation bleibt so lange
// auf einer weissen Seite stehen.
const NETZ_TIMEOUT_MS = 6000;

function fetchMitTimeout(request) {
  return new Promise(function(resolve, reject) {
    var abbruch = setTimeout(function() { reject(new Error('timeout')); }, NETZ_TIMEOUT_MS);
    fetch(request).then(function(r) { clearTimeout(abbruch); resolve(r); },
                        function(e) { clearTimeout(abbruch); reject(e); });
  });
}

const PRECACHE = [
  '/',
  '/impressum.html',
  '/datenschutz.html',
  '/favicon.svg',
  '/apple-touch-icon.svg',
  '/manifest.json'
];

// Installation — Seiten im Cache speichern
self.addEventListener('install', function(e) {
  e.waitUntil(
    caches.open(CACHE).then(function(cache) {
      return cache.addAll(PRECACHE);
    })
  );
  self.skipWaiting();
});

// Aktivierung — alten Cache löschen
self.addEventListener('activate', function(e) {
  e.waitUntil(
    caches.keys().then(function(keys) {
      return Promise.all(
        keys.filter(function(k) { return k !== CACHE; })
            .map(function(k) { return caches.delete(k); })
      );
    })
  );
  self.clients.claim();
});

// Fetch — HTML-Navigationen network-first, Assets cache-first
self.addEventListener('fetch', function(e) {
  // Nur GET-Anfragen cachen
  if (e.request.method !== 'GET') return;
  // Admin- und Nutzer-Dashboard-Bereiche NIE cachen -- beides ist authenti-
  // fizierter, dynamischer Inhalt (kein Teil der "Offline-Fähigkeit fürs
  // Marketing-Frontend", fuer die dieser Service Worker gedacht ist). Ohne
  // diesen Ausschluss liefert "Cache first" nach einer Post-Redirect-Get-
  // Speicherung (z.B. Suchbegriff bearbeiten) die alte, gecachte Seite aus --
  // die Datenbank-Aenderung ist korrekt gespeichert, wirkt fuer den Admin
  // aber wie ein stillschweigend fehlgeschlagenes Speichern.
  var reqPath = new URL(e.request.url).pathname;
  if (reqPath === '/admin' || reqPath.indexOf('/admin/') === 0) return;
  if (reqPath === '/dashboard' || reqPath.indexOf('/dashboard/') === 0) return;
  // Server-MCC: Kontakte (Namen, E-Mail-Adressen) und interne Statusdateien -- nie
  // im Browser-Cache ablegen (v32: mit dem Versionswechsel fliegen auch schon
  // gecachte /mcc-Seiten raus).
  if (reqPath === '/mcc' || reqPath.indexOf('/mcc/') === 0) return;
  if (reqPath === '/login' || reqPath.indexOf('/login/') === 0 || reqPath === '/logout') return;
  // Fachlicher Austausch und Themenraeume samt Dateien (v39): vertrauliche Inhalte duerfen
  // nach dem Abmelden nicht auf dem Geraet liegen bleiben. Mit dem Versionswechsel werden
  // auch schon gespeicherte Kopien geloescht. '/themen' deckt '/themen-folgen-beenden/' mit ab.
  if (reqPath === '/austausch' || reqPath.indexOf('/austausch/') === 0) return;
  if (reqPath.indexOf('/themen') === 0) return;
  // Persoenliche Links aus Mails: der Zugangscode steht in der Adresse.
  if (/^\/(confirm|abmelden|newsletter)\//.test(reqPath)) return;
  // Foerderer-Formulare (Antrag/Kooperation) sind dynamische, teils mehrsprachig
  // per Query gesteuerte Seiten mit POST-Redirect-GET -- nie aus dem Cache, immer
  // frisch ans Netzwerk (analog /admin, /dashboard).
  if (reqPath.indexOf('/foerderer/') === 0) return;
  // Finanzen & Transparenz (v36): ein zurueckgezogener Stand darf aus keinem Speicher
  // weiter erscheinen -- Seite, feste Adressen, PDF und JSON immer direkt ans Netzwerk.
  if (reqPath.indexOf('/finanzen-und-transparenz') === 0) return;
  // Presse & Medien (v37): zurueckgenommene Mitteilungen und Bilder duerfen aus keinem
  // Speicher weiter erscheinen -- Seiten, PDF und Bilddateien immer direkt ans Netzwerk.
  if (reqPath === '/presse' || reqPath.indexOf('/presse/') === 0) return;
  // Musikvideos (v41): grosse Dateien, der Browser holt sie in Teilstuecken -- nie zwischenspeichern.
  if (/\.mp4$/.test(reqPath)) return;
  // /index.html ist nur noch ein 301-Redirect auf '/' -- ein Service Worker darf bei
  // Navigationsanfragen keine bereits umgeleitete Response ausliefern (Browser wirft
  // sonst net::ERR_FAILED), daher hier unangetastet ans Netzwerk durchreichen.
  if (new URL(e.request.url).pathname === '/index.html') return;

  var istNavigation = e.request.mode === 'navigate';

  // HTML-Navigationen: network-first. "Cache first" liefert wiederkehrenden
  // Besuchern sonst beliebig alte SSR-Seiten aus (geaenderte Texte, neue News,
  // aktualisierte Uebersetzungen erscheinen erst, wenn der Cache-Key hoch-
  // gezaehlt wird). Also immer erst frisch ans Netz, den Cache nur als Offline-
  // Fallback nutzen. Statische Assets bleiben cache-first (siehe unten).
  if (istNavigation) {
    e.respondWith(
      fetchMitTimeout(e.request).then(function(response) {
        // Erfolgreiche, nicht bereits umgeleitete Antworten fuer den Offline-
        // Fall nachcachen. Eine redirected Response darf der SW bei einer
        // Navigation nicht ausliefern (net::ERR_FAILED) -- also gar nicht erst
        // ablegen.
        if (response && response.status === 200 && !response.redirected) {
          var clone = response.clone();
          caches.open(CACHE).then(function(cache) { cache.put(e.request, clone); });
        }
        return response;
      }).catch(function() {
        // Netzwerk weg oder Timeout: exakte Seite aus dem Cache, sonst die
        // Startseite als Offline-Fallback.
        return caches.match(e.request).then(function(cached) {
          return cached || caches.match('/');
        });
      })
    );
    return;
  }

  // Assets: cache first, dann Netzwerk
  e.respondWith(
    caches.match(e.request).then(function(cached) {
      if (cached) return cached;
      return fetchMitTimeout(e.request).then(function(response) {
        // Nur erfolgreiche Antworten cachen
        if (!response || response.status !== 200) return response;
        var clone = response.clone();
        caches.open(CACHE).then(function(cache) {
          cache.put(e.request, clone);
        });
        return response;
      }).catch(function() {
        // Netzwerk weg oder Timeout: Fehler durchreichen (der Browser zeigt
        // dann seine normale Fehlerseite statt minutenlang zu haengen).
        return Response.error();
      });
    })
  );
});
