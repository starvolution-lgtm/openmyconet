/* Rahmen der neuen Seiten (site/kombi_base.html), 28.11.2026.
 * Als Datei statt Inline-Skript: CSP script-src ohne 'unsafe-inline'.
 *  - Handymenü auf/zu
 *  - Sprachwahl: Wahl im Cookie omn_lang + localStorage merken (lesen Server, Datenlabor, alte Seiten),
 *    der Link selbst lädt die Seite mit ?lang= neu
 *  - „Fragen?“ öffnet die FAQ (biocomm-faq.js); von dort führt „Frag den Chatbot“ in den Chat
 *  - Auswahlfelder mit .js-autosubmit senden ihr Formular (News-Sprachfilter)
 *  - Startseite: alte Sprungmarken (/#anmelden …) auf die neuen Seiten weiterleiten
 */
(function () {
  'use strict';

  function merkeSprache(lang) {
    try { localStorage.setItem('omn_lang', lang); } catch (e) { /* privat-Modus */ }
    document.cookie = 'omn_lang=' + lang + '; max-age=31536000; path=/; samesite=lax' +
      (location.protocol === 'https:' ? '; secure' : '');
  }

  // Alte Sprungmarken der früheren Startseite (Weiterleitungstabelle, Robby 28.11.2026)
  var ALTE_MARKEN = {
    '#ueber': '/ueber-openmyconet',
    '#mitmachen': '/mitmachen',
    '#spenden': '/mitmachen#unterstuetzen',
    '#anmelden': '/mitmachen#mycelist'
  };
  if (location.pathname === '/' && ALTE_MARKEN[location.hash]) {
    location.replace(ALTE_MARKEN[location.hash]);
    return;
  }

  // Sprachhinweis beim ersten Besuch (30.11.2026): nur wenn noch keine Sprache gewählt wurde (kein ?lang=, kein
  // Cookie/localStorage) und die erste Browsersprache eine andere unserer Sprachen ist. „Nein danke“ merkt die
  // aktuelle Seitensprache, der Hinweis kommt dann nicht wieder.
  (function () {
    var box = document.getElementById('sprachhinweis');
    if (!box) return;
    var gewaehlt = /(?:^|;\s*)omn_lang=/.test(document.cookie) || new URLSearchParams(location.search).has('lang');
    try { gewaehlt = gewaehlt || !!localStorage.getItem('omn_lang'); } catch (e) { /* privat-Modus */ }
    var seite = box.getAttribute('data-seite');
    var browser = ((navigator.languages && navigator.languages[0]) || navigator.language || '').slice(0, 2).toLowerCase();
    var texte = JSON.parse(box.getAttribute('data-texte') || '{}');
    if (gewaehlt || !texte[browser] || browser === seite) return;
    var t = texte[browser];
    var ziel = new URL(location.href);
    ziel.searchParams.set('lang', browser);
    var p = document.createElement('p');
    p.lang = browser;
    p.appendChild(document.createTextNode(t.text + ' '));
    var a = document.createElement('a');
    a.href = ziel.pathname + ziel.search + ziel.hash;
    a.hreflang = browser;
    a.textContent = t.knopf + ' →';
    a.addEventListener('click', function () { merkeSprache(browser); });
    p.appendChild(a);
    var nein = document.createElement('button');
    nein.type = 'button';
    nein.textContent = t.nein;
    nein.addEventListener('click', function () { merkeSprache(seite); box.hidden = true; });
    box.setAttribute('aria-label', t.aria);
    box.appendChild(p);
    box.appendChild(nein);
    box.hidden = false;
  })();

  var knopf = document.getElementById('menue-knopf');
  var menue = document.getElementById('hauptmenue');
  if (knopf && menue) {
    knopf.addEventListener('click', function () {
      var offen = menue.classList.toggle('offen');
      knopf.setAttribute('aria-expanded', offen ? 'true' : 'false');
      document.body.classList.toggle('menue-offen', offen);   // Player-Knöpfe ausblenden (verdecken sonst Einträge)
    });
  }

  // zwei Sprachwahlen: in den Werkzeugen (Desktop) und im Kopf (Handy/Tablet, seit 29.11.2026)
  document.querySelectorAll('details.sprachwahl').forEach(function (sprachwahl) {
    sprachwahl.addEventListener('click', function (e) {
      var a = e.target.closest('a[data-lang]');
      if (a) merkeSprache(a.getAttribute('data-lang'));
    });
    // außerhalb klicken schließt die Auswahl
    document.addEventListener('click', function (e) {
      if (sprachwahl.open && !sprachwahl.contains(e.target)) sprachwahl.open = false;
    });
  });

  var fragen = document.getElementById('fragen-knopf');
  if (fragen) {
    fragen.addEventListener('click', function () {
      var fab = document.getElementById('omn-faq-fab');
      if (fab) fab.click();
    });
  }

  document.querySelectorAll('select.js-autosubmit').forEach(function (sel) {
    sel.addEventListener('change', function () { if (sel.form) sel.form.submit(); });
  });

  // Knopf „Nach oben“ (29.11.2026): erscheint nach gut einer Bildschirmhöhe, springt an den Seitenanfang
  var hoch = document.getElementById('nach-oben');
  if (hoch) {
    var pruefen = function () { hoch.classList.toggle('sichtbar', window.scrollY > window.innerHeight * 1.2); };
    window.addEventListener('scroll', pruefen, { passive: true });
    pruefen();
    hoch.addEventListener('click', function (e) {
      e.preventDefault();
      var sanft = !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      window.scrollTo({ top: 0, behavior: sanft ? 'smooth' : 'auto' });
      var ziel = document.getElementById('inhalt');
      if (ziel) { ziel.setAttribute('tabindex', '-1'); ziel.focus({ preventScroll: true }); }
    });
  }
})();
