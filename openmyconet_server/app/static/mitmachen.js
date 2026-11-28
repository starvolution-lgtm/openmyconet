/* Formulare der Seite „Mitmachen“ (Website-Neuordnung, Etappe 4, 28.11.2026).
 * Gleiche Schnittstellen wie die bisherige Startseite:
 *  - Anmeldung als Mycelist   -> POST /api/register  (name, email, newsletter, lang, gruppe)
 *  - Messstations-Bewerbung   -> POST /api/bewerbung (name, email, profession, node_substrat, adresse, lat, lon, motivation, lang)
 *  - Unterstützen             -> PayPal.me-Link mit gewähltem Betrag, auf Wunsch inkl. Transaktionskosten
 *  - Kontaktformular (/kontakt, seit Etappe 5) -> POST /api/kontakt (name, email, telefon, anliegen, nachricht, website)
 * Meldungstexte stehen übersetzt in data-Attributen der Formulare (translations.json a_*).
 * Karte + Adresssuche (OpenStreetMap) erst nach Klick auf „aktivieren“ (Zwei-Klick-Einwilligung seit 23.10.2026).
 */
(function () {
  'use strict';
  var lang = (document.documentElement.lang || 'de').slice(0, 2);

  function senden(url, form, extra) {
    var daten = new FormData(form);
    daten.append('lang', lang);
    Object.keys(extra || {}).forEach(function (k) { daten.append(k, extra[k]); });
    return fetch(url, { method: 'POST', body: daten }).then(function (r) {
      // nginx-Grenze (429/503) antwortet mit HTML, nicht mit JSON
      return r.json().catch(function () { return {}; }).then(function (j) { return { status: r.status, antwort: j || {} }; });
    });
  }

  function meldung(form, text, art) {
    var m = form.querySelector('.mm-meldung[role="status"]');
    m.textContent = text || '';
    m.hidden = !text;
    m.classList.toggle('ok', art === 'ok');
    m.classList.toggle('fehler', art === 'fehler');
  }

  function pruefen(form) {
    // eigene Prüfung statt Browser-Blasen (novalidate): erstes fehlendes Pflichtfeld fokussieren
    var leer = Array.prototype.find.call(form.querySelectorAll('[required]'), function (el) {
      return el.type === 'checkbox' ? !el.checked : !el.value.trim() || (el.type === 'email' && !el.checkValidity());
    });
    if (leer) { leer.focus(); leer.classList.add('mm-fehlt'); return false; }
    return true;
  }
  document.addEventListener('input', function (e) { if (e.target.classList) e.target.classList.remove('mm-fehlt'); });
  document.addEventListener('change', function (e) { if (e.target.classList) e.target.classList.remove('mm-fehlt'); });

  // ---------------------------------------------------------------- Anmeldung als Mycelist
  var anm = document.getElementById('mm-anmelden');
  if (anm) {
    anm.addEventListener('submit', function (e) {
      e.preventDefault();
      if (!pruefen(anm)) return;
      var knopf = anm.querySelector('button[type="submit"]'), ds = anm.dataset;
      knopf.disabled = true;
      meldung(anm, ds.senden);
      senden('/api/register', anm, { gruppe: 'allgemein' }).then(function (x) {
        if (x.antwort.ok) { meldung(anm, ds.ok, 'ok'); return; }
        var code = x.antwort.code || ((x.status === 429 || x.status === 503) ? 'limit' : '');
        var texte = { mail: ds.errMail, limit: ds.errLimit, email: ds.errEmail };
        meldung(anm, texte[code] || ds.fehler, 'fehler');
        knopf.disabled = false;
      }).catch(function () { meldung(anm, ds.errNetz, 'fehler'); knopf.disabled = false; });
    });
  }

  // ---------------------------------------------------------------- Bewerbung um eine Messstation
  var bew = document.getElementById('mm-bewerben');
  if (bew) {
    var ds = bew.dataset, osmErlaubt = false, karte = null, marker = null, letzteAdresse = null, leafletLaden = null;
    var adresse = bew.querySelector('[name="adresse"]'), lat = bew.querySelector('[name="lat"]'), lon = bew.querySelector('[name="lon"]');
    var suchen = bew.querySelector('[data-adresse-suchen]'), geoMeldung = bew.querySelector('.mm-geo-meldung');
    var karteEl = bew.querySelector('.mm-karte');

    function leaflet() {
      if (window.L) return Promise.resolve();
      if (leafletLaden) return leafletLaden;
      var link = document.createElement('link');
      link.rel = 'stylesheet'; link.href = ds.leafletCss;
      document.head.appendChild(link);
      leafletLaden = new Promise(function (ok, nein) {
        var s = document.createElement('script');
        s.src = ds.leafletJs; s.onload = ok; s.onerror = nein;
        document.head.appendChild(s);
      });
      return leafletLaden;
    }
    function setzen(a, b) { lat.value = a; lon.value = b; }
    function zeigen(a, b) {
      leaflet().then(function () {
        karteEl.hidden = false;
        if (!karte) {
          karte = window.L.map(karteEl).setView([a, b], 13);
          window.L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { attribution: '© OpenStreetMap' }).addTo(karte);
          marker = window.L.marker([a, b], { draggable: true }).addTo(karte);
          marker.on('dragend', function () { var p = marker.getLatLng(); setzen(p.lat, p.lng); });
        } else { karte.setView([a, b], 13); marker.setLatLng([a, b]); }
        setTimeout(function () { karte.invalidateSize(); }, 100);
      });
    }
    function adresseSuchen() {
      var text = adresse.value.trim();
      geoMeldung.hidden = true;
      if (!text || !osmErlaubt) return Promise.resolve();
      suchen.disabled = true;
      return fetch('https://nominatim.openstreetmap.org/search?format=json&limit=1&q=' + encodeURIComponent(text))
        .then(function (r) { return r.json(); }).catch(function () { return []; })
        .then(function (treffer) {
          suchen.disabled = false;
          if (!treffer || !treffer.length) {
            setzen('', ''); letzteAdresse = null;
            geoMeldung.textContent = ds.geoFehler; geoMeldung.hidden = false;
            return;
          }
          var a = parseFloat(treffer[0].lat), b = parseFloat(treffer[0].lon);
          setzen(a, b); letzteAdresse = text; zeigen(a, b);
        });
    }
    bew.querySelector('[data-osm-aktivieren]').addEventListener('click', function () {
      osmErlaubt = true;
      this.hidden = true;
      bew.querySelector('.mm-osm-text').hidden = true;
      suchen.hidden = false;
      adresseSuchen();
    });
    suchen.addEventListener('click', adresseSuchen);
    adresse.addEventListener('input', function () { if (adresse.value.trim() !== letzteAdresse) { setzen('', ''); } });
    adresse.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); adresseSuchen(); } });

    bew.addEventListener('submit', function (e) {
      e.preventDefault();
      if (!pruefen(bew)) return;
      var knopf = bew.querySelector('button[type="submit"]');
      knopf.disabled = true;
      var vorher = (adresse.value.trim() && !lat.value && osmErlaubt) ? adresseSuchen() : Promise.resolve();
      vorher.then(function () {
        meldung(bew, ds.senden);
        return senden('/api/bewerbung', bew);
      }).then(function (x) {
        if (x.antwort.ok) {
          meldung(bew, (x.antwort.bestaetigung_erforderlich ? ds.okBestaetigen + ' ' : '') + ds.ok, 'ok');
          return;
        }
        meldung(bew, ds.fehler, 'fehler'); knopf.disabled = false;
      }).catch(function () { meldung(bew, ds.fehler, 'fehler'); knopf.disabled = false; });
    });
  }

  // ---------------------------------------------------------------- Unterstützen (PayPal)
  var unt = document.getElementById('mm-unterstuetzen');
  if (unt) {
    var PROZENT = 0.0249, FEST = 0.35;   // PayPal-Gebühr wie bisher auf der Startseite
    var euro = new Intl.NumberFormat(lang, { style: 'currency', currency: 'EUR' });
    var link = unt.querySelector('a.mm-knopf'), gebuehrText = unt.querySelector('.mm-gebuehr-text');
    function aktualisieren() {
      var betrag = parseFloat((unt.querySelector('[name="betrag"]:checked') || {}).value || 15);
      var gebuehr = Math.round((betrag * PROZENT + FEST) * 100) / 100;
      var gesamt = unt.querySelector('[name="gebuehr"]').checked ? Math.round((betrag + gebuehr) * 100) / 100 : betrag;
      gebuehrText.textContent = unt.dataset.gebuehr.replace('{betrag}', euro.format(gebuehr));
      link.textContent = unt.dataset.knopf.replace('{betrag}', euro.format(gesamt));
      link.href = 'https://www.paypal.com/paypalme/openmyconet/' + gesamt.toFixed(2) + 'EUR';
    }
    unt.addEventListener('change', aktualisieren);
    aktualisieren();
  }

  // ---------------------------------------------------------------- Kontaktformular (/kontakt)
  var kon = document.getElementById('kontakt-form');
  if (kon) {
    kon.addEventListener('submit', function (e) {
      e.preventDefault();
      if (!pruefen(kon)) return;
      var knopf = kon.querySelector('button[type="submit"]'), ds = kon.dataset;
      knopf.disabled = true;
      meldung(kon, ds.senden);
      senden('/api/kontakt', kon).then(function (x) {
        if (x.antwort.ok) { meldung(kon, ds.ok, 'ok'); kon.reset(); knopf.disabled = false; return; }
        meldung(kon, ds.fehler, 'fehler');
        knopf.disabled = false;
      }).catch(function () { meldung(kon, ds.fehler, 'fehler'); knopf.disabled = false; });
    });
  }
})();
