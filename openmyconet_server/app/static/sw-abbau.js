// Aufraeumen nach dem Umzug auf www.openmyconet.org (25.12.2026).
// nginx liefert diese Datei nach dem Umschalten auf www.openmyconet.de unter /sw.js aus: Browser holen
// dort das Update des alten Service Workers, dieser hier loescht dessen Speicher und meldet sich ab.
// Kein fetch-Handler: alle Anfragen gehen ans Netz und damit in die Weiterleitung. Offene Seiten werden
// bewusst nicht neu geladen (jemand koennte gerade ein Formular ausfuellen).
self.addEventListener('install', function() { self.skipWaiting(); });

self.addEventListener('activate', function(e) {
  e.waitUntil(
    caches.keys()
      .then(function(namen) { return Promise.all(namen.map(function(n) { return caches.delete(n); })); })
      .then(function() { return self.registration.unregister(); })
  );
});
