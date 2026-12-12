"""Erfundene Veroeffentlichungsstaende fuer „Finanzen & Transparenz“ -- nur fuer den Frontend-Audit in der CI und die lokale
Vorschau (Stufe B4b, 12.12.2026). Die Seite ist ohne freigegebenen Stand 404, Lighthouse und pa11y braeuchten sonst
nichts zu pruefen. Laeuft nur in der CI oder mit --erfunden und bricht ab, sobald die Datenbank kein SQLite ist (Server
= PostgreSQL) oder schon Buchungen oder Staende da sind."""
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

JETZT = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
HINWEIS = {'de': 'Beispieldaten: erfundene Zahlen.', 'en': 'Sample data: invented figures.',
           'nl': 'Voorbeeldgegevens: verzonnen cijfers.', 'fr': 'Données d’exemple : chiffres inventés.',
           'es': 'Datos de ejemplo: cifras inventadas.'}
KATEGORIEN = {
    'messtechnik': {'de': 'Messtechnik', 'en': 'Measuring equipment', 'nl': 'Meettechniek', 'fr': 'Technique de mesure',
                    'es': 'Técnica de medición'},
    'serverbetrieb': {'de': 'Server und Betrieb', 'en': 'Server and operation', 'nl': 'Server en beheer',
                      'fr': 'Serveur et exploitation', 'es': 'Servidor y funcionamiento'}}


def entwurf_fin(V, jahr):
    return {'bereich': 'fin', 'jahr': jahr, 'art': 'vorlaeufig', 'stichtag': date(jahr, 11, 30), 'positionen': {},
            'zusammensetzung': {'zeilen': {}, 'werte': {}}, 'pruefbericht': {'status': 'vollstaendig'}, 'optionen': {},
            'quelle': {}, 'fehler': [], 'vorschau_sha': '',
            'oeffentlich': {'format': V.FORMAT, 'bereich': 'fin', 'jahr': jahr, 'art': 'vorlaeufig',
                            'stichtag': f'{jahr}-11-30', 'waehrung': 'EUR', 'kategorien': KATEGORIEN,
                            'zeilen': {'einnahmen': 4250, 'einnahmen:sporist': 3000, 'einnahmen:zuwendung': 1250,
                                       'ausgaben': 12480, 'ausgaben:messtechnik': 8150, 'ausgaben:serverbetrieb': 1230,
                                       'ausgaben:weitere': 3100, 'private_geldleistung': 11900, 'uebertrag': 640,
                                       'geldbestand': 4310, 'frei': 3890}}}


def entwurf_el(V, jahr, js_id):
    return {'bereich': 'el', 'jahr': jahr, 'art': 'vorlaeufig', 'stichtag': date(jahr, 11, 30),
            'positionen': {'ergebnis_kette': 0}, 'zusammensetzung': {'zeilen': {}, 'werte': {}, 'ergebnisse': []},
            'pruefbericht': {'status': 'vollstaendig'}, 'optionen': {}, 'quelle': {'jahresstand_id': js_id},
            'fehler': [], 'vorschau_sha': '',
            'oeffentlich': {'format': V.FORMAT, 'bereich': 'el', 'jahr': jahr, 'art': 'vorlaeufig',
                            'stichtag': f'{jahr}-11-30', 'kennzeichnung': 'freigegebene_eigenleistung',
                            'zeilen': {'stunden': 1840, 'stunden:eigen': 1210, 'stunden:ki': 630,
                                       'erfassung:dokumentiert': 520, 'erfassung:rekonstruiert': 980,
                                       'erfassung:geschaetzt': 340},
                            'einheiten': {}, 'dritte_vorhanden': True, 'bewertung': None,
                            'ergebnisse': [{'typ': 'hardware', 'bezeichnung': 'Beispielplatine', 'version': 'Rev 0',
                                            'datum': f'{jahr}-10-01', 'lizenz': 'CERN-OHL-S-2.0'}]}}


def anlegen():
    from omn import buchhaltung as B
    from omn import einstellungen as E
    from omn import veroeffentlichung as V
    from omn.extensions import db
    from omn.models import Buchung, ElJahresstand
    if db.engine.dialect.name != 'sqlite':
        raise SystemExit('Abbruch: keine lokale SQLite-Datenbank – erfundene Zahlen gehören nie auf den Server.')
    if Buchung.query.first() or any(m.query.first() for m in V.MODELL.values()):
        raise SystemExit('Abbruch: Es gibt schon Buchungen oder Veröffentlichungsstände.')
    B.grunddaten_sicherstellen('testdaten')
    rt = B.rechtstraeger()
    js = ElJahresstand.query.first()
    db.session.commit()
    if js is None:          # den zugehoerigen Jahresstand gibt es hier nicht
        db.session.execute(db.text('PRAGMA foreign_keys=OFF'))
    for bereich, e in (('fin', entwurf_fin(V, 2026)), ('el', entwurf_el(V, 2026, js.id if js else 0))):
        e = V.fertigstellen(bereich, rt, e, HINWEIS if bereich == 'fin' else None, JETZT)
        V.freigeben(bereich, rt, e, e['vorschau_sha'], True, 'testdaten', JETZT)
        db.session.commit()
    E.setzen('transparenz_sichtbar', True, 'testdaten')
    db.session.commit()


def main():
    if os.getenv('CI') != 'true' and '--erfunden' not in sys.argv:
        raise SystemExit('Abbruch: nur für die CI oder mit --erfunden auf einer leeren lokalen Testdatenbank.')
    from omn import create_app
    app = create_app()
    with app.app_context():
        anlegen()
    print('Erfundene Stände angelegt, Seite sichtbar.')


if __name__ == '__main__':
    main()
