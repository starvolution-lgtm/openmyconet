"""eigenleistung_mappe.py -- Nachweismappe fuer Verhandlungen, Stufe EL3c2 (08.12.2026).

Spezifikation V2.2 Abschnitte 9, 16.4, 16.6 (Fassung 07.12.2026, Variante A), 16.7; EL3c-Umsetzungsplan Abschnitte 3,
4 und 8 (freigegeben 07.12.2026 mit P1-P5) und Auflagen 8.5 (Robby, 07.12.2026); EL3-Auflagen A5, A9, A11, A12;
verbindlich fuer EL3c: V1 paketweiter Vertraulichkeitsschutz, V2 gefilterte Summen als Voreinstellung, V3 keine
individuellen Pruefsummen ausgeschlossener Inhalte, V4 ehrliche, differenzierte Aussagen zur Ueberpruefbarkeit,
V5 Pruefung ohne Serverzugriff.

Bauweise:
- STAND = EIN ANKER MIT MAPPEN-WURZEL. Alle Inhalte der Mappe werden zu den linearen Positionen des gewaehlten Ankers
  aufgebaut (Eintrags-/Ergebnis-Kette, Bewertungsversion, nachgereichte Nachweise, Stufen-Vorgaenge). Jeder Baustein,
  den es beim Anker gab, hat ein Blatt innerhalb seiner Wurzel (EL3c1, BL.abgedeckt) -- die Mappe kann deshalb jeden
  enthaltenen Baustein gegen DIESE Wurzel nachweisen. Spaeter Entstandenes ist nicht in der Mappe (Hinweis in der
  Oberflaeche: naechsten Anker abwarten). Ausnahme mit Absicht: Ob etwas in die Mappe darf, entscheidet die HEUTE
  geltende Stufe (A3/A10) -- eine spaetere Umstufung auf „vertraulich“ wirkt also sofort.
- AUSWAHL (9): Grundlage wie beim Export (ein eingefrorener Stand oder ausdruecklich „aktueller Stand“ je Jahr bzw.
  Gesamt), eingeschraenkt nach Zeitraum der Arbeit, Herkuenften und Ergebnissen (auf Wunsch mit Vorgaengerkette).
  Ausserhalb der Auswahl liegt nicht in der Mappe und ist auch kein Platzhalter; innerhalb gelten die Regeln der
  Inhaltsuebersicht aus EL3b (oeffentlich immer, intern abwaehlbar, vertraulich nur einzeln mit Bestaetigung,
  Nachweis nur mit Eintrag, Platzhalter ohne Pruefsumme). Zweck ist bei JEDER Mappe Pflicht und steht nur im Protokoll.
- OFFENLEGUNG (P2, Auflage 8.5.1): Kandidaten sind die Bausteine enthaltener Inhalte. Ein Blatt wird nur offengelegt
  (Inhalt + Salz + Pfad in baum.json), wenn JEDER Verweis darin -- strukturell (Vorgaenger, ersetzt, Bezug, Jahresteil,
  Verknuepfung, uebernommen von, Widerruf, Satz-Schluessel, Vorgaenger-Stand, Rueckfrage-Bezug) und zusaetzlich jede
  Nummer EL-/ER-/B-JJJJ-NNNN irgendwo im Inhalt, auch in Freitexten -- auf einen enthaltenen Baustein zeigt. Sonst
  bleibt das Blatt ausgeschlossen (nur Pfadknoten) und die Zeile ist als „nicht bestaetigt“ mit allgemeinem Grund
  gekennzeichnet (ohne den Verweis zu nennen). Buchungsnummern (Finanzverwaltung) sind nie Teil der Mappe. Salze
  ausgeschlossener Blaetter erscheinen nie.
- FREITEXTE (Robby 08.12.2026, Punkt 1): Jede Zeichenkette des Pakets (CSV, PDF, Texte), die eine Nummer
  EL-/ER-/B-JJJJ-NNNN nennt, die NICHT in der Mappe steht, wird vollstaendig durch FREITEXT_NEUTRAL ersetzt -- nur
  in der Mappe, die Originaldaten bleiben unveraendert.
- STUFEN-VORGAENGE (Punkt 2): werden nur offengelegt, wenn sie in der Inhaltsuebersicht einzeln ausgewaehlt sind
  (Begruendung sichtbar) und keinen Verweis auf Ausgeschlossenes enthalten. Sonst bleiben sie zurueckgehalten
  (in baum.json nur Schluessel + Grund), die Nachweis-Zeile ist dann „teilweise bestaetigt“.
- AUSSAGEKRAFT (Punkt 3): Status je Zeile in drei Stufen (bestaetigt / teilweise bestaetigt / nicht bestaetigt),
  nie „vollstaendig“; Exit-Code 0 = durchgefuehrte Pruefungen bestanden, sonst nichts (PR.AUSSAGEKRAFT, ueberall
  gleichlautend).
- DATEIEN aus EINER gefilterten Quelle (EX.inhalt + Mappenzeilen); CSV-Spalten aus nachweismappe_pruefen.SPALTEN,
  damit Mappe und Pruefprogramm nie auseinanderlaufen. pruefen.py ist die Datei omn/nachweismappe_pruefen.py,
  unveraendert.
- PROTOKOLL: el_mappe (art 'mappe', nie UPDATE/DELETE) + Audit-Log. Die Mappe selbst wird nicht gespeichert.

Kalkulatorisch: liest nur el_*-Tabellen (plus Bereichsnamen und Buchungsnummern), schreibt nur el_mappe.
"""
import hashlib
import io
import json
import os
import re
import textwrap
import zipfile
from collections import defaultdict
from datetime import date

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_anker as EA
from omn import eigenleistung_blatt as BL
from omn import eigenleistung_bewertung as BW
from omn import eigenleistung_ergebnisse as ER
from omn import eigenleistung_export as EX
from omn import eigenleistung_jahresstand as JS
from omn import finanz_export as FX
from omn import mappen_baum as MB
from omn import nachweismappe_pruefen as PR
from omn.extensions import db
from omn.models import (ElAnker, ElAnkerVersand, ElEintrag, ElErgebnis, ElErgebnisVorgang, ElJahresstand, ElMappe,
                        ElNachweis, ElPerson, ElStufeVorgang, ElVerknuepfung, ElVerknuepfungWiderruf)

FORMAT = PR.FORMAT
ZWECK_MIN = EX.ZWECK_MIN
PRUEFPROGRAMM = os.path.join(os.path.dirname(__file__), 'nachweismappe_pruefen.py')
HERKUNFT_TEXT = dict(EL.HERKUENFTE)
ERFASSUNG_TEXT = dict(EL.ERFASSUNGSARTEN)
KLASSE_TEXT = {k: t for k, t, _ in PR.TAGE_KLASSEN}

GRUND_VERWEIS = 'Baustein verweist auf einen nicht enthaltenen Inhalt'
GRUND_BUCHUNG = 'Baustein verweist auf eine Buchung der Finanzverwaltung (nicht Teil der Mappe)'
GRUND_WURZEL = 'Baustein ist nicht in dieser Mappen-Wurzel'
GRUND_ABHAENGIG = 'ein zugehöriger Baustein nicht offengelegt ist'
GRUND_STUFE = 'ein Stufen-Vorgang nicht zur Offenlegung ausgewählt ist (seine Begründung bleibt zurückgehalten)'
GRUND_STUFE_BAUM = 'Stufen-Vorgang nicht zur Offenlegung ausgewählt (Begründung zurückgehalten)'
GRUND_VERKN = 'eine Verknüpfung nicht bestätigt ist'
GRUND_RUECKFRAGE_TEIL = 'die Begründungen zu Rückfragen nicht enthaltene Einträge betreffen (sie fehlen in der Mappe)'
FREITEXT_NEUTRAL = '[Text nicht in der Mappe – nennt einen nicht enthaltenen Inhalt]'
DATEI_HINWEIS = ('Beigelegte Originaldateien (Nachweise, Fundstellen) werden unverändert weitergegeben. Ihren Inhalt '
                 'und eingebettete Metadaten (z. B. Autor, Bearbeitungsverlauf, Kommentare, Geodaten in Fotos, '
                 'verborgene Ebenen) musst du vor der Weitergabe selbst prüfen – die Mappe prüft nur die Prüfsumme.')

_NUMMER = re.compile(r'\b(?:EL|ER)-\d{4}-\d{4}\b')
_BUCHUNG = re.compile(r'\bB-\d{4}-\d{4}\b')

ANZEIGE_HINWEIS = ('Personen- und Bereichsnamen sowie Benutzernamen sind Anzeigeangaben – nicht über die '
                   'Mappen-Wurzel nachweisbar. Sie stehen in keinem Baustein (sie dürfen umbenannt werden) und werden '
                   'nur auf dem Server durch die linearen Prüfsummen-Ketten gesichert. Nachweisbar ist nur, ob ein '
                   'Eintrag von der internen Person oder von extern stammt („Person-Art“).')
