/* Presse & Medien: Text oder Link kopieren, Teilen-Funktion des Geräts. Die Knöpfe sind ohne Skript bzw. ohne
 * Unterstützung durch den Browser ausgeblendet. Keine Einbettung sozialer Netzwerke, keine Datenübertragung. */
(function () {
  'use strict';

  function text(name) {
    return Array.prototype.map.call(document.querySelectorAll('[data-kopie-teil="' + name + '"]'), function (el) {
      return el.innerText.trim();
    }).join('\n\n');
  }

  if (navigator.clipboard) {
    document.querySelectorAll('[data-kopie],[data-kopie-text]').forEach(function (knopf) {
      var name = knopf.textContent;
      knopf.hidden = false;
      knopf.setAttribute('aria-live', 'polite');
      knopf.addEventListener('click', function () {
        navigator.clipboard.writeText(knopf.dataset.kopieText || text(knopf.dataset.kopie)).then(function () {
          knopf.textContent = knopf.dataset.fertig + ' ✓';
          setTimeout(function () { knopf.textContent = name; }, 2500);
        }, function () { /* Browser hat abgelehnt: Text bleibt markierbar */ });
      });
    });
  }

  document.querySelectorAll('[data-teilen]').forEach(function (knopf) {
    if (!navigator.share) return;
    knopf.hidden = false;
    knopf.addEventListener('click', function () {
      navigator.share({ title: knopf.dataset.titel, url: knopf.dataset.teilen }).catch(function () { /* abgebrochen */ });
    });
  });
})();
