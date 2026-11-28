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

  var knopf = document.getElementById('menue-knopf');
  var menue = document.getElementById('hauptmenue');
  if (knopf && menue) {
    knopf.addEventListener('click', function () {
      var offen = menue.classList.toggle('offen');
      knopf.setAttribute('aria-expanded', offen ? 'true' : 'false');
    });
  }

  var sprachwahl = document.getElementById('sprachwahl');
  if (sprachwahl) {
    sprachwahl.addEventListener('click', function (e) {
      var a = e.target.closest('a[data-lang]');
      if (a) merkeSprache(a.getAttribute('data-lang'));
    });
    // außerhalb klicken schließt die Auswahl
    document.addEventListener('click', function (e) {
      if (sprachwahl.open && !sprachwahl.contains(e.target)) sprachwahl.open = false;
    });
  }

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
})();