PRUEFAUSSAGEN = (
    ('1. Manifestprüfung (interne Datenintegrität der Mappe)',
     'Jede Datei dieser Mappe passt zu ihrer Zeile in „pruefsummen.sha256“. Das zeigt nur, dass die Mappe seit dem '
     'Erstellen des Manifests nicht verändert wurde. Ein Manifest kann jeder neu berechnen – wer Dateien ändert und das '
     'Manifest neu erzeugt, besteht diese Prüfung ebenfalls. Die SHA-256 des Manifests selbst kann zusätzlich getrennt '
     'übermittelt und verglichen werden.'),
    ('2. Inhalt ↔ Mappen-Wurzel (kryptografischer Nachweis der offengelegten Inhalte)',
     'Für jeden offengelegten Baustein (baum.json: Inhalt, Salz, Pfad) rechnet das Prüfprogramm nach, dass er über '
     'seinen Pfad genau die Mappen-Wurzel des Ankers ergibt. Damit gleicht es die CSV-Dateien, die beigelegten '
     'Nachweis- und Fundstellendateien und die gefilterten Summen ab. Eine Änderung an einer Zeile, einer Datei oder '
     'einer Summe fällt auf, auch wenn das Manifest neu berechnet wurde. Das ist ein Nachweis bezogen auf DIESE Wurzel – '
     'dass die Wurzel echt ist, zeigt erst Prüfung 3.'),
    ('3. Mappen-Wurzel ↔ unabhängige Ankerkopie',
     'Die Wurzel wird mit einer Ankerkopie verglichen, die NICHT aus dieser Mappe stammt (wöchentliche Anker-Mail, '
     'Ablage im MCC). Erst 2 und 3 zusammen zeigen: Die offengelegten Inhalte lagen spätestens am Ankerdatum genau so '
     'vor. Ohne unabhängige Kopie ist nur die innere Stimmigkeit gezeigt – das Prüfprogramm meldet dann „nicht '
     'geprüft“, nie „bestanden“.'),
)
GRENZEN = (
    'Zeitpunkt: Bewiesen ist nur „spätestens am Datum des Ankers so vorhanden“ – frühestens ab dem ersten Anker mit '
    'Mappen-Wurzel, es gibt keine rückwirkende Datierung. Den früheren Schutz durch die linearen Prüfsummen-Ketten zeigt '
    'nur das vollständige Nachrechnen auf dem Server.',
    'Was der Baum verrät: Die Gesamtzahl der Bausteine und die Positionen der offengelegten Blätter sind erkennbar. Aus '
    'mehreren unterschiedlich zusammengestellten Mappen lassen sich Rückschlüsse auf Zahl, Art (über die Reihenfolge) '
    'und Lage ausgeschlossener Bausteine ziehen – nicht auf ihren Inhalt. Ausgeschlossene Bausteine erscheinen nur als '
    'gesalzene Geschwister-Knoten im Pfad; ihre Salze werden nie offengelegt.',
    'Vollständigkeit: nicht nachweisbar. Ein Hash-Baum beweist, dass ein offengelegter Inhalt in der Wurzel steckt – '
    'nicht, dass es keine weiteren Bausteine gibt (etwa einen weiteren Vorgang zu einem Ergebnis oder eine nicht '
    'offengelegte Begründung zu einer Rückfrage); die Liste nicht offengelegter Bausteine in baum.json ist nicht '
    'geschützt. Abgeleitete Angaben (Lizenz, Status, aktive Verknüpfungen, Wert) sind gegen die offengelegten '
    'Bausteine nachgerechnet.',
    'Nicht offengelegte Bausteine enthaltener Inhalte: Verweist ein Baustein auf etwas, das nicht in der Mappe ist '
    '(z. B. einen ersetzten Eintrag, einen nicht enthaltenen Vorgänger, eine Buchung), wird er nicht offengelegt; die '
    'Zeile ist als „nicht bestätigt“ gekennzeichnet. Die Angaben stehen dann nur als Text in der Mappe; Texte, die '
    'einen nicht enthaltenen Inhalt nennen, sind ganz durch „' + FREITEXT_NEUTRAL + '“ ersetzt.',
    'Stufen-Vorgänge (Umstufungen eines Nachweises mit Begründung) sind nur offengelegt, wenn sie ausdrücklich '
    'ausgewählt wurden. Sonst ist die „Stufe laut Anker“ nicht nachrechenbar und die Zeile „teilweise bestätigt“.',
    'Jahresstände: Der Schnappschuss eines Stands ist nur über seine SHA-256 im Baustein verankert. Seine Einzelinhalte '
    'weist die Mappe über die Bausteine der enthaltenen Einträge nach.',
    ANZEIGE_HINWEIS,
    'Richtigkeit: Ob die Angaben stimmen, beweist der Baum nicht (Teil 2). Wer die Datenbank samt Salzen hat, hat ohnehin '
    'die Inhalte.',
)
BEWEISKRAFT = (
    'Ob die Angaben stimmen. Wie belastbar ein Eintrag ist, hängt von seiner Erfassungsart und seinen Nachweisen ab: '
    'zeitlich dokumentiert (zeitgenössisch, mit Umfang) > nachvollziehbar rekonstruiert (aus Spuren, mit Methode) > '
    'geschätzt (nach bestem Wissen).',
    'Ein rückwirkend erfasster Eintrag ist erst ab seinem Festschreiben bzw. dem Datum des ersten Ankers, dessen Wurzel '
    'ihn enthält, gegen Veränderung gesichert – nicht ab dem Datum der Arbeit. Den Abstand zwischen Arbeit und '
    'Festschreiben nennt die Tabelle je Erfassungsart.',
    'Der kalkulatorische Wert ist eine Rechengröße (Aufwand × Satz der genannten Bewertungsversion), keine Bewertung '
    'von Ergebnissen, kein Marktwert, keine Buchung und keine Forderung.',
    'Wie viel Beweiskraft das hat, ist Sache der Gegenseite bzw. einer rechtlichen Bewertung. Die Dokumentation '
    'behauptet sie nicht.',
)


class MappeFehler(EX.ExportFehler):
    pass


# --------------------------------------------------------------------------------------------------------------
# Anker und Grundlage
# --------------------------------------------------------------------------------------------------------------

def anker_mit_wurzel(rt):
    """Anker mit Mappen-Wurzel, neueste zuerst."""
    return (ElAnker.query.filter(ElAnker.rechtstraeger_id == rt.id, ElAnker.wurzel.isnot(None))
            .order_by(ElAnker.datum.desc()).all())


def versandt(a):
    return ElAnkerVersand.query.filter_by(anker_id=a.id).first() is not None


def anker_pos(a):
    return {'eintrag_kette': a.eintrag_nr, 'ergebnis_kette': a.ergebnis_nr, 'bw': a.bw_nr or None,
            'nachweis_bis': a.nachweis_bis, 'stufe_bis': a.stufe_bis}


def _anker(rt, anker_id):
    a = db.session.get(ElAnker, anker_id) if isinstance(anker_id, int) else None
    if a is None or a.rechtstraeger_id != rt.id or a.wurzel is None:
        raise MappeFehler('Bitte einen Anker mit Mappen-Wurzel wählen.')
    return a


def stand_schluessel(js):
    return f'{js.jahr}/{"Z" if js.art == "zwischenstand" else ""}{js.nr}'


def grundlage_schluessel(t):
    return stand_schluessel(t['js']) if t['js'] is not None else f'{t["jahr"]} aktuell'


def quellen(rt, jahr, a):
    """Waehlbare Grundlagen eines Jahres zum Anker a: Staende, die der Anker schon umfasst, dann 'aktuell'."""
    erg = [q for q in EX.quellen(rt, jahr) if q['js'] is None or q['js'].kette_nr <= a.stand_nr]
    return erg


def _teil_aktuell(rt, jahr, pos, a):
    art = 'zwischenstand' if JS.zwischenstand_moeglich(jahr) else 'jahresstand'
    stichtag = min(JS.stichtag_fuer(jahr, art, heute=a.datum), max(a.datum, date(jahr, 1, 1)))
    d = JS.aufbauen(rt, jahr, pos, art, stichtag)
    return {'jahr': jahr, 'js': None, 'daten': d, 'anzeige': JS.anzeige(rt, d), 'aktuell': True,
            'quelle': f'{jahr} · Stand zum Anker, noch nicht eingefroren', 'jetzt': None}


def _letzter_bis(rt, jahr, a):
    liste = [js for js in JS.staende(rt, jahr, 'jahresstand') if js.kette_nr <= a.stand_nr]
    return liste[-1] if liste else None


def grundlage(rt, umfang, jahr, quelle, anker_id, filt=None):
    """Grundlage der Mappe: Teile wie beim Export, aber zu den Positionen des Ankers; danach eingeschraenkt."""
    if umfang not in dict(EX.UMFAENGE):
        raise MappeFehler('Unbekannte Grundlage.')
    a = _anker(rt, anker_id)
    apos = anker_pos(a)
    teile = []
    if umfang == 'jahr':
        if not isinstance(jahr, int) or not 2000 <= jahr <= a.datum.year:
            raise MappeFehler('Bitte ein Jahr bis zum Ankerjahr wählen.')
        if quelle == 'aktuell':
            teile.append(_teil_aktuell(rt, jahr, apos, a))
        else:
            js = None
            if isinstance(quelle, str) and quelle.startswith('stand-') and quelle[6:].isdigit():
                js = db.session.get(ElJahresstand, int(quelle[6:]))
            if js is None or js.rechtstraeger_id != rt.id or js.jahr != jahr:
                raise MappeFehler('Bitte einen eingefrorenen Stand dieses Jahres oder „aktueller Stand“ wählen.')
            if js.kette_nr > a.stand_nr:
                raise MappeFehler('Dieser Stand ist jünger als der gewählte Anker – bitte einen neueren Anker wählen.')
            teile.append(EX._teil_stand(js))
    else:
        erstes = JS.fruehestes_jahr(rt)
        if erstes is None:
            raise MappeFehler('Noch keine Eigenleistungsdaten.')
        for j in range(erstes, max(a.datum.year, erstes) + 1):
            js = _letzter_bis(rt, j, a)
            if js is not None:
                t = EX._teil_stand(js)
                t['jetzt'] = JS.aufbauen(rt, j, apos)
                teile.append(t)
            else:
                t = _teil_aktuell(rt, j, apos, a)
                if not EX._leer(t['daten']):
                    teile.append(t)
    g = {'rt': rt, 'umfang': umfang, 'jahr': jahr if umfang == 'jahr' else None,
         'quelle': quelle if umfang == 'jahr' else None, 'pos': JS.positionen_jetzt(rt), 'anker_pos': apos,
         'anker': a, 'teile': teile, 'heute': EL.heute(), 'filter': _filter_normal(filt)}
    einschraenken(g)
    if not any(t['daten']['eintraege'] or t['daten']['ergebnisse'] for t in g['teile']):
        raise MappeFehler('Die Auswahl enthält keine Einträge und keine Ergebnisse.')
    return g


def _filter_normal(f):
    f = dict(f or {})
    herk = [h for h in (f.get('herkuenfte') or ()) if h in HERKUNFT_TEXT]
    erg = sorted({x for x in (f.get('ergebnisse') or ()) if isinstance(x, str) and re.fullmatch(r'ER-\d{4}-\d{4}', x)})
    von, bis = f.get('von'), f.get('bis')
    if von and bis and von > bis:
        raise MappeFehler('Zeitraum: „von“ liegt nach „bis“.')
    return {'von': von, 'bis': bis, 'herkuenfte': sorted(herk) if herk else sorted(HERKUNFT_TEXT),
            'ergebnisse': erg, 'vorgaenger': bool(f.get('vorgaenger')) and bool(erg)}


def filter_json(f):
    return {'von': f['von'].isoformat() if f['von'] else None, 'bis': f['bis'].isoformat() if f['bis'] else None,
            'herkuenfte': f['herkuenfte'], 'ergebnisse': f['ergebnisse'], 'vorgaenger': f['vorgaenger']}


def filter_text(f):
    teile = []
    if f['von'] or f['bis']:
        teile.append('Zeitraum der Arbeit ' + (f['von'].strftime('%d.%m.%Y') if f['von'] else '…') + ' – '
                     + (f['bis'].strftime('%d.%m.%Y') if f['bis'] else '…'))
    if len(f['herkuenfte']) < len(HERKUNFT_TEXT):
        teile.append('Herkunft: ' + ', '.join(HERKUNFT_TEXT[h] for h in f['herkuenfte']))
    if f['ergebnisse']:
        teile.append('Ergebnisse: ' + ', '.join(f['ergebnisse']) + (' mit Vorgängerkette' if f['vorgaenger'] else ''))
    return '; '.join(teile) or 'keine Einschränkung (alles der Grundlage)'


def filter_text_json(fj):
    """filter_text fuer die gespeicherte Form (Protokoll)."""
    f = dict(fj)
    for k in ('von', 'bis'):
        f[k] = date.fromisoformat(f[k]) if f.get(k) else None
    return filter_text(_filter_normal(f))


def _kette(rt, nummern):
    """Ergebnisnummern samt Vorgaengerkette (ueber vorgaenger_id)."""
    alle = {ER.nummer(er): er for er in ElErgebnis.query.filter_by(rechtstraeger_id=rt.id, status='fest')}
    nach_id = {er.id: n for n, er in alle.items()}
    erg, offen = set(), list(nummern)
    while offen:
        n = offen.pop()
        if n in erg or n not in alle:
            continue
        erg.add(n)
        vor = alle[n].vorgaenger_id
        if vor in nach_id:
            offen.append(nach_id[vor])
    return erg


