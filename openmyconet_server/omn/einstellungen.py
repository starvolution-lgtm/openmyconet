"""einstellungen.py -- im Admin aenderbare Einstellungen (/admin/einstellungen), seit 03.12.2026.

Spezifikation Stufe A (Kontrollzentrum 03_Website_Backend/Buchhaltung, Abschnitt 0 + V2): jede Einstellung
wirkt fuer sich allein -- insbesondere hebt eine eingetragene Steuernummer keine Grenze auf. Fehlt eine Zeile
in der Tabelle `einstellung`, gilt der Startwert aus EINSTELLUNGEN. Jede Aenderung landet mit altem und
neuem Wert im Audit-Log (omn/admin/einstellungen.py).
"""
import json
from dataclasses import dataclass
from datetime import datetime, timezone

from omn.extensions import db
from omn.models import Einstellung


@dataclass(frozen=True)
class Def:
    start: object
    art: str                 # ganzzahl | betrag | wahl | schalter | text | prozente
    gruppe: str
    titel: str
    hinweis: str = ''
    wahl: tuple = ()         # (wert, anzeige) bei art 'wahl'
    min: int = 0
    max: int = 0


RECHNUNG_HINWEIS_P19 = 'Gemäß § 19 UStG wird keine Umsatzsteuer berechnet (Kleinunternehmerregelung).'

