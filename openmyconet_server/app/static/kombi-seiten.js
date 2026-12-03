/* Gemeinsame Seitenfunktionen der neuen Seiten (site/kombi_base.html), 28.11.2026.
 * Vorher je Seite inline in der Vorschau, hier einmal für alle (CSP: keine Inline-Skripte nötig).
 *  - Quellenliste: Rücksprung „↩“ von jeder Quelle zu ihren Textstellen (sup.q-Ziffern)
 *  - Sprung auf ein zugeklapptes <details> (z. B. Fachhinweise) klappt es auf
 *  - Bildergalerie mit Großansicht (BioComm Software/Datenlabor: .bs-bild + <dialog id="bs-gross">)
 *  - Rechtstexte: Inhaltsverzeichnis auf schmalen Bildschirmen zugeklappt starten (Etappe 5)
 */
(function () {
  'use strict';
  var ZURUECK = { de: 'Zurück zur Textstelle', en: 'Back to the passage', nl: 'Terug naar de tekstplek',
                  fr: 'Retour au passage', es: 'Volver al pasaje' };
  var lang = (document.documentElement.lang || 'de').slice(0, 2);
  var zurueck = ZURUECK[lang] || ZURUECK.de;

  // Rücksprung aus der Quellenliste
  var stellen = {};
  document.querySelectorAll('sup.q a[href^="#q"]').forEach(function (a) {
    var n = a.getAttribute('href').slice(2);
    stellen[n] = (stellen[n] || 0) + 1;
    a.id = 'zq' + n + '-' + stellen[n];
  });
  Object.keys(stellen).forEach(function (n) {
    var li = document.getElementById('q' + n);
    if (!li) return;
    var span = document.createElement('span');
    span.className = 'ww-zurueck';
    for (var i = 1; i <= stellen[n]; i++) {
      var r = document.createElement('a');
      r.href = '#zq' + n + '-' + i;
      r.textContent = stellen[n] > 1 ? '↩' + i : '↩';
      r.setAttribute('aria-label', zurueck + (stellen[n] > 1 ? ' ' + i : ''));
      span.appendChild(r);
    }
    li.appendChild(span);
  });

  // Sprung auf ein <details>: aufklappen
  document.querySelectorAll('a[href^="#"]').forEach(function (a) {
    var ziel = a.getAttribute('href').slice(1);
    var el = ziel && document.getElementById(ziel);
    if (el && el.tagName === 'DETAILS') {
      a.addEventListener('click', function () { el.open = true; });
    }
  });

  // Formularseiten (Sporist-Antrag): Betragsknöpfe setzen das Zahlfeld, eigener Betrag hebt die Knöpfe auf
  var zahlfeld = document.querySelector('.fo-betrag input[name="betrag"]');
  if (zahlfeld) {
    document.querySelectorAll('.fo-betrag input[name="betrag_wahl"]').forEach(function (r) {
      r.addEventListener('change', function () { if (r.checked) zahlfeld.value = r.value; });
    });
    zahlfeld.addEventListener('input', function () {
      document.querySelectorAll('.fo-betrag input[name="betrag_wahl"]').forEach(function (r) {
        r.checked = r.value === zahlfeld.value;
      });
    });
  }

  // Sporist-Antrag: Sitz des Unternehmens -> Hinweis „Deutschland fest“ oder Vormerk-Kasten (03.12.2026)
  var sitz = document.querySelector('.fo-formular select[name="land"]');
  if (sitz) {
    var anschrift = document.querySelector('.fo-formular textarea[name="rechnungsanschrift"]');
    var sitzZeigen = function () {
      var de = sitz.value === 'DE';
      document.querySelectorAll('.fo-formular [data-sitz]').forEach(function (el) {
        el.hidden = (el.getAttribute('data-sitz') === 'de') !== de;
      });
      // Vormerkung (Plaetze voll oder Ausland „vormerken“): Rechnungsanschrift freiwillig
      var vormerkung = sitz.getAttribute('data-voll') === '1' || (!de && sitz.getAttribute('data-ausland') === 'vormerken');
      if (anschrift) anschrift.required = !vormerkung;
      document.querySelectorAll('.fo-formular [data-anschrift]').forEach(function (el) {
        el.hidden = (el.getAttribute('data-anschrift') === 'frei') !== vormerkung;
      });
    };
    sitz.addEventListener('change', sitzZeigen);
    sitzZeigen();
  }

  // Zahlung wird bestätigt: Seite nach Ablauf des Zählers neu laden
  var zaehler = document.getElementById('fo-countdown');
  if (zaehler) {
    var rest = parseInt(zaehler.textContent, 10) || 30;
    setInterval(function () {
      rest -= 1;
      zaehler.textContent = Math.max(rest, 0);
      if (rest <= 0) location.reload();
    }, 1000);
  }

  // Bildergalerie mit Großansicht
  var gross = document.getElementById('bs-gross');
  if (gross && gross.showModal) {
    var gBild = gross.querySelector('img'), gText = gross.querySelector('.bs-gross-text');
    var titel = document.getElementById('bs-galerie-titel');
    var marke = titel ? titel.textContent : '';
    document.querySelectorAll('.bs-bild').forEach(function (b) {
      b.addEventListener('click', function () {
        var klein = b.querySelector('img');
        gBild.src = b.getAttribute('data-gross');
        gBild.width = +b.getAttribute('data-breite'); gBild.height = +b.getAttribute('data-hoehe');
        gBild.alt = klein.alt;
        gText.textContent = b.parentNode.querySelector('p').textContent + (marke ? ' · ' + marke : '');
        gross.showModal();
      });
    });
    gross.querySelector('.bs-zu').addEventListener('click', function () { gross.close(); });
    gross.addEventListener('click', function (e) { if (e.target === gross) gross.close(); });
  }

  // Rechtstexte: Inhaltsverzeichnis auf schmalen Bildschirmen zugeklappt
  var rsInhalt = document.querySelector('.rs-inhalt details');
  if (rsInhalt && window.matchMedia('(max-width: 900px)').matches) rsInhalt.open = false;
})();