def einschraenken(g):
    """Schraenkt die Daten jedes Teils auf die Auswahl ein (Zeitraum, Herkuenfte, Ergebnisse). Kennzahlen der Staende
    bleiben unveraendert (sie gelten nur bei ausdruecklich vollstaendigen Summen)."""
    f = g['filter']
    if f['ergebnisse']:
        ziel = _kette(g['rt'], f['ergebnisse']) if f['vorgaenger'] else set(f['ergebnisse'])
    else:
        ziel = None
    gruppen = defaultdict(list)
    for t in g['teile']:
        for e in t['daten']['eintraege']:
            gruppen[e['wurzel']].append(e)
    aktiv_zu = defaultdict(set)
    for t in g['teile']:
        for v in t['daten']['verknuepfungen']:
            if v['zustand'] == 'aktiv' and v['ergebnis']:
                aktiv_zu[next((e['wurzel'] for e in t['daten']['eintraege'] if e['nummer'] == v['eintrag']),
                              None)].add(v['ergebnis'])
    rein = set()
    for w, teile in gruppen.items():
        if teile[0]['herkunft'] not in f['herkuenfte']:
            continue
        if (f['von'] or f['bis']) and not any(
                (not f['bis'] or date.fromisoformat(e['von']) <= f['bis'])
                and (not f['von'] or date.fromisoformat(e['bis']) >= f['von']) for e in teile):
            continue
        if ziel is not None and not (aktiv_zu[w] & ziel):
            continue
        rein.add(w)
    eingeschraenkt = (ziel is not None or f['von'] or f['bis'] or len(f['herkuenfte']) < len(HERKUNFT_TEXT))
    for t in g['teile']:
        d = dict(t['daten'])
        d['eintraege'] = [e for e in d['eintraege'] if e['wurzel'] in rein]
        nummern = {e['nummer'] for e in d['eintraege']}
        verkn_er = {v['ergebnis'] for v in d['verknuepfungen'] if v['eintrag'] in nummern and v['ergebnis']}
        if ziel is not None:
            er_rein = {r['nummer'] for r in d['ergebnisse'] if r['nummer'] in ziel}
        elif eingeschraenkt:
            er_rein = {r['nummer'] for r in d['ergebnisse']
                       if r['nummer'] in verkn_er or ((f['von'] or f['bis'])
                                                      and (not f['von'] or date.fromisoformat(r['datum']) >= f['von'])
                                                      and (not f['bis'] or date.fromisoformat(r['datum']) <= f['bis']))}
        else:
            er_rein = {r['nummer'] for r in d['ergebnisse']}
        d['ergebnisse'] = [r for r in d['ergebnisse'] if r['nummer'] in er_rein]
        d['verknuepfungen'] = [v for v in d['verknuepfungen'] if v['eintrag'] in nummern]
        t['daten'] = d


def titel(g):
    a = g['anker']
    was = 'seit Projektbeginn' if g['umfang'] == 'gesamt' else g['teile'][0]['quelle']
    return f'Nachweismappe {was} (Anker {a.datum.strftime("%d.%m.%Y")})'


# --------------------------------------------------------------------------------------------------------------
# Inhaltsuebersicht (wie EL3b) + Fundstellen-Dateien
# --------------------------------------------------------------------------------------------------------------

def _fundstellen_der_ergebnisse(rt, a, nummern, q=None):
    """[(schluessel, ElFundstelle)] aller Fundstellen dieser Ergebnisse, die es beim Anker gab."""
    q = q or BL.Quelle(rt)
    er_ids = {er.id for er in q.ergebnisse.values() if ER.nummer(er) in nummern}
    erg = []
    for f in sorted(q.fundstellen.values(), key=lambda f: f.id):
        if f.ergebnis_id in er_ids and (BL._fundstelle_glied_nr(q, f) or a.ergebnis_nr + 1) <= a.ergebnis_nr:
            erg.append((q.fundstelle_schluessel(f), f))
    return erg


def uebersicht(g):
    ue = EX.uebersicht(g)
    a = g['anker']
    nummern = {x['nummer'] for x in ue['ergebnisse']}
    dateien = [{'schluessel': k, 'ergebnis': k.rsplit('/F', 1)[0], 'name': f.original_name, 'groesse': f.groesse,
                'sha256': f.sha256}
               for k, f in _fundstellen_der_ergebnisse(g['rt'], a, nummern) if f.art == 'datei']
    ue['fundstellen_dateien'] = dateien
    ue['stufen_vorgaenge'] = _stufen_der_nachweise(g, ue)
    ue['mappe_sha'] = JS.sha(JS.kanonisch({'ue': ue['sha'], 'anker': [a.id, a.wurzel], 'filter': filter_json(
        g['filter']), 'dateien': [[d['schluessel'], d['sha256']] for d in dateien],
        'stufen': [[x['schluessel'], x['id']] for x in ue['stufen_vorgaenge']]}))
    return ue


def _stufen_der_nachweise(g, ue):
    """Stufen-Vorgaenge (bis zum Anker) der Nachweise der Uebersicht -- einzeln zur Offenlegung waehlbar."""
    a, q = g['anker'], BL.Quelle(g['rt'])
    vorgaenge = defaultdict(list)
    for v in JS._stufen_vorgaenge(g['rt']).order_by(ElStufeVorgang.id):
        if v.id <= a.stufe_bis:
            vorgaenge[v.nachweis_id].append(v)
    erg = []
    for gr in ue['gruppen']:
        for n in gr['nachweise']:
            for v in vorgaenge.get(int(n['schluessel'][2:]), []):
                erg.append({'id': v.id, 'schluessel': q.stufe_schluessel(v), 'nachweis': n['schluessel'],
                            'stufe': v.stufe, 'grund': v.grund, 'am': v.am})
    return erg


def auswahl(ue, mit, zweck, bestaetigt, summen, dateien, stufen=()):
    ausw = EX.auswahl(ue, mit, zweck, bestaetigt, summen)
    if len(ausw['zweck'] or '') < ZWECK_MIN:
        raise MappeFehler(f'Bitte den Zweck der Mappe angeben (bei jeder Mappe Pflicht, mindestens {ZWECK_MIN} '
                          'Zeichen; steht nur im Protokoll, nicht in der Mappe).')
    erlaubt = {d['schluessel']: d for d in ue['fundstellen_dateien']
               if 'R:' + d['ergebnis'] in ausw['enthalten']}
    unbekannt = [k for k in (dateien or ()) if k not in erlaubt]
    if unbekannt:
        raise MappeFehler('Fundstellen-Dateien nur zu enthaltenen Ergebnissen beilegen (Auswahl prüfen).')
    ausw['fundstellen_dateien'] = sorted(set(dateien or ()), key=lambda k: list(erlaubt).index(k))
    waehlbar = {x['schluessel']: x for x in ue['stufen_vorgaenge'] if x['nachweis'] in ausw['enthalten']}
    if any(k not in waehlbar for k in (stufen or ())):
        raise MappeFehler('Stufen-Vorgänge nur zu enthaltenen Nachweisen offenlegen (Auswahl prüfen).')
    ausw['stufen'] = {waehlbar[k]['id'] for k in (stufen or ())}
    ausw['stufen_schluessel'] = sorted(set(stufen or ()))
    return ausw


# --------------------------------------------------------------------------------------------------------------
# Offenlegung (P2, Auflage 8.5.1)
# --------------------------------------------------------------------------------------------------------------

class Offenlegung:
    """Welche Bausteine enthaltener Inhalte offengelegt werden und warum andere nicht."""

    def __init__(self, rt, a, q, kandidaten, erlaubt_extra, zurueck=None):
        self.rt, self.a, self.q = rt, a, q
        self.zurueck = dict(zurueck or {})          # {(art, id): (schluessel, grund)} -- bewusst zurueckgehalten
        self.n = a.blatt_anzahl
        self.blaetter = BL.blaetter(rt)
        self.pos = {(b.art, b.bezug_id): b for b in self.blaetter}
        self.inhalt, self.schluessel, self.gruende = {}, {}, {}
        for k in kandidaten:
            s, inh = q.baustein(*k)
            self.schluessel[k], self.inhalt[k] = s, inh
        self.erlaubt = set(self.schluessel.values()) | set(erlaubt_extra)
        for k in kandidaten:
            self.gruende[k] = self._gruende(k)

    def _verweise(self, art, inh):
        """(strukturelle Verweise, sonstiges) -- jeder Verweis = fachlicher Schluessel."""
        v = []
        if art == 'eintrag':
            v += [(inh.get('teil') or {}).get('teil_von'), inh.get('bezug'), inh.get('ersetzt')]
        elif art == 'rueckfrage':
            for x in inh['begruendungen']:
                treffer = _NUMMER.findall(x.get('bezug') or '')
                v += treffer if treffer else ['?']
        elif art in ('nachweis',):
            v.append(inh['eintrag'])
        elif art == 'stufe':
            v.append(inh['nachweis'])
        elif art == 'fundstelle':
            v.append(inh['ergebnis'])
        elif art == 'jahresstand':
            v.append(inh['vorgaenger'])
        elif art == 'bewertung':
            v += [s['satz'] for s in inh['saetze']]
        elif art == 'glied':
            if inh['ereignis'] == 'ergebnis':
                v += [inh['ergebnis']['vorgaenger'], inh['ergebnis']['ersetzt']]
            elif inh['ereignis'] == 'vorgang':
                x = inh['vorgang']
                v += [x['ergebnis'], x['fundstelle']]
                if x['feld'] == 'storniert':
                    v.append(x['wert'])
            elif inh['ereignis'] == 'verknuepfung':
                x = inh['verknuepfung']
                v += [x['eintrag'], x['ergebnis'], x['uebernommen_von']]
            elif inh['ereignis'] == 'widerruf':
                v.append(inh['widerruf']['verknuepfung'])
        text = MB.kanonisch(inh)
        v += _NUMMER.findall(text)
        return [x for x in v if x], bool(_BUCHUNG.search(text)) or bool(inh.get('buchung'))

    def _gruende(self, k):
        g = []
        b = self.pos.get(k)
        if b is None or b.position >= self.n:
            g.append(GRUND_WURZEL)
        verweise, buchung = self._verweise(k[0], self.inhalt[k])
        if buchung:
            g.append(GRUND_BUCHUNG)
        if any(x not in self.erlaubt for x in verweise):
            g.append(GRUND_VERWEIS)
        return g

    def offen(self, k):
        return k in self.gruende and not self.gruende[k]

    def status(self, eigene, abhaengige=(), extra=()):
        """Text der Spalte „Nachweis ueber die Mappen-Wurzel“ in drei Stufen (nie „vollstaendig“): eigene = Baustein
        der Zeile, abhaengige = Bausteine, aus denen abgeleitete Spalten nachgerechnet werden."""
        if not self.offen(eigene):
            return PR.NICHT + '; '.join(self.gruende.get(eigene) or [GRUND_WURZEL])
        gruende = []
        for k in abhaengige:
            if not self.offen(k):
                gruende.append(GRUND_STUFE if k in self.zurueck else GRUND_ABHAENGIG)
        gruende = list(dict.fromkeys(gruende + list(extra)))
        return PR.VOLL if not gruende else PR.TEIL + '; '.join(gruende)

    def baum(self):
        """baum.json: Anker, offengelegte Bausteine mit Inhalt, Salz und Pfad, nicht offengelegte mit Grund. Prueft
        dabei jedes offengelegte Blatt und die Wurzel noch einmal (Abbruch statt fehlerhafter Mappe)."""
        liste = [b.blatt for b in self.blaetter[:self.n]]
        if len(liste) != self.n or MB.wurzel(liste) != self.a.wurzel:
            raise MappeFehler('Die gespeicherten Blätter ergeben nicht die Wurzel des Ankers – Mappe nicht erzeugt. '
                              'Bitte die Prüfseite ansehen.')
        offen, nicht = [], []
        for k in sorted(self.gruende, key=lambda k: (self.pos[k].position if k in self.pos else 10 ** 9, k)):
            art, s = k[0], self.schluessel[k]
            if self.gruende[k]:
                nicht.append({'art': art, 'schluessel': s, 'grund': '; '.join(self.gruende[k])})
                continue
            b = self.pos[k]
            if MB.blatt(b.salz, art, s, self.inhalt[k]) != b.blatt or b.schluessel != s:
                raise MappeFehler(f'Baustein {s} passt nicht zu seinem Blatt – Mappe nicht erzeugt. Bitte die '
                                  'Prüfseite ansehen.')
            offen.append({'position': b.position, 'art': art, 'schluessel': s, 'inhalt': self.inhalt[k],
                          'salz': b.salz, 'pfad': MB.pfad(liste, b.position)})
        for k, (s, grund) in sorted(self.zurueck.items(), key=lambda x: x[1][0]):
            nicht.append({'art': k[0], 'schluessel': s, 'grund': grund})
        return offen, nicht