EINSTELLUNGEN = {
    # --- Zahlungen + Rechnungen ---
    'zahlungen_freigegeben': Def(False, 'schalter', 'zahlung', 'Zahlungen und Rechnungen freigegeben',
                                 'Solange aus: Anfragen kommen an, aber Annehmen, Zahlungsseite und Rechnungen sind '
                                 'gesperrt.'),
    'zahlungen_grundlage': Def('', 'text', 'zahlung', 'Grundlage der Freigabe',
                               'Pflicht beim Einschalten, z. B. „Auskunft Finanzamt Hanau vom …“.', max=300),
    'rechnung_hinweis_art': Def('p19', 'wahl', 'zahlung', 'Hinweis auf der Rechnung',
                                'Erscheint unter dem Gesamtbetrag.',
                                wahl=(('p19', '§ 19 UStG (wie bisher)'), ('eigen', 'eigener Text'),
                                      ('kein', 'kein Hinweis'))),
    'rechnung_hinweis_text': Def('', 'text', 'zahlung', 'Eigener Hinweistext',
                                 'Nur bei „eigener Text“, höchstens 300 Zeichen.', max=300),
    # --- Sporists ---
    'sporist_beitrag_min': Def(50, 'betrag', 'sporist', 'Jahresbeitrag mindestens', 'in Euro', min=1, max=100000),
    'sporist_beitrag_max': Def(250, 'betrag', 'sporist', 'Jahresbeitrag höchstens',
                               'in Euro. Gilt für Formular, Verlängerung und PayPal-Prüfung.', min=1, max=100000),
    'sporist_plaetze': Def(250, 'ganzzahl', 'sporist', 'Plätze je Kalenderjahr',
                           'gezählt im Jahr des Laufzeitbeginns', min=0, max=100000),
    'sporist_reservierung_tage': Def(30, 'ganzzahl', 'sporist', 'Reservierung unbezahlter Plätze',
                                     'Tage nach der Annahme. Steht so in der Datenschutzerklärung (Abschnitt 11) – '
                                     'bei Änderung dort nachziehen.', min=1, max=365),
    'sporist_ausland': Def('vormerken', 'wahl', 'sporist', 'Unternehmen außerhalb Deutschlands',
                           '„vormerken“: Bewerbung möglich, kein Zahlungslink, Löschung nach 2 Jahren ohne Verlängerung.',
                           wahl=(('vormerken', 'vormerken'), ('zulassen', 'zulassen'), ('ablehnen', 'nicht annehmen'))),
    # --- Umsatzueberwachung ---
    'umsatz_grenze': Def(25000, 'betrag', 'umsatz', 'Jahresumsatzgrenze',
                         'in Euro. Gezählt: Sporist-Beiträge des Kalenderjahres, dazu reservierte Beiträge.',
                         min=0, max=10_000_000),
    'umsatz_warnschwellen': Def([70, 90], 'prozente', 'umsatz', 'Warnschwellen',
                                'in Prozent, durch Komma getrennt. Hinweis im Admin + einmalige Mail je Schwelle und Jahr.'),
    'umsatz_bei_100': Def('sperren', 'wahl', 'umsatz', 'Bei 100 % der Grenze', '',
                          wahl=(('sperren', 'Annehmen sperren'), ('warnen', 'nur warnen'))),
    # --- Belege (Finanzverwaltung, Stufe B1) -- Jahre, gerechnet ab Ende des Kalenderjahres des Belegs ---
    **{f'beleg_frist_{art}': Def(10, 'ganzzahl', 'belege', titel,
                                 'Jahre ab Ende des Belegjahres. Gilt nur für künftig hochgeladene Belege.',
                                 min=1, max=30)
       for art, titel in (('eingangsrechnung', 'Eingangsrechnungen'), ('ausgangsrechnung', 'Ausgangsrechnungen'),
                          ('quittung', 'Quittungen / Kassenbons'), ('kontoauszug', 'Kontoauszüge'),
                          ('vertrag', 'Verträge / Vereinbarungen'), ('abschluss', 'Jahresabschlüsse / Exporte'),
                          ('sonstiges', 'Sonstige Belege'))},
    # --- Eigenleistung (Stufe EL1a): Plausibilitaet -- nur Hinweise, nie eine Sperre (Spezifikation 4.4) ---
    'el_grenze_tag': Def(12, 'ganzzahl', 'eigenleistung', 'Hinweis ab Stunden je Tag', 'nur ein Hinweis', min=1, max=24),
    'el_grenze_woche': Def(60, 'ganzzahl', 'eigenleistung', 'Hinweis ab Stunden je Woche', 'nur ein Hinweis',
                           min=1, max=168),
    'el_grenze_monat': Def(260, 'ganzzahl', 'eigenleistung', 'Hinweis ab Stunden je Monat', 'nur ein Hinweis',
                           min=1, max=744),
    # --- Veroeffentlichung (Stufe B4a/EL4a, 08.12.2026): Schutz vor Rueckrechnung, Mindestwerte nie unter 3 ---
    'oeffentlich_min_buchungen': Def(3, 'ganzzahl', 'veroeffentlichung', 'Mindestens Buchungen bzw. Einträge je Zahl',
                                     'Gilt für jeden gemeinsamen Baustein aller veröffentlichten Zahlen.', min=3, max=100),
    'oeffentlich_min_unterstuetzer': Def(3, 'ganzzahl', 'veroeffentlichung', 'Mindestens unterschiedliche Unterstützer',
                                         'bzw. externe Personen. Mehrere Buchungen desselben Unterstützers zählen '
                                         'als einer.', min=3, max=100),
    'oeffentlich_abstand_tage': Def(30, 'ganzzahl', 'veroeffentlichung', 'Abstand vorläufiger Stände',
                                    'Tage zwischen zwei vorläufigen Ständen desselben Jahres (Zusatzmaßnahme, kein '
                                    'Schutznachweis).', min=30, max=366),
    'el_wert_oeffentlich': Def(False, 'schalter', 'veroeffentlichung', 'Wert der Eigenleistung veröffentlichen',
                               'Gesperrt bis zur Klärung (Beratungsfrage 13.5). Einschalten nur mit Grundlage.'),
    'el_wert_grundlage': Def('', 'text', 'veroeffentlichung', 'Grundlage der Wert-Veröffentlichung',
                             'Pflicht beim Einschalten, z. B. „Auskunft Steuerberatung vom …“.', max=300),
    # Stufe B4b (12.12.2026): ohne diesen Schalter antworten alle Adressen von /finanzen-und-transparenz mit 404
    'transparenz_sichtbar': Def(False, 'schalter', 'veroeffentlichung', 'Seite „Finanzen & Transparenz“ öffentlich',
                                'Solange aus: Seite, feste Adressen, PDF und JSON sind nicht erreichbar und nirgends '
                                'verlinkt. Einschalten nur mit mindestens einem gültigen Stand und nach Klärung der '
                                'Datenschutzerklärung.'),
    'transparenz_grundlage': Def('', 'text', 'veroeffentlichung', 'Grundlage der öffentlichen Aktivierung',
                                 'Pflicht beim Einschalten, z. B. „Datenschutzerklärung geprüft am …“.', max=300),
}

