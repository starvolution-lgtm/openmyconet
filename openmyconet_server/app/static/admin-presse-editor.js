/* Editor fuer Pressemitteilungen (admin_pressemitteilung_edit.html). Bewusst schlanker als bei den News: keine Bilder
 * im Text. Punktlisten wandelt der Server um (omn/presse.py::_quill_listen). */
(function () {
  var feld = document.getElementById('inhalt-feld');
  var form = document.getElementById('pm-form');
  if (typeof Quill === 'undefined' || !feld || !form) return;

  var quill = new Quill('#editor', {
    theme: 'snow',
    formats: ['header', 'bold', 'italic', 'list', 'blockquote', 'link'],
    modules: { toolbar: [[{ header: [2, 3, false] }], ['bold', 'italic'], [{ list: 'ordered' }, { list: 'bullet' }],
                         ['blockquote', 'link'], ['clean']] }
  });
  // ueber die Zwischenablage-Umwandlung, damit <ul> als Punktliste erhalten bleibt
  if (feld.value.trim()) quill.setContents(quill.clipboard.convert({ html: feld.value }), 'silent');
  quill.history.clear();

  var geaendert = false;
  var laenge = document.getElementById('pm-laenge');
  function zaehlen() {
    laenge.textContent = 'Meldungstext: ' + quill.getText().trim().length + ' Zeichen (openPR verlangt mindestens 1.700)';
  }
  quill.on('text-change', function () { geaendert = true; zaehlen(); });
  zaehlen();

  form.querySelectorAll('[data-zaehler]').forEach(function (el) {
    var anzeige = document.createElement('span');
    anzeige.className = 'info';
    el.insertAdjacentElement('afterend', anzeige);
    function zeigen() { anzeige.textContent = el.value.length + ' von ' + el.maxLength + ' Zeichen'; }
    el.addEventListener('input', zeigen);
    zeigen();
  });
  form.addEventListener('input', function () { geaendert = true; });
  form.addEventListener('submit', function () { feld.value = quill.root.innerHTML; geaendert = false; });
  // Vorschau und Pruefung zeigen nur Gespeichertes -- vor dem Verlassen mit ungespeichertem Text warnen
  window.addEventListener('beforeunload', function (e) { if (geaendert) e.preventDefault(); });
})();