# --------------------------------------------------------------------------------------------------------------
# Inhalt der Mappe (EINE gefilterte Quelle)
# --------------------------------------------------------------------------------------------------------------

def _t(x):
    return B._utc_text(x)


def _d(x):
    return x.isoformat() if x else None


def _endung(name):
    e = os.path.splitext(name or '')[1].lower()
    return e if re.fullmatch(r'\.[a-z0-9]{1,8}', e or '') else ''


def _freitexte(x, erlaubt, zaehler):
    """Ersetzt jede Zeichenkette, die eine Nummer EL-/ER-JJJJ-NNNN ausserhalb von `erlaubt` oder eine Buchungsnummer
    nennt, vollstaendig durch FREITEXT_NEUTRAL (nur im Paket; die Originaldaten bleiben unveraendert)."""
    if isinstance(x, str):
        if _BUCHUNG.search(x) or any(n not in erlaubt for n in _NUMMER.findall(x)):
            zaehler[0] += 1
            return FREITEXT_NEUTRAL
        return x
    if isinstance(x, dict):
        return {k: _freitexte(v, erlaubt, zaehler) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return type(x)(_freitexte(v, erlaubt, zaehler) for v in x)
    return x


def _nur_enthalten(schluessel, enthalten):
    """Verweis nur nennen, wenn sein Ziel in der Mappe steht -- sonst leer (nichts ausserhalb wird benannt)."""
    return schluessel if schluessel in enthalten else None


def _stufe_bis(nachweis_id, stufe_bis, vorgaenge):
    liste = [v for v in vorgaenge.get(nachweis_id, []) if v.id <= stufe_bis]
    return liste[-1].stufe if liste else None


def mappe_inhalt(g, ue, ausw, erzeugt_am):
    """Alles, woraus die Dateien entstehen: der gefilterte Export-Inhalt (EX.inhalt, Summen, Platzhalter,
    Inhaltsuebersicht) + die Mappenzeilen + baum.json."""
    rt, a, rein = g['rt'], g['anker'], ausw['enthalten']
    inh = EX.inhalt(g, ue, ausw, erzeugt_am)
    inh['titel'] = titel(g)
    q = BL.Quelle(rt)
    punkte = EX.alle_punkte(ue)
    el_von_nr = {EL.nummer(e): e for e in q.eintraege.values()}
    er_von_nr = {ER.nummer(er): er for er in q.ergebnisse.values()}
    personen = {p.id: p for p in ElPerson.query.filter_by(rechtstraeger_id=rt.id)}
    vorgaenge = defaultdict(list)
    for v in JS._stufen_vorgaenge(rt).order_by(ElStufeVorgang.id):
        vorgaenge[v.nachweis_id].append(v)

    # --- Kandidaten (Bausteine enthaltener Inhalte) ---
    kand, extra, zurueck = set(), set(), {}
    zeilen_e, zeilen_n, zeilen_r, zeilen_v = [], [], [], []
    bws = {}
    for t in g['teile']:
        d = t['daten']
        gk = grundlage_schluessel(t)
        bw = d['bewertung']
        if bw:
            bws[bw['nr']] = BW.bewertung_nach_nr(rt, bw['nr'])
        for e in d['eintraege']:
            if 'E:' + e['wurzel'] not in rein:
                continue
            row = el_von_nr[e['nummer']]
            kand.add(('eintrag', row.id))
            extra |= {EL.nummer(x) for x in EL.gruppe(row)}
            if row.begruendungen:
                kand.add(('rueckfrage', row.id))
            zeilen_e.append((t, gk, e, row))
            for n in e['nachweise']:
                if f'N:{n["id"]}' in rein:
                    kand.add(('nachweis', n['id']))
                    for v in vorgaenge.get(n['id'], []):
                        if v.id > a.stufe_bis:
                            continue
                        if v.id in ausw['stufen']:
                            kand.add(('stufe', v.id))
                        else:
                            zurueck[('stufe', v.id)] = (q.stufe_schluessel(v), GRUND_STUFE_BAUM)
                    zeilen_n.append((t, gk, e, n))
        for r in d['ergebnisse']:
            if 'R:' + r['nummer'] in rein:
                zeilen_r.append((t, gk, r))
        for v in d['verknuepfungen']:
            if (v['ergebnis'] and 'R:' + v['ergebnis'] in rein
                    and any(x[2]['nummer'] == v['eintrag'] and x[0] is t for x in zeilen_e)):
                zeilen_v.append((t, gk, v))
    # Ergebnisse: je Nummer der spaeteste Teil (wie EX.inhalt)
    er_letzt = {}
    for t, gk, r in zeilen_r:
        er_letzt[r['nummer']] = (t, gk, r)
    glied_von = {gl.ergebnis_id: gl for gl in q.glieder.values()
                 if gl.ereignis == 'ergebnis' and gl.kette_nr <= a.ergebnis_nr}
    er_vorgaenge = defaultdict(list)
    for gl in q.glieder.values():
        if gl.ereignis == 'vorgang' and gl.kette_nr <= a.ergebnis_nr:
            v = db.session.get(ElErgebnisVorgang, gl.vorgang_id)
            er_vorgaenge[v.ergebnis_id].append(gl)
    fund = {}
    for nummer in er_letzt:
        er = er_von_nr[nummer]
        gl = glied_von.get(er.id)
        if gl is not None:
            kand.add(('glied', gl.id))
        kand |= {('glied', x.id) for x in er_vorgaenge[er.id]}
        for k, f in _fundstellen_der_ergebnisse(rt, a, {nummer}, q):
            kand.add(('fundstelle', f.id))
            fund[k] = f
        extra.add(nummer)
    widerruf_von = defaultdict(list)
    for gl in q.glieder.values():
        if gl.ereignis == 'widerruf' and gl.kette_nr <= a.ergebnis_nr:
            w = db.session.get(ElVerknuepfungWiderruf, gl.widerruf_id)
            widerruf_von[w.verknuepfung_id].append(gl)
    for *_, v in zeilen_v:
        gl = q._glied_von_verkn.get(v['id'])
        if gl is not None and gl.kette_nr <= a.ergebnis_nr:
            kand.add(('glied', gl.id))
            kand |= {('glied', w.id) for w in widerruf_von[v['id']]}
    staende = [js for js in (JS.staende(rt) if g['umfang'] == 'gesamt' else JS.staende(rt, g['teile'][0]['jahr']))
               if js.kette_nr <= a.stand_nr]
    kand |= {('jahresstand', js.id) for js in staende}
    for bw in bws.values():
        kand.add(('bewertung', bw.id))
        kand |= {('stundensatz', x['id']) for x in json.loads(bw.saetze)}
    of = Offenlegung(rt, a, q, kand, extra, zurueck)

    # --- Zeilen ---
    bw_bausteine = {nr: [('bewertung', bw.id)] + [('stundensatz', x['id']) for x in json.loads(bw.saetze)]
                    for nr, bw in bws.items()}
    v_zeilen = []
    aktiv_je = defaultdict(list)
    v_status = {}
    for t, gk, v in zeilen_v:
        gl = q._glied_von_verkn[v['id']]
        k = db.session.get(ElVerknuepfung, v['id'])
        er = er_von_nr[v['ergebnis']]
        abh = [('glied', w.id) for w in widerruf_von[v['id']]] + [
            ('glied', x.id) for x in er_vorgaenge[er.id]
            if db.session.get(ElErgebnisVorgang, x.vorgang_id).feld == 'storniert']
        st = of.status(('glied', gl.id), abh)
        v_status[(gk, v['eintrag'], v['ergebnis'])] = st
        if v['zustand'] == 'aktiv':
            aktiv_je[(gk, v['eintrag'])].append(v['ergebnis'])
        v_zeilen.append({'Glied': f'G{gl.kette_nr}', 'Eintrag': v['eintrag'], 'Ergebnis': v['ergebnis'],
                         'Herkunft': k.herkunft, 'Nachträglich': bool(k.nachtraeglich),
                         'Übernommen von': q._glied_schluessel_verkn(k.uebernommen_von_id), 'Grund': k.grund,
                         'Am (UTC)': _t(k.am), 'Grundlage': gk,
                         'Ergebnis-Kette bis': t['daten']['positionen']['ergebnis_kette'], 'Zustand': v['zustand'],
                         PR.NACHWEIS_SPALTE: st})

    # Beziehungen nur zu Enthaltenem (wie EL3b): eine Verknuepfung, aus der eine andere uebernommen wurde, wird nur
    # genannt, wenn sie selbst in der Mappe steht
    glieder_v = {z['Glied'] for z in v_zeilen}
    for z in v_zeilen:
        z['Übernommen von'] = _nur_enthalten(z['Übernommen von'], glieder_v)

    e_zeilen, mappe_zeilen = [], []
    for t, gk, e, row in zeilen_e:
        v = q.version(row.taetigkeitsart_version_id) if row.taetigkeitsart_version_id else None
        p = personen.get(row.person_id)
        teil = None
        if row.teil_nr is not None:
            teil = {'nr': row.teil_nr, 'anzahl': row.teil_anzahl, 'teil_von': q.el_nr(row.teil_von_id),
                    'gesamt_von': _d(row.gesamt_von), 'gesamt_bis': _d(row.gesamt_bis),
                    'gesamt_minuten': row.gesamt_minuten}
        bw = t['daten']['bewertung']
        cent, satz = BW.wert(row, bws[bw['nr']]) if bw else (None, None)
        tage = PR.abstand_tage(row.bis.isoformat(), _t(row.festgeschrieben_am))
        begr_offen = of.offen(('rueckfrage', row.id)) if row.begruendungen else True
        begr = ([{'pruefung': x.get('pruefung'), 'bezug': x.get('bezug'), 'text': x.get('text')}
                 for x in json.loads(row.begruendungen)] if row.begruendungen and begr_offen else None)
        abh = (bw_bausteine[bw['nr']] if bw else [])
        extra_g = [] if begr_offen else [GRUND_RUECKFRAGE_TEIL]
        verkn = sorted(aktiv_je.get((gk, e['nummer']), []))
        if any(v_status[(gk, e['nummer'], x)] != PR.VOLL for x in verkn):
            extra_g.append(GRUND_VERKN)
        z = {'Eintrag': e['nummer'], 'Gehört zu': e['wurzel'], 'Jahresteil (Angaben)': teil,
             'Art des Zeitraums': row.zeitraum_art, 'Von': e['von'], 'Bis': e['bis'],
             'Uhrzeit von (Minuten ab 0 Uhr)': row.uhr_von, 'Uhrzeit bis (Minuten ab 0 Uhr)': row.uhr_bis,
             'Minuten': e['minuten'], 'Erfassungsart': e['erfassungsart'], 'Umfang belegt': bool(row.umfang_belegt),
             'Quelle': row.quelle, 'Methode': row.methode, 'Schätzgrundlage': row.schaetzgrundlage,
             'Herkunft': e['herkunft'], 'KI-Werkzeug': row.ki_werkzeug, 'KI-Art': row.ki_art,
             'Beitragsart': row.beitragsart, 'Person-Art': p.art if p is not None else None,
             'Tätigkeitsart': (q.art_schluessel(v.taetigkeitsart_id) if v is not None
                               else q.art_schluessel(row.taetigkeitsart_id)),
             'Tätigkeitsart-Version': v.version if v is not None else None,
             'Tätigkeitsart (Namen dieser Version)': json.loads(v.namen) if v is not None else None,
             'Tätigkeit': e['taetigkeit'], 'Aufteilung von Hand': json.loads(row.aufteilung) if row.aufteilung else None,
             'Erfasst am (UTC)': _t(row.erfasst_am), 'Festgeschrieben am (UTC)': _t(row.festgeschrieben_am),
             'Ketten-Nr.': e['kette_nr'], 'Abstand Arbeit → Festschreiben (Tage)': tage,
             'Abstand-Klasse': PR.tage_klasse(tage), 'Begründungen zu Rückfragen': begr, 'Grundlage': gk,
             'BW': f'BW-{bw["nr"]}' if bw else None,
             'Satz (Cent/h)': satz['cent_pro_stunde'] if satz else None, 'Kalk. Wert (Cent)': cent,
             'Verknüpfte Ergebnisse': ', '.join(verkn),
             f'Person ({PR.ANZEIGE})': EX._person(t, e['person_id'], personen),
             f'Bereich ({PR.ANZEIGE})': (t['anzeige']['bereiche'].get(str(e['bereich_id']))
                                          if e['bereich_id'] else None),
             f'Stufe heute ({PR.AUSWAHL})': EX._st(punkte['E:' + e['wurzel']]['heute']),
             f'Ketten-Prüfsumme ({PR.LINEAR})': e['pruefsumme'],
             PR.NACHWEIS_SPALTE: of.status(('eintrag', row.id),
                                           abh + ([('rueckfrage', row.id)] if row.begruendungen and begr_offen else []),
                                           extra_g)}
        e_zeilen.append(z)
        mappe_zeilen.append({'gruppe': e['wurzel'], 'minuten': e['minuten'], 'herkunft': e['herkunft'],
                             'erfassungsart': e['erfassungsart'], 'wert': cent, 'klasse': PR.tage_klasse(tage),
                             'grundlage': gk, 'person': z[f'Person ({PR.ANZEIGE})']})

    n_zeilen, beilagen = [], {}
    gesehen = set()
    nr_datei = 0
    for *_, n in zeilen_n:
        if n['id'] in gesehen:
            continue
        gesehen.add(n['id'])
        row = db.session.get(ElNachweis, n['id'])
        stufen = [('stufe', v.id) for v in vorgaenge.get(row.id, []) if v.id <= a.stufe_bis]
        datei = ''
        if row.art == 'datei':
            pfad = EL.nachweis_pfad_absolut(row) if row.pfad else None
            if pfad and os.path.exists(pfad):
                nr_datei += 1
                datei = f'nachweise/N{nr_datei:02d}{_endung(row.original_name)}'
                beilagen[datei] = pfad
        n_zeilen.append({
            'Nachweis': q.nachweis_schluessel(row), 'Eintrag': q.el_nr(row.eintrag_id), 'Art': row.art,
            'Originalname': row.original_name, 'MIME': row.mime, 'Größe (Byte)': row.groesse, 'SHA-256': row.sha256,
            'Verweis': row.verweis, 'Beschreibung': row.beschreibung, 'Aus der Zeit': bool(row.aus_der_zeit),
            'Stufe beim Hochladen': row.stufe, 'Nachgereicht': bool(row.nachgereicht),
            'Hochgeladen am (UTC)': _t(row.hochgeladen_am),
            'Stufe laut Anker': _stufe_bis(row.id, a.stufe_bis, vorgaenge) or row.stufe,
            f'Stufe heute ({PR.AUSWAHL})': EX._st(punkte[f'N:{row.id}']['heute']), 'Datei in der Mappe': datei,
            PR.NACHWEIS_SPALTE: of.status(('nachweis', row.id), stufen)})

    r_zeilen = []
    for nummer, (t, gk, r) in sorted(er_letzt.items()):
        er = er_von_nr[nummer]
        gl = glied_von.get(er.id)
        sr = r['schutzrecht'] or {}
        fund_keys = [q.fundstelle_schluessel(q.fundstellen_alle[f['id']]) for f in r['fundstellen']]
        abh = ([('glied', x.id) for x in er_vorgaenge[er.id]]
               + [('fundstelle', f.id) for k, f in fund.items() if f.ergebnis_id == er.id])
        r_zeilen.append({
            'Glied': f'G{gl.kette_nr}' if gl is not None else '–', 'Ergebnis': nummer, 'Typ': er.typ,
            'Bezeichnung': er.bezeichnung, 'Version': er.version, 'Datum': _d(er.datum),
            'Beschreibung': er.beschreibung, 'Vorgänger': _nur_enthalten(q.er_nr(er.vorgaenger_id), er_letzt),
            'Ersetzt': _nur_enthalten(q.er_nr(er.ersetzt_id), er_letzt),
            'Korrekturgrund': er.korrektur_grund, 'Schutzrecht-Art': er.sr_art, 'Amt': er.sr_amt,
            'Amt (Text)': er.sr_amt_text, 'Erfasst am (UTC)': _t(er.erfasst_am),
            'Festgeschrieben am (UTC)': _t(er.festgeschrieben_am),
            'Angaben zum': r['angaben_zum'] or t['daten']['stichtag'],
            'Ergebnis-Kette bis': t['daten']['positionen']['ergebnis_kette'],
            'Lizenz': r['lizenz'], 'Lizenz (Text)': r['lizenz_text'], 'Stufe (Angaben zum Datum)': r['stufe'],
            'Schutzrecht-Status': sr.get('sr_status'), 'Aktenzeichen': sr.get('sr_aktenzeichen'),
            'Anmeldedatum': sr.get('sr_anmeldedatum'), 'Erteilungsdatum': sr.get('sr_erteilungsdatum'),
            'Inhaber': sr.get('sr_inhaber'), 'Storniert': bool(r['storniert']),
            'Fundstellen': PR.fundstellen_text(fund_keys), 'Grundlage': gk,
            f'Stufe heute ({PR.AUSWAHL})': EX._st(punkte['R:' + nummer]['heute']),
            PR.NACHWEIS_SPALTE: of.status(('glied', gl.id) if gl is not None else ('glied', 0), abh)})

    f_zeilen = []
    gewaehlt = list(ausw['fundstellen_dateien'])
    for k, f in sorted(fund.items(), key=lambda x: x[1].id):
        datei = ''
        if k in gewaehlt and f.art == 'datei' and f.pfad:
            pfad = ER.fundstelle_pfad_absolut(f)
            if not os.path.exists(pfad):
                raise MappeFehler(f'Fundstellen-Datei {k} fehlt auf dem Server – Mappe nicht erzeugt.')
            datei = f'fundstellen/F{gewaehlt.index(k) + 1:02d}{_endung(f.original_name)}'
            beilagen[datei] = pfad
        f_zeilen.append({
            'Fundstelle': k, 'Ergebnis': q.er_nr(f.ergebnis_id), 'Art': f.art, 'Wert/Adresse': f.wert,
            'Beschreibung': f.beschreibung, 'Dateiname': f.original_name, 'MIME': f.mime, 'Größe (Byte)': f.groesse,
            'SHA-256': f.sha256, 'Nachgetragen': bool(f.nachgetragen), 'Angelegt am (UTC)': _t(f.angelegt_am),
            'Zustand': EX.FUNDSTELLE_ZUSTAND.get(f.art, 'Verweis/Kennung'), 'Datei in der Mappe': datei,
            PR.NACHWEIS_SPALTE: of.status(('fundstelle', f.id))})

    s_zeilen = []
    for js in staende:
        vor = q.staende.get(js.vorgaenger_id) if js.vorgaenger_id else None
        s_zeilen.append({
            'Stand': stand_schluessel(js), 'Jahr': js.jahr, 'Art': js.art, 'Nr.': js.nr, 'Stichtag': _d(js.stichtag),
            'Ketten-Nr.': js.kette_nr, 'Vorgänger': stand_schluessel(vor) if vor is not None else None,
            'Eintragskette bis': js.eintrag_kette_bis, 'Ergebnis-Kette bis': js.ergebnis_kette_bis,
            'BW-Nr.': js.bw_nr, 'Schnappschuss SHA-256': js.schnappschuss_sha,
            'Eingefroren am (UTC)': _t(js.angelegt_am), f'Prüfsumme ({PR.LINEAR})': js.pruefsumme,
            PR.NACHWEIS_SPALTE: of.status(('jahresstand', js.id))})

    bw_zeilen, sv_zeilen, sv_gesehen = [], [], set()
    for nr, bw in sorted(bws.items()):
        saetze = [{'satz': q.sv_schluessel(x['id']), 'taetigkeitsart': q.art_schluessel(x.get('taetigkeitsart_id')),
                   'gueltig_ab': x['gueltig_ab'], 'cent_pro_stunde': x['cent_pro_stunde']}
                  for x in json.loads(bw.saetze)]
        bw_zeilen.append({'Bewertungsversion': f'BW-{nr}', 'Nr.': nr, 'Grund': bw.grund,
                          'Angelegt am (UTC)': _t(bw.angelegt_am), 'Sätze': saetze,
                          PR.NACHWEIS_SPALTE: of.status(('bewertung', bw.id), bw_bausteine[nr][1:])})
        for x in json.loads(bw.saetze):
            if x['id'] in sv_gesehen:
                continue
            sv_gesehen.add(x['id'])
            s = q.saetze[x['id']]
            sv_zeilen.append({'Satzversion': q.sv_schluessel(s.id), 'Nr.': q._sv_nr[s.id],
                              'Tätigkeitsart': q.art_schluessel(s.taetigkeitsart_id), 'Gültig ab': _d(s.gueltig_ab),
                              'Cent pro Stunde': s.cent_pro_stunde, 'Begründung': s.begruendung,
                              'Angelegt am (UTC)': _t(s.angelegt_am),
                              PR.NACHWEIS_SPALTE: of.status(('stundensatz', s.id))})

    # Punkt 1 (Robby 08.12.2026): jede Zeichenkette, die einen nicht enthaltenen Inhalt nennt, ganz ersetzen -- in
    # allen Zeilen und im Export-Inhalt (PDF, Texte, Uebersicht). baum.json bleibt unberuehrt: ein offengelegter
    # Baustein nennt ohnehin nur Enthaltenes.
    zaehler = [0]
    for schl in list(inh):
        if schl not in ('anker', 'titel'):
            inh[schl] = _freitexte(inh[schl], of.erlaubt, zaehler)
    zeilen_alle = {'eintraege.csv': e_zeilen, 'nachweise_pruefsummen.csv': n_zeilen, 'ergebnisse.csv': r_zeilen,
                   'fundstellen.csv': f_zeilen, 'verknuepfungen.csv': v_zeilen, 'jahresstaende.csv': s_zeilen,
                   'bewertung.csv': bw_zeilen, 'saetze.csv': sv_zeilen}
    zeilen_alle = _freitexte(zeilen_alle, of.erlaubt, zaehler)
    mappe_zeilen = _freitexte(mappe_zeilen, of.erlaubt, zaehler)
    offen, nicht = of.baum()
    inh.update({
        'mappe': True, 'anker_mappe': {'datum': a.datum.isoformat(), 'blatt_anzahl': a.blatt_anzahl,
                                       'wurzel': a.wurzel, 'wurzel_verfahren': a.wurzel_verfahren,
                                       'versandt': versandt(a)},
        'filter_text': filter_text(g['filter']),
        'zeilen': zeilen_alle, 'freitexte_ersetzt': zaehler[0],
        'stufen_offengelegt': len(ausw['stufen']), 'stufen_zurueck': len(zurueck),
        'mappe_zeilen': mappe_zeilen, 'beilagen': beilagen,
        'baum': {'format': FORMAT, 'verfahren': MB.VERFAHREN,
                 'anker': {**EA.ausgabe(a)}, 'blaetter': offen, 'nicht_offengelegt': nicht},
        'offengelegt': len(offen), 'nicht_offengelegt': len(nicht),
        'anker': [EA.ausgabe(x) for x in EA.anker(rt) if x.datum <= a.datum][-40:],
    })
    inh['summen_mappe'] = _summen_zeilen(inh, g, mappe_zeilen)
    inh['abstand_matrix'] = _abstand_matrix(mappe_zeilen)
    inh['beteiligte'] = _beteiligte(mappe_zeilen)
    return inh


def _summen_zeilen(inh, g, zeilen):
    """summen.csv: je Teil die Summen des Pakets (EX.inhalt) + Abstand-Klassen; dazu die Gesamtsumme."""
    erg = []
    je = defaultdict(list)
    for z in zeilen:
        je[z['grundlage']].append(z)
    gefiltert = inh['summen_modus'] == 'gefiltert'
    for t, ti in zip(g['teile'], inh['teile'], strict=True):
        gk = grundlage_schluessel(t)
        s = ti['summen']
        if gefiltert:
            ab = PR.summen(je[gk])
        else:
            ab = {k: '' for k in ('bis_30', 'bis_365', 'laenger')}
        erg.append({'zeile': 'Jahresstand' if not ti['aktuell'] else 'noch nicht eingefroren', 'grundlage': gk,
                    'modus': inh['summen_modus'], **{f: s[f] for f in JS.SUMMEN_SCHLUESSEL},
                    'unbekannt_eintraege': s['unbekannt_eintraege'], 'wert_cent': ti['wert_cent'],
                    **{k: ab[k] for k in ('bis_30', 'bis_365', 'laenger')}})
    if inh['summe']:
        s = inh['summe']
        eingefroren = [z for z in erg if z['zeile'] == 'Jahresstand']
        erg.append({'zeile': PR.GESAMTSUMME, 'grundlage': ', '.join(str(j) for j in s['jahre']),
                    'modus': inh['summen_modus'], **{f: s[f] for f in JS.SUMMEN_SCHLUESSEL},
                    'unbekannt_eintraege': s['unbekannt_eintraege'], 'wert_cent': s['wert_cent'],
                    **{k: (sum(z[k] for z in eingefroren) if gefiltert else '') for k in ('bis_30', 'bis_365',
                                                                                           'laenger')}})
    return erg


def _abstand_matrix(zeilen):
    """Minuten eigener Arbeit je Erfassungsart und Abstand-Klasse (16.7)."""
    m = {e: {k: 0 for k, _, _ in PR.TAGE_KLASSEN} for e, _ in EL.ERFASSUNGSARTEN}
    for z in zeilen:
        if z['minuten'] is not None and z['herkunft'] != 'dritter':
            m[z['erfassungsart']][z['klasse']] += z['minuten']
    return m


def _beteiligte(zeilen):
    je = defaultdict(lambda: {'eigen': 0, 'ki': 0, 'dritter': 0, 'unbekannt': 0})
    for z in zeilen:
        x = je[z['person']]
        if z['minuten'] is None:
            x['unbekannt'] += 1
        else:
            x[z['herkunft']] += z['minuten']
    return [{'name': k, **v} for k, v in sorted(je.items())]


# --------------------------------------------------------------------------------------------------------------
# Dateien
# --------------------------------------------------------------------------------------------------------------

def csv_text(datei, zeilen):
    titel_ = PR.kopf(datei)
    return FX._csv([(t, 'text') for t in titel_], [[PR.zelle(z.get(t)) for t in titel_] for z in zeilen])


def summen_csv(inh):
    zeilen = []
    for z in inh['summen_mappe']:
        zeilen.append([z['zeile'], z['grundlage'], z['modus']] + [PR.zelle(z[f]) for f in PR.SUMMEN_FELDER])
    return FX._csv([(t, 'text') for t in PR.SUMMEN_SPALTEN], zeilen)


def anker_csv(inh):
    kopf = ('Datum', 'Einträge Nr.', 'Einträge Prüfsumme', 'Ergebnis-Kette Nr.', 'Ergebnis-Kette Prüfsumme', 'BW',
            'BW Prüfsumme', 'Jahresstände Nr.', 'Jahresstände Prüfsumme', 'Nachgereichte Nachweise bis',
            'Liste Nachweise', 'Stufen-Vorgänge bis', 'Liste Stufen', 'Bausteine', 'Mappen-Wurzel', 'Verfahren')
    felder = ('datum', 'eintrag_nr', 'eintrag_pruefsumme', 'ergebnis_nr', 'ergebnis_pruefsumme', 'bw_nr',
              'bw_pruefsumme', 'stand_nr', 'stand_pruefsumme', 'nachweis_bis', 'nachweis_liste', 'stufe_bis',
              'stufe_liste', 'blatt_anzahl', 'wurzel', 'wurzel_verfahren')
    return FX._csv([(t, 'roh') for t in kopf], [[a.get(f) for f in felder] for a in inh['anker']])


def baum_json(inh):
    return json.dumps(inh['baum'], ensure_ascii=False, sort_keys=True, indent=1) + '\n'


def _absatz(text, einzug=''):
    return EX._umbruch(text, einzug)


def _punkt(text):
    return textwrap.fill(text, width=112, initial_indent='   - ', subsequent_indent='     ', break_long_words=False,
                         break_on_hyphens=False)


def _h(m):
    return EL.stunden(m)


def lies_mich(inh):
    a = inh['anker_mappe']
    z = inh['zaehlung']
    teile = '\n'.join(f'  - {t["quelle"]}' + (f' (Prüfsumme {t["stand"]["pruefsumme"]})' if t['stand'] else '')
                      for t in inh['teile'])
    return f'''{inh["titel"]}
Eigenleistung (kalkulatorisch) – Rechtsträger: {inh["rechtstraeger"]}
Erzeugt: {inh["erzeugt_am"]} (deutsche Zeit)

Diese Mappe belegt Arbeit und daraus entstandene Ergebnisse. Der kalkulatorische Wert misst den Aufwand
(Stunden × Satz der Bewertungsversion), er ist kein Marktwert, keine Buchung und keine Forderung.

Stand: Anker vom {a["datum"]} mit Mappen-Wurzel {a["wurzel"]} ({a["blatt_anzahl"]} Bausteine, Verfahren {a["wurzel_verfahren"]}).
Alle Inhalte sind zu diesem Anker zusammengestellt; später Entstandenes ist nicht enthalten.
Grundlage:
{teile}
Auswahl: {inh["filter_text"]}

{_absatz(("Summen: GEFILTERT – " if inh["summen_modus"] == "gefiltert" else "Summen: VOLLSTÄNDIG – ACHTUNG: ") + inh["summen_hinweis"])}

Inhalt: {z["eintraege"]} Einträge (Jahresteile) in {z["eintragsgruppen"]} Eintragsgruppen, {z["nachweise"]} Nachweise,
{z["ergebnisse"]} Ergebnisse, {z["platzhalter"]} Platzhalter (nicht enthaltene Inhalte, ohne Prüfsumme).
Offengelegte Bausteine: {inh["offengelegt"]}; nicht offengelegte Bausteine enthaltener Inhalte: {inh["nicht_offengelegt"]}.

Was die Prüfung zeigen kann:
{chr(10).join(_punkt(x) for x in PR.AUSSAGEKRAFT)}

So prüfen Sie diese Mappe: Ordner entpacken, darin  python pruefen.py --anker <Ihre Ankerkopie>
(Python 3.9 oder neuer, nur Standardbibliothek, keine Netzverbindung). Einzelheiten: pruefanleitung.txt.

Dateien:
  bericht.pdf                  Übersicht für Menschen – NICHT maschinell geprüft (maßgeblich sind CSV + baum.json)
  pruefanleitung.txt           Prüfanleitung: Teil 1 Datenintegrität, Teil 2 Beweiskraft
  pruefen.py                   Prüfprogramm (offen lesbar)
  baum.json                    offengelegte Bausteine mit Inhalt, Salz und Pfad zur Mappen-Wurzel
  eintraege.csv                enthaltene Einträge (Jahresteile)
  nachweise_pruefsummen.csv    enthaltene Nachweise mit SHA-256; Dateien unter nachweise/ (neutrale Namen)
  ergebnisse.csv               enthaltene Ergebnisse mit Lizenz, Schutzrecht, Fundstellen
  fundstellen.csv              Fundstellen der enthaltenen Ergebnisse; ausgewählte Dateien unter fundstellen/
  verknuepfungen.csv           Verknüpfungen zwischen enthaltenen Einträgen und Ergebnissen
  bewertung.csv, saetze.csv    Bewertungsversion(en) und ihre Sätze
  summen.csv                   Summen je Grundlage, je Erfassungsart, Herkunft und Abstand Arbeit → Festschreiben
  jahresstaende.csv            Jahres-/Zwischenstände bis zum Anker
  anker.csv                    Kettenanker bis zum Anker dieser Mappe
  inhaltsuebersicht.csv        jeder Punkt der Auswahl mit Stufe und ob er enthalten ist
  platzhalter.csv              nicht enthaltene Inhalte, nur Art und Stufe
  pruefsummen.sha256           Manifest (SHA-256 jeder Datei)

{_absatz("Anzeigeangaben: " + ANZEIGE_HINWEIS)}

Vertraulichkeit: Maßgeblich ist die HEUTE geltende Stufe. Was nicht enthalten ist, fehlt in allen Dateien und
erscheint nur als Platzhalter (Art und Stufe, ohne Prüfsumme). Beziehungen zu nicht enthaltenen Inhalten fehlen.
'''


def pruefanleitung(inh):
    a = inh['anker_mappe']
    bsp = next((b for b in inh['baum']['blaetter'] if b['art'] == 'eintrag'),
               inh['baum']['blaetter'][0] if inh['baum']['blaetter'] else None)
    zeilen = [f'Prüfanleitung – {inh["titel"]}', '',
              'TEIL 1 – DATENINTEGRITÄT: was die Prüfung beweist', '',
              _absatz('Was die Prüfung zeigen kann – ausdrücklich zu unterscheiden:'), '']
    zeilen += [_punkt(x) for x in PR.AUSSAGEKRAFT] + ['']
    zeilen += [_absatz('Spalte „' + PR.NACHWEIS_SPALTE + '“ in jeder CSV-Datei: „bestätigt“ = Baustein '
                       'kryptografisch bestätigt und abgeleitete Angaben nachgerechnet; „teilweise bestätigt“ = '
                       'Baustein bestätigt, einzelne Angaben nicht nachrechenbar (Grund steht dabei); „nicht '
                       'bestätigt“ = Baustein nicht offengelegt, die Angaben stehen nur als Text da. Keine der drei '
                       'Stufen sagt etwas über die Vollständigkeit der Auswahl.'), '',
               _absatz('Die drei Prüfungen des Programms:'), '']
    for frage, aussage in PRUEFAUSSAGEN:
        zeilen += [frage, _absatz(aussage, '   '), '']
    zeilen += [
        'Aufruf (im entpackten Ordner):',
        '   python pruefen.py                        Prüfung 1 und 2; Prüfung 3 „nicht geprüft“ (Exit-Code 2)',
        '   python pruefen.py --anker <Datei>        mit Ihrer Ankerkopie: Text der Anker-Mail, .jsonl der',
        '                                            MCC-Ablage oder JSON (Exit-Code 0 = alles bestanden)',
        f'   python pruefen.py --wurzel {a["wurzel"][:12]}… --blattzahl {a["blatt_anzahl"]}',
        '   python pruefen.py --manifest <SHA-256>   Manifest mit einem getrennt erhaltenen Wert vergleichen', '',
        _absatz('Vertrauenswürdige Fassung des Prüfprogramms: Das beigelegte pruefen.py ist offen lesbar. Eine '
                'davon unabhängige Fassung erhalten Sie getrennt von dieser Mappe (Quelltext von OpenMycoNet, Datei '
                f'omn/nachweismappe_pruefen.py, Mappenformat {FORMAT}); vergleichen Sie die SHA-256 beider '
                'Dateien oder prüfen Sie mit der getrennt erhaltenen Fassung.'), '',
        f'Anker dieser Mappe: {a["datum"]}, Mappen-Wurzel {a["wurzel"]}, {a["blatt_anzahl"]} Bausteine, Verfahren '
        f'{a["wurzel_verfahren"]}.', '',
        'Von Hand (am Beispiel eines Blatts) – dasselbe rechnet  python pruefen.py --blatt <Schlüssel>:', '']
    if bsp is not None:
        roh = MB.blatt_bytes(bsp['art'], bsp['schluessel'], bsp['inhalt'])
        zeilen += [
            f'   Baustein: {bsp["art"]} {bsp["schluessel"]}, Position {bsp["position"]} von {a["blatt_anzahl"]}.',
            '   1. Blattinhalt kanonisch: JSON {"v":1,"art":…,"schluessel":…,"inhalt":{…}}, Schlüssel sortiert,',
            '      Trenner „,“ und „:“ ohne Leerzeichen, UTF-8 ohne Umschreibung von Umlauten.',
            f'      Hier {len(roh)} Byte, beginnend mit: {roh[:60].decode("utf-8", "ignore")}…',
            f'   2. Blatt = SHA-256( Byte 00 ‖ Salz (32 Byte aus baum.json) ‖ Blattinhalt ) = '
            f'{MB.blatt(bsp["salz"], bsp["art"], bsp["schluessel"], bsp["inhalt"])}',
            '   3. Mit jedem Pfadknoten (unten zuerst): Knoten = SHA-256( Byte 01 ‖ links ‖ rechts ). Ob der',
            '      Pfadknoten links oder rechts steht, ergibt sich aus Position und Baumgröße (RFC 9162 2.1.3.2).',
            '   4. Das Ergebnis muss die Mappen-Wurzel sein – und diese muss in Ihrer unabhängigen Ankerkopie stehen.',
            '']
    zeilen += ['Grenzen (gehören zu Teil 1):'] + [_punkt(x) for x in GRENZEN] + ['']
    zeilen += ['TEIL 2 – BEWEISKRAFT: was die Prüfung NICHT beweist', '']
    zeilen += [_punkt(x) for x in BEWEISKRAFT] + ['']
    zeilen += ['Abstand Arbeit → Festschreiben (eigene Arbeit, Stunden):']
    zeilen.append('   ' + 'Erfassungsart'.ljust(32) + ''.join(t.ljust(26) for _, t, _ in PR.TAGE_KLASSEN))
    for e, txt in EL.ERFASSUNGSARTEN:
        zeilen.append('   ' + txt.ljust(32) + ''.join(_h(inh['abstand_matrix'][e][k]).ljust(26)
                                                      for k, _, _ in PR.TAGE_KLASSEN))
    zeilen += ['', _absatz('Gezählt in Kalendertagen deutscher Zeit vom letzten Tag der Arbeit („Bis“) bis zum '
                           'Festschreiben. Ein Eintrag gilt erst ab dem Festschreiben als unveränderlich, über die '
                           'Mappen-Wurzel nachweisbar erst ab dem ersten Anker, dessen Wurzel ihn enthält.'), '']
    return '\n'.join(zeilen) + '\n'


def bericht_pdf(inh):
    a = inh['anker_mappe']
    pdf = FX.pdf_basis(inh['titel'], f'{inh["rechtstraeger"]} · erzeugt {inh["erzeugt_am"]} (deutsche Zeit) · '
                                     'kalkulatorisch, keine Buchung', 'Nachweismappe Eigenleistung')
    FX.pdf_absatz(pdf, '**Dieser Bericht wird vom Prüfprogramm nicht maschinell geprüft.** Maßgeblich sind die '
                       'CSV-Dateien und baum.json; sie prüft pruefen.py.', kasten='grau', groesse=8.6)
    if inh['aktuell']:
        FX.pdf_absatz(pdf, '**Aktueller Stand, noch nicht eingefroren** (mindestens ein Teil): durch keinen '
                           'Jahresstand gesichert; gesichert ist der Stand des Ankers.', kasten='rot')
    FX.pdf_absatz(pdf, 'Der kalkulatorische Wert misst den **Aufwand** (Stunden × Satz). Er ist **kein Marktwert** '
                       'eines Ergebnisses, keine Buchung und keine Forderung.', kasten='grau')
    FX.pdf_h2(pdf, 'Stand und Auswahl')
    FX.pdf_absatz(pdf, f'Anker vom {a["datum"]} · Mappen-Wurzel {a["wurzel"][:32]}… · {a["blatt_anzahl"]} Bausteine '
                       f'(Verfahren {a["wurzel_verfahren"]}). Grundlage: '
                       + ' · '.join(t['quelle'] for t in inh['teile']) + f'. Auswahl: {inh["filter_text"]}.',
                  groesse=8.8)
    z = inh['zaehlung']
    FX.pdf_absatz(pdf, f'{z["eintraege"]} Einträge in {z["eintragsgruppen"]} Gruppen, {z["nachweise"]} Nachweise, '
                       f'{z["ergebnisse"]} Ergebnisse, {z["platzhalter"]} Platzhalter. Vertrauliche Inhalte enthalten: '
                       f'{inh["vertraulich_enthalten"]}. Offengelegte Bausteine: {inh["offengelegt"]}, nicht '
                       f'offengelegt (Grund in den CSV-Dateien): {inh["nicht_offengelegt"]}.', groesse=8.8)

    FX.pdf_h2(pdf, EX.summen_ueberschrift(inh))
    FX.pdf_absatz(pdf, ('**Vollständige Stand-Summen – Achtung:** ' if inh['summen_modus'] == 'vollstaendig' else
                        '**Gefilterte Summen:** ') + inh['summen_hinweis'],
                  kasten='rot' if inh['summen_modus'] == 'vollstaendig' else 'grau', groesse=8.2)
    zeilen = []
    for s in inh['summen_mappe']:
        zeilen.append((s['grundlage'] if s['zeile'] != PR.GESAMTSUMME else 'Gesamtsumme eingefrorener Stände',
                       _h(s['gesamt']), _h(s['dokumentiert']), _h(s['rekonstruiert']), _h(s['geschaetzt']),
                       _h(s['ki']), _h(s['dritter']), str(s['unbekannt_eintraege']),
                       B.euro(s['wert_cent']) if s['wert_cent'] not in (None, '') else 'nicht bewertet'))
    FX.pdf_tabelle(pdf, ('Grundlage', 'Gesamt', 'dokum.', 'rekon.', 'gesch.', 'KI', 'Dritte', 'unbek.', 'Wert'),
                   zeilen, (40, 20, 16, 18, 16, 14, 16, 12, 26), rechts=(1, 2, 3, 4, 5, 6, 7, 8), groesse=7.4)
    FX.pdf_absatz(pdf, '„Gesamt“ = eigene Arbeitszeit (eigen + KI-unterstützt); Beiträge Dritter stehen getrennt. '
                       'Einträge mit unbekanntem Umfang zählen nie als 0 h.', groesse=8.2)
    FX.pdf_h2(pdf, 'Abstand Arbeit → Festschreiben (eigene Arbeit)')
    FX.pdf_tabelle(pdf, ('Erfassungsart', *[t for _, t, _ in PR.TAGE_KLASSEN]),
                   [(txt, *[_h(inh['abstand_matrix'][e][k]) for k, _, _ in PR.TAGE_KLASSEN])
                    for e, txt in EL.ERFASSUNGSARTEN], (58, 40, 40, 40), rechts=(1, 2, 3), groesse=7.8)

    bw = inh['zeilen']['bewertung.csv']
    if bw:
        FX.pdf_h2(pdf, 'Bewertung (kalkulatorisch)')
        for x in bw:
            FX.pdf_absatz(pdf, f'**{x["Bewertungsversion"]}** – Grund: {x["Grund"]}', groesse=8.6)
        FX.pdf_tabelle(pdf, ('Satz', 'Tätigkeitsart', 'gültig ab', '€/h', 'Begründung'),
                       [(s['Satzversion'], s['Tätigkeitsart'] or 'einheitlich', s['Gültig ab'],
                         B.euro(s['Cent pro Stunde']), (s['Begründung'] or '')[:90])
                        for s in inh['zeilen']['saetze.csv']], (16, 30, 22, 18, 92), rechts=(3,), groesse=7.6)

    if inh['zeilen']['ergebnisse.csv']:
        FX.pdf_h2(pdf, 'Ergebnisse mit Fundstellen, Lizenzen und Schutzrechten')
        FX.pdf_tabelle(pdf, ('Ergebnis', 'Bezeichnung', 'Datum', 'Lizenz', 'Schutzrecht', 'Fundstellen'),
                       [(r['Ergebnis'] + (' (storniert)' if r['Storniert'] else ''),
                         (r['Bezeichnung'] or '') + (f' {r["Version"]}' if r['Version'] else ''), r['Datum'],
                         r['Lizenz (Text)'] or r['Lizenz'] or '–',
                         ', '.join(x for x in (r['Schutzrecht-Art'], r['Schutzrecht-Status'], r['Aktenzeichen']) if x)
                         or '–', r['Fundstellen'] or '–')
                        for r in inh['zeilen']['ergebnisse.csv']], (24, 46, 18, 30, 30, 30), groesse=7.4)
        extern = [f for f in inh['zeilen']['fundstellen.csv'] if f['Art'] == 'datei_extern']
        if extern:
            FX.pdf_absatz(pdf, 'Externe Dateien – nur Prüfsumme hinterlegt, Inhalt nicht geprüft: '
                               + ', '.join(f['Fundstelle'] for f in extern) + '.', groesse=8.2)

    FX.pdf_h2(pdf, 'Beteiligte (Anzeigeangabe – nicht über die Mappen-Wurzel nachweisbar)')
    FX.pdf_tabelle(pdf, ('Person', 'eigen', 'KI-unterstützt', 'Dritte', 'unbekannt'),
                   [(x['name'], _h(x['eigen']), _h(x['ki']), _h(x['dritter']), str(x['unbekannt']))
                    for x in inh['beteiligte']], (70, 26, 30, 26, 22), rechts=(1, 2, 3, 4), groesse=7.6)
    FX.pdf_absatz(pdf, ANZEIGE_HINWEIS + ' Personen Dritter nur mit Einwilligung namentlich, sonst „'
                  + EX.ANONYM + '“.', groesse=8.2)

    if inh['zeilen']['eintraege.csv']:
        FX.pdf_h2(pdf, 'Einträge (Jahresteile)')
        FX.pdf_tabelle(pdf, ('Nummer', 'Zeitraum', 'Umfang', 'Erfassung', 'Herkunft', 'Tätigkeit'),
                       [(e['Eintrag'], f'{e["Von"]} – {e["Bis"]}', _h(e['Minuten']), e['Erfassungsart'],
                         e['Herkunft'], (e['Tätigkeit'] or '')[:80]) for e in inh['zeilen']['eintraege.csv']],
                       (24, 34, 17, 22, 18, 63), groesse=7.2)
    if inh['platzhalter']:
        FX.pdf_h2(pdf, 'Platzhalter für nicht enthaltene Inhalte')
        FX.pdf_tabelle(pdf, ('', 'Art', 'Stufe heute', 'Hinweis'),
                       [(p['platzhalter'], p['art'], EX._st(p['stufe_heute']), p['hinweis'])
                        for p in inh['platzhalter']], (14, 30, 30, 104), groesse=7.4)

    FX.pdf_h2(pdf, 'Prüfung – Teil 1: Datenintegrität (was die Prüfung beweist)')
    for x in PR.AUSSAGEKRAFT:
        FX.pdf_absatz(pdf, x, kasten='grau', groesse=8.4)
    FX.pdf_absatz(pdf, 'Status je CSV-Zeile: **bestätigt** (Baustein + nachgerechnete Angaben), **teilweise '
                       'bestätigt** (einzelne Angaben nicht nachrechenbar), **nicht bestätigt** (nur Text) – nie eine '
                       'Aussage über Vollständigkeit.', groesse=8.2)
    for frage, aussage in PRUEFAUSSAGEN:
        FX.pdf_absatz(pdf, f'**{frage}:** {aussage}', kasten='gruen', groesse=8.4)
    FX.pdf_absatz(pdf, '**Grenzen:** ' + ' '.join(GRENZEN), kasten='grau', groesse=7.8)
    FX.pdf_h2(pdf, 'Prüfung – Teil 2: Beweiskraft (was die Prüfung nicht beweist)')
    for x in BEWEISKRAFT:
        FX.pdf_absatz(pdf, x, groesse=8.4)
    return bytes(pdf.output())


def dateiname(g):
    tag = g['heute'].isoformat()
    if g['umfang'] == 'gesamt':
        return f'nachweismappe_gesamt_{tag}.zip'
    return f'nachweismappe_{g["teile"][0]["jahr"]}_{tag}.zip'


def paket(inh, erzeugt_am):
    """(zip-bytes, {datei: sha256}, manifest-text). Alle Dateien aus EINEM Inhalt; feste Dateinamen."""
    zeitpunkt = erzeugt_am.astimezone(EX.BERLIN).timetuple()[:6]
    dateien = {'lies_mich.txt': lies_mich(inh).encode('utf-8'),
               'pruefanleitung.txt': pruefanleitung(inh).encode('utf-8'),
               'bericht.pdf': bericht_pdf(inh), 'baum.json': baum_json(inh).encode('utf-8'),
               'summen.csv': summen_csv(inh).encode('utf-8'), 'anker.csv': anker_csv(inh).encode('utf-8'),
               'inhaltsuebersicht.csv': EX.uebersicht_csv(inh).encode('utf-8'),
               'platzhalter.csv': EX.platzhalter_csv(inh).encode('utf-8')}
    for datei, zeilen in inh['zeilen'].items():
        dateien[datei] = csv_text(datei, zeilen).encode('utf-8')
    with open(PRUEFPROGRAMM, 'rb') as f:
        dateien['pruefen.py'] = f.read()
    for name, pfad in inh['beilagen'].items():
        with open(pfad, 'rb') as f:
            dateien[name] = f.read()
    pruef = {name: hashlib.sha256(daten).hexdigest() for name, daten in dateien.items()}
    manifest = ''.join(f'{pruef[n]}  {n}\n' for n in sorted(pruef))
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, 'w') as z:
        for name in sorted(dateien):
            info = zipfile.ZipInfo(name, date_time=zeitpunkt)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, dateien[name])
        z.writestr(zipfile.ZipInfo(PR.MANIFEST, date_time=zeitpunkt), manifest.encode('utf-8'))
    return puffer.getvalue(), pruef, manifest