# Schalter, die nur mit eingetragener Grundlage eingeschaltet werden duerfen: schalter -> grundlage-Feld.
GRUNDLAGE = {'zahlungen_freigegeben': 'zahlungen_grundlage', 'el_wert_oeffentlich': 'el_wert_grundlage',
             'transparenz_sichtbar': 'transparenz_grundlage'}

GRUPPEN = (('zahlung', 'Zahlungen + Rechnungen'), ('sporist', 'Sporists'), ('umsatz', 'Umsatzüberwachung'),
           ('belege', 'Aufbewahrung der Belege'), ('eigenleistung', 'Eigenleistung (kalkulatorisch)'),
           ('veroeffentlichung', 'Veröffentlichung (Finanzen & Transparenz)'))

# Interne Merker (nicht auf der Einstellungsseite): bereits verschickte Umsatzwarnungen je Jahr, Quelle und Jahr des
# Unterstuetzungsbalkens (omn/balken.py, gepflegt unter /admin/spenden).
_INTERN_PRAEFIX = '_'


def wert(schluessel):
    zeile = db.session.get(Einstellung, schluessel)
    if zeile is None:
        if schluessel.startswith(_INTERN_PRAEFIX):
            return None
        return EINSTELLUNGEN[schluessel].start
    return json.loads(zeile.wert)


def setzen(schluessel, neuer_wert, von=None):
    """Speichert (ohne Commit). Liefert den alten Wert."""
    alt = wert(schluessel)
    zeile = db.session.get(Einstellung, schluessel)
    if zeile is None:
        zeile = Einstellung(schluessel=schluessel)
        db.session.add(zeile)
    zeile.wert = json.dumps(neuer_wert, ensure_ascii=False)
    zeile.geaendert_am = datetime.now(timezone.utc)
    zeile.geaendert_von = von
    return alt


def geaendert(schluessel):
    """(Zeitpunkt, von) der letzten Aenderung oder None (Startwert)."""
    zeile = db.session.get(Einstellung, schluessel)
    return (zeile.geaendert_am, zeile.geaendert_von) if zeile is not None else None


def eingabe_lesen(schluessel, roh):
    """Formularwert -> gepruefter Wert. Wirft ValueError mit lesbarem Text."""
    d = EINSTELLUNGEN[schluessel]
    roh = (roh or '').strip()
    if d.art == 'schalter':
        return roh in ('1', 'on', 'ja', 'true')
    if d.art in ('ganzzahl', 'betrag'):
        try:
            zahl = int(roh.replace('.', '').replace('€', '').replace(' ', ''))
        except ValueError:
            raise ValueError(f'{d.titel}: bitte eine ganze Zahl angeben.') from None
        if not (d.min <= zahl <= d.max):
            raise ValueError(f'{d.titel}: erlaubt sind {d.min} bis {d.max}.')
        return zahl
    if d.art == 'wahl':
        if roh not in {w for w, _ in d.wahl}:
            raise ValueError(f'{d.titel}: ungültige Auswahl.')
        return roh
    if d.art == 'prozente':
        try:
            werte = sorted({int(t.strip().rstrip('%').strip()) for t in roh.split(',') if t.strip()})
        except ValueError:
            raise ValueError(f'{d.titel}: bitte Prozentzahlen durch Komma getrennt angeben, z. B. 70, 90.') from None
        if not werte or any(not (1 <= w <= 99) for w in werte):
            raise ValueError(f'{d.titel}: Werte zwischen 1 und 99.')
        return werte
    if len(roh) > d.max:
        raise ValueError(f'{d.titel}: höchstens {d.max} Zeichen.')
    return roh


def anzeige(schluessel, w=None):
    """Wert als Text fuers Formular bzw. Audit-Log."""
    d = EINSTELLUNGEN[schluessel]
    w = wert(schluessel) if w is None else w
    if d.art == 'schalter':
        return 'an' if w else 'aus'
    if d.art == 'prozente':
        return ', '.join(str(x) for x in w)
    return str(w)


# --- Bequeme Lesefunktionen ---------------------------------------------------------------------

def zahlungen_freigegeben():
    return bool(wert('zahlungen_freigegeben'))


def beitrag_grenzen():
    return int(wert('sporist_beitrag_min')), int(wert('sporist_beitrag_max'))


def rechnung_hinweis():
    art = wert('rechnung_hinweis_art')
    if art == 'p19':
        return RECHNUNG_HINWEIS_P19
    if art == 'eigen':
        return (wert('rechnung_hinweis_text') or '').strip()
    return ''
