"""Erfundene Pressemitteilung und Pressebilder -- nur fuer den Frontend-Audit in der CI und die lokale Vorschau (Stufe P3,
13.12.2026). Ohne sie haetten Lighthouse und pa11y auf /presse/bilder und einer Mitteilung nichts zu pruefen. Laeuft nur
in der CI oder mit --erfunden und bricht ab, sobald die Datenbank kein SQLite ist oder schon Mitteilungen da sind."""
import io
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TEXTE = {
    'de': {'titel': 'BEISPIEL: Neue Platine für Bodenmessungen entworfen',
           'untertitel': 'Erfundener Beispieltext zum Prüfen der Seite',
           'teaser': 'Erfundener Beispieltext: So sieht eine Pressemitteilung in der Übersicht aus.',
           'inhalt': '<p>Dies ist ein <strong>erfundener Beispieltext</strong>. Er zeigt „Anführungszeichen“, einen '
                     'Gedankenstrich – und 12 €.</p><h2>Wie es weitergeht</h2><p>Geplant sind diese Schritte:</p>'
                     '<ul><li>Prüfung im Labor</li><li>Suche nach einem Versuchsstandort</li></ul>'
                     '<blockquote>Ein Zitat steht <em>abgesetzt</em>.</blockquote>'
                     '<p>Mehr unter <a href="https://www.openmyconet.de/">openmyconet.de</a>.</p>'},
    'en': {'titel': 'EXAMPLE: New circuit board designed for soil measurements',
           'untertitel': 'Invented sample text for checking the page',
           'teaser': 'Invented sample text: this is how a press release appears in the overview.',
           'inhalt': '<p>This is an <strong>invented sample text</strong>. It shows “quotation marks”, a dash – and €12.</p>'
                     '<h2>What comes next</h2><p>These steps are planned:</p><ul><li>Laboratory tests</li>'
                     '<li>Search for a trial site</li></ul><blockquote>A quotation is <em>set apart</em>.</blockquote>'
                     '<p>More at <a href="https://www.openmyconet.de/">openmyconet.de</a>.</p>'}}
BILDER = [
    ({'kategorie': 'hardware', 'art': 'technische_visualisierung', 'entwicklungsstand': 'entwurf', 'nutzung': 'frei',
      'urheber': 'Beispielurheber', 'bildnachweis': 'OpenMycoNet'},
     {'de': ('Platine (Beispiel)', 'Beispielbild: So könnte die Platine aussehen.', 'Grünes Rechteck auf hellem Grund'),
      'en': ('Circuit board (example)', 'Sample image: what the board could look like.',
             'Green rectangle on a light background')}, '#2b6a45'),
    ({'kategorie': 'projekt', 'art': 'ki_illustration', 'entwicklungsstand': 'keiner', 'nutzung': 'anfrage',
      'urheber': 'Beispielurheber', 'bildnachweis': 'OpenMycoNet', 'ki_werkzeug': 'Beispielwerkzeug'},
     {'de': ('Pilzgeflecht (Beispiel)', 'Beispielbild: freie Darstellung eines Pilzgeflechts.',
             'Braunes Rechteck auf hellem Grund')}, '#8a5c0b')]


def anlegen():
    """Mit Sperre: einziger Weg beim Aufruf des Skripts."""
    from omn.extensions import db
    from omn.models import Pressebild, Pressemitteilung
    if db.engine.dialect.name != 'sqlite':
        raise SystemExit('Abbruch: keine lokale SQLite-Datenbank – erfundene Mitteilungen gehören nie auf den Server.')
    if Pressemitteilung.query.first() or Pressebild.query.first():
        raise SystemExit('Abbruch: Es gibt schon Mitteilungen oder Bilder.')
    _schreiben()


def _schreiben():
    """Ohne Sperre, nur fuer die Tests (laufen in der CI auch gegen eine leere PostgreSQL-Testdatenbank)."""
    from PIL import Image, ImageDraw
    from werkzeug.datastructures import FileStorage

    from omn import presse as P
    from omn import presse_bilder as PB
    from omn.extensions import db
    from omn.models import Pressemitteilung, PressemitteilungFassung
    bilder = []
    for angaben, texte, farbe in BILDER:
        bild = Image.new('RGB', (1800, 1200), '#efe9da')
        ImageDraw.Draw(bild).rectangle((400, 300, 1400, 900), fill=farbe)
        puffer = io.BytesIO()
        bild.save(puffer, 'JPEG')
        puffer.seek(0)
        b = PB.hochladen(FileStorage(puffer, 'beispiel.jpg'), 'testdaten')
        felder = {s: dict(zip(('titel', 'unterschrift', 'alternativtext'), t, strict=True)) for s, t in texte.items()}
        PB.angaben_setzen(b, {**angaben, **felder['de']})
        PB.freigeben(b, PB.stand(b), True, 'testdaten')
        for s in felder.keys() - {'de'}:
            PB.text_setzen(b, s, {**felder[s], 'geprueft': '1'})
        bilder.append(b)
    db.session.commit()
    m = Pressemitteilung(original_sprache='de', erstellt_von='testdaten')
    db.session.add(m)
    for s, texte in TEXTE.items():
        f = PressemitteilungFassung(sprache=s, status='entwurf', herkunft='original' if s == 'de' else 'hand')
        P.text_setzen(f, texte)
        f.bild = bilder[0]
        m.fassungen.append(f)
        db.session.commit()
        P.veroeffentlichen(f, P.stand(f), True, 'testdaten')
        f.slug = 'beispiel' if s == 'de' else 'example'      # feste Adresse fuer .pa11yci.json / lighthouserc.json
        db.session.commit()


def main():
    if os.getenv('CI') != 'true' and '--erfunden' not in sys.argv:
        raise SystemExit('Abbruch: nur für die CI oder mit --erfunden auf einer leeren lokalen Testdatenbank.')
    from omn import create_app
    app = create_app()
    with app.app_context():
        anlegen()
    print('Erfundene Pressemitteilung angelegt.')


if __name__ == '__main__':
    main()