# --------------------------------------------------------------------------------------------------------------
# Erzeugen + Protokoll
# --------------------------------------------------------------------------------------------------------------

def erzeugen(rt, umfang, jahr, quelle, anker_id, filt, mappe_sha, mit, zweck, bestaetigt, von, summen='gefiltert',
             dateien=(), stufen=()):
    """Wie der Export (EL3b): zuerst die Sperre des Rechtstraegers, dann Grundlage + Uebersicht NEU; geaendert ->
    abgelehnt. Vor dem Erzeugen die interne Pruefung des gewaehlten Ankers (Wurzel aus den Ursprungsdaten); Fehler
    -> keine Mappe. Liefert (zip-bytes, dateiname, mappe); commit macht der Aufrufer."""
    rt = B._sperren(rt)
    g = grundlage(rt, umfang, jahr, quelle, anker_id, filt)
    ue = uebersicht(g)
    if mappe_sha != ue['mappe_sha']:
        raise MappeFehler('Der Inhalt hat sich seit dem Anzeigen der Inhaltsübersicht geändert (neuer Anker, neue '
                          'Stufe o. Ä.). Bitte die Übersicht neu laden und die Auswahl prüfen.')
    ausw = auswahl(ue, mit, zweck, bestaetigt, summen, dateien, stufen)
    q = BL.Quelle(rt)
    fehler, neu = BL.pruefen(rt, q)
    fehler += EA.anker_pruefen_einzeln(rt, g['anker'], neu, {})
    if fehler:
        raise MappeFehler('Die interne Prüfung meldet Fehler an Blättern oder am gewählten Anker – Mappe nicht '
                          f'erzeugt. Bitte die Prüfseite ansehen. ({fehler[0]})')
    erzeugt_am = EL.jetzt()
    inh = mappe_inhalt(g, ue, ausw, erzeugt_am)
    daten, pruef, manifest = paket(inh, erzeugt_am)
    name = dateiname(g)
    t0 = g['teile'][0]
    mappe = ElMappe(
        rechtstraeger_id=rt.id, art='mappe', umfang=umfang, jahr=g['jahr'],
        stand_id=t0['js'].id if umfang == 'jahr' and t0['js'] else None, aktuell=bool(inh['aktuell']),
        titel=inh['titel'][:200], dateiname=name,
        auswahl=JS.kanonisch({'enthalten': sorted(ausw['enthalten']), 'filter': filter_json(g['filter']),
                              'anker': {'datum': g['anker'].datum.isoformat(), 'wurzel': g['anker'].wurzel,
                                        'blatt_anzahl': g['anker'].blatt_anzahl},
                              'fundstellen_dateien': ausw['fundstellen_dateien'],
                              'stufen_offengelegt': ausw['stufen_schluessel'],
                              'freitexte_ersetzt': inh['freitexte_ersetzt'],
                              'offengelegt': inh['offengelegt'], 'nicht_offengelegt': inh['nicht_offengelegt']}),
        uebersicht=JS.kanonisch(EX._protokoll_uebersicht(ue, ausw)), uebersicht_sha=ue['mappe_sha'],
        dateien=JS.kanonisch(pruef), manifest_sha=hashlib.sha256(manifest.encode('utf-8')).hexdigest(),
        paket_sha=hashlib.sha256(daten).hexdigest(), zweck=ausw['zweck'], summen=ausw['summen'],
        vertraulich_anzahl=len(ausw['vertraulich']), vertraulich_bestaetigt=ausw['bestaetigt'],
        platzhalter_anzahl=len(inh['platzhalter']), angelegt_am=erzeugt_am, angelegt_von=von)
    db.session.add(mappe)
    db.session.flush()
    return daten, name, mappe


def protokoll(rt):
    return EX.protokoll(rt, art='mappe')


def protokoll_auswahl(m):
    try:
        return json.loads(m.auswahl)
    except ValueError:
        return {}


def ergebnisse_waehlbar(rt):
    return [(ER.nummer(er), er.bezeichnung, er.version) for er in
            ElErgebnis.query.filter_by(rechtstraeger_id=rt.id, status='fest').order_by(ElErgebnis.jahr,
                                                                                         ElErgebnis.nr)]


def jahre_waehlbar(rt, a):
    erstes = JS.fruehestes_jahr(rt)
    if erstes is None or a is None:
        return []
    return [{'jahr': j, 'quellen': quellen(rt, j, a)} for j in range(max(a.datum.year, erstes), erstes - 1, -1)]


def eintrag_fest(rt, nummer):
    return next((e for e in ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='fest')
                 if EL.nummer(e) == nummer), None)
