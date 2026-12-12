"""eigenleistung_export.py -- Jahres- und Gesamtexport der Eigenleistung, Stufe EL3b (07.12.2026).

Spezifikation V2.2 (Kontrollzentrum 03_Website_Backend/Buchhaltung/Arbeitsleistung) 15.2 + 16.4, Umsetzungsplan EL3
Abschnitt 3.3, Auflagen A3/A10 (heute geltende Stufe), A5 (datei_extern), A6 (ein Zeitpunkt), A9 (paketweiter
Vertraulichkeitsschutz), A11 (Grenzen der Pruefsummen), A12 (interne Integritaet != externer Anker):

- JAHRESEXPORT: Grundlage ist GENAU ein eingefrorener Stand (Jahr + Standnummer bzw. Zwischenstand) -- oder,
  ausdruecklich gewaehlt, „aktueller Stand, noch nicht eingefroren“ (ueberall so beschriftet).
- GESAMTEXPORT seit Projektbeginn: je Jahr der neueste Jahresstand (nie ein Zwischenstand); die Summe entsteht aus
  den Jahresstaenden (nicht neu gerechnet). Aenderungen seit dem letzten Stand und noch nicht eingefrorene Jahre
  stehen als eigene Zeilen daneben und gehen nicht in die Summe ein.
- INHALTSUEBERSICHT vor jedem Export: jede Eintragsgruppe (Eintrag mit allen Jahresteilen), jeder Nachweis, jedes
  Ergebnis mit Stufe damals (im Stand) und heute. Massgeblich fuer Aufnahme/Ausschluss ist die HEUTE geltende Stufe
  (A3/A10); der Schnappschuss wird nie veraendert. Oeffentlich: immer enthalten. Intern: enthalten, abwaehlbar.
  Vertraulich: nur einzeln angehakt, dann Zweck + Bestaetigung Pflicht. Ein Nachweis ist nur enthalten, wenn sein
  Eintrag enthalten ist. Die Uebersicht hat eine Pruefsumme; aendert sich bis zum Erzeugen etwas, wird abgelehnt.
- PAKETWEIT (A9): Erst entsteht EIN gefilterter Inhalt (inhalt()), daraus ALLE Dateien (JSON, CSV, PDF, Anleitung,
  Manifest). Ausgeschlossenes erscheint nur als Platzhalter (P1, P2, ...) mit Pruefsumme -- ohne Nummer, Name,
  Datum, Text, Verknuepfung oder Versionsbeziehung. Beziehungen zu nicht enthaltenen Inhalten (Vorgaenger/Nachfolger,
  Verknuepfungen) werden weggelassen. Aufschluesselungen (Taetigkeitsart, Bereich, Ergebnis) nur ueber enthaltene
  Eintraege; die Stand-Summen bleiben vollstaendig (sie sind der eingefrorene, verankerte Wert) -- daraus ist der
  Gesamtumfang nicht enthaltener Eintraege je Erfassungsart/Herkunft ablesbar, nicht ihr Inhalt (steht im Paket).
  Dateinamen im Paket sind fest, Nachweisdateien liegen nicht bei (nur ihre Pruefsummen), Freitexte der Staende
  (Grund, Veraenderungsliste) und Datenbank-IDs werden nicht ausgegeben.
- Personen Dritter nur mit Einwilligung namentlich, sonst „externer Beitrag (anonymisiert)“.
- Protokoll: je Export eine Zeile el_mappe (art 'export', nie UPDATE/DELETE) + Audit-Log.

Kalkulatorisch: liest nur el_*-Tabellen (plus Bereichsnamen aus den Schnappschuessen), schreibt nur el_mappe.
"""
import hashlib
import io
import json
import textwrap
import zipfile
from collections import defaultdict
from datetime import timezone
from zoneinfo import ZoneInfo

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_anker as EA
from omn import eigenleistung_ergebnisse as ER
from omn import eigenleistung_jahresstand as JS
from omn import finanz_export as FX
from omn.extensions import db
from omn.models import (ElEintrag, ElErgebnis, ElJahresstand, ElMappe, ElNachweis, ElPerson,
                        ElStufeVorgang)

BERLIN = ZoneInfo('Europe/Berlin')
FORMAT = 1
UMFAENGE = (('jahr', 'Jahresexport'), ('gesamt', 'Gesamtexport seit Projektbeginn'))
ZWECK_MIN = 10
STUFE_TEXT = dict(EL.STUFEN)
ANONYM = 'externer Beitrag (anonymisiert)'
AKTUELL_TEXT = 'aktueller Stand, noch nicht eingefroren'
FUNDSTELLE_ZUSTAND = {'datei': 'Datei auf dem Server gespeichert, SHA-256 hinterlegt (nicht im Paket)',
                      'datei_extern': 'externe Datei – nur Prüfsumme hinterlegt, Inhalt nicht geprüft'}
DATEIEN = {
    'jahr': ('lies_mich.txt', 'bericht.pdf', 'inhalt.json', 'inhaltsuebersicht.csv', 'platzhalter.csv',
             'eintraege.csv', 'ergebnisse.csv', 'fundstellen.csv', 'nachweise_pruefsummen.csv', 'jahresstaende.csv',
             'anker.csv', 'pruefsummen.sha256'),
    'gesamt': ('lies_mich.txt', 'bericht.pdf', 'inhalt.json', 'inhaltsuebersicht.csv', 'platzhalter.csv',
               'jahre.csv', 'eintraege.csv', 'ergebnisse.csv', 'fundstellen.csv', 'nachweise_pruefsummen.csv',
               'jahresstaende.csv', 'anker.csv', 'pruefsummen.sha256'),
}
SUMMEN_MODI = (('gefiltert', 'Gefilterte Summen – nur aus enthaltenen Einträgen (Voreinstellung für die Weitergabe)'),
               ('vollstaendig', 'Vollständige Stand-Summen – einschließlich nicht enthaltener Einträge'))
WARNUNG_VOLLSTAENDIG = (
    'Vollständige Stand-Summen: Summen-, Änderungs- und Aufschlüsselungszeilen umfassen auch die nicht enthaltenen '
    'Einträge. Durch Differenzbildung (vollständige Summe minus Summe der enthaltenen Einträge) lassen sich Arbeitszeit '
    'und Wert der nicht enthaltenen – auch vertraulichen – Einträge zusammengefasst erschließen; ist nur ein Eintrag '
    'ausgeschlossen, genau dessen Arbeitszeit und Wert.')
HINWEIS_GEFILTERT = (
    'Gefilterte Summen: Jede Summen-, Änderungs- und Aufschlüsselungszeile dieses Pakets ist nur aus den enthaltenen '
    'Einträgen gebildet. Arbeitszeit und Wert nicht enthaltener Einträge gehen in keine Zahl ein. Die eingefrorenen '
    'Jahresstände selbst bleiben unverändert; ihre vollständigen Summen stehen nicht in diesem Paket. Änderungszeilen '
    'erfassen deshalb nur Änderungen an enthaltenen Einträgen, nicht seit dem Stand neu erfasste Einträge – dafür ist '
    'ein neuer Jahresstand einzufrieren.')
GRENZEN = (
    'Eine Prüfsumme (SHA-256) belegt, dass ein Inhalt unverändert ist, sobald man ihn kennt – sie verrät den Inhalt '
    'nicht und beweist nicht, dass er richtig ist. Nicht enthaltene Einzelinhalte erscheinen nur als Platzhalter OHNE '
    'eigene Prüfsumme (keine Datei-, Inhalts- oder Ketten-Prüfsumme), weil sich kurze oder vorhersagbare Inhalte aus '
    'ihrer Prüfsumme erraten ließen; Nachweise nicht enthaltener Einträge haben keinen eigenen Platzhalter. Erhalten '
    'bleiben nur übergeordnete Prüfsummen (Kettenanker, Prüfsummen der Jahresstände): Sie hängen an allen Inhalten, '
    'auch den nicht enthaltenen, verraten aber keinen davon. Lücken in Eintrags- und Ketten-Nummern zeigen nur, dass es '
    'weitere Einträge gibt (auch anderer Jahre oder Stornierungen).')
PRUEFAUSSAGEN = (
    ('1. Manifestprüfung (interne Datenintegrität)',
     'Jede Datei dieses Pakets passt zu ihrer Zeile in „pruefsummen.sha256“. Das zeigt nur, dass das Paket seit dem '
     'Erstellen des Manifests nicht verändert wurde. Ein Manifest kann jeder neu berechnen – wer Dateien ändert und das '
     'Manifest neu erzeugt, besteht diese Prüfung ebenfalls.'),
    ('2. Externer Ankervergleich',
     'Die Prüfsummen in „anker.csv“ und die Stand-Prüfsummen werden mit einer Ankerkopie verglichen, die unabhängig '
     'von diesem Paket vorliegt (z. B. die wöchentliche Anker-Mail). Stimmen sie überein, sind die ANKERWERTE echt: '
     'Die Kette hatte zum Ankerdatum diesen Stand. Über die übrigen Dateien des Pakets sagt das allein nichts.'),
    ('3. Kryptografischer Nachweis der Verbindung konkreter Exportinhalte zum Anker',
     'Dass bestimmte Einträge, Ergebnisse oder Summen dieses Pakets genau so in die verankerte Kette eingegangen sind, '
     'wird in diesem Paket NICHT kryptografisch nachgewiesen. Ein unveränderter Anker zusammen mit einem neu berechneten '
     'Manifest beweist nicht die Unverändertheit der exportierten Inhalte. Diesen Nachweis (Teilketten-Nachweis) '
     'liefert für die darin offengelegten Inhalte die Nachweismappe mit ihrem Prüfprogramm, nicht dieser Export.'),
)


class ExportFehler(EL.ElFehler):
    pass


def _strengste(stufen, mindestens=None):
    liste = [s for s in stufen if s] + ([mindestens] if mindestens else [])
    return max(liste, key=lambda s: EL.STUFE_STRENGE[s]) if liste else None


def zeit_text(t):
    if t is None:
        return '–'
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(BERLIN).strftime('%d.%m.%Y %H:%M')


def _stunden_csv(minuten):
    return '' if minuten is None else f'{minuten / 60:.2f}'.replace('.', ',')


def _euro_csv(cent):
    return '' if cent is None else f'{cent / 100:.2f}'.replace('.', ',')


# --------------------------------------------------------------------------------------------------------------
# Grundlage: welche Staende
# --------------------------------------------------------------------------------------------------------------

def quellen(rt, jahr):
    """Waehlbare Grundlagen eines Jahresexports: jeder Jahres- und Zwischenstand (neueste zuerst), dann 'aktuell'."""
    erg = [{'schluessel': f'stand-{js.id}', 'text': JS.stand_text(js), 'js': js}
           for js in reversed(JS.staende(rt, jahr))]
    erg.append({'schluessel': 'aktuell', 'text': f'{jahr} · {AKTUELL_TEXT}', 'js': None})
    return erg


def _teil_stand(js):
    return {'jahr': js.jahr, 'js': js, 'daten': JS.daten(js), 'anzeige': JS.anzeige_von(js), 'aktuell': False,
            'quelle': JS.stand_text(js), 'jetzt': None}


def _teil_aktuell(rt, jahr, pos):
    art = 'zwischenstand' if JS.zwischenstand_moeglich(jahr) else 'jahresstand'
    d = JS.aufbauen(rt, jahr, pos, art, JS.stichtag_fuer(jahr, art))
    return {'jahr': jahr, 'js': None, 'daten': d, 'anzeige': JS.anzeige(rt, d), 'aktuell': True,
            'quelle': f'{jahr} · {AKTUELL_TEXT}', 'jetzt': None}


def _leer(d):
    return not d['eintraege'] and not d['ergebnisse']


def grundlage(rt, umfang, jahr=None, quelle=None):
    """Was exportiert wird -- alle Teile zu EINEM Satz Kettenpositionen (A6)."""
    if umfang not in dict(UMFAENGE):
        raise ExportFehler('Unbekannte Exportart.')
    pos = JS.positionen_jetzt(rt)
    teile = []
    if umfang == 'jahr':
        if not isinstance(jahr, int) or not 2000 <= jahr <= 2100:
            raise ExportFehler('Bitte das Jahr wählen.')
        if quelle == 'aktuell':
            t = _teil_aktuell(rt, jahr, pos)
            if _leer(t['daten']):
                raise ExportFehler(f'{jahr}: keine Eigenleistungsdaten.')
            teile.append(t)
        else:
            js = None
            if isinstance(quelle, str) and quelle.startswith('stand-') and quelle[6:].isdigit():
                js = db.session.get(ElJahresstand, int(quelle[6:]))
            if js is None or js.rechtstraeger_id != rt.id or js.jahr != jahr:
                raise ExportFehler('Bitte einen eingefrorenen Stand dieses Jahres oder „aktueller Stand“ wählen.')
            teile.append(_teil_stand(js))
    else:
        erstes = JS.fruehestes_jahr(rt)
        if erstes is None:
            raise ExportFehler('Noch keine Eigenleistungsdaten.')
        for j in range(erstes, max(EL.heute().year, erstes) + 1):
            js = JS.letzter_stand(rt, j)
            if js is not None:
                t = _teil_stand(js)
                t['jetzt'] = JS.aufbauen(rt, j, pos)       # fuer die Zeile „seit dem letzten Stand geaendert“
                teile.append(t)
            else:
                t = _teil_aktuell(rt, j, pos)
                if not _leer(t['daten']):
                    teile.append(t)
        if not teile:
            raise ExportFehler('Noch keine Eigenleistungsdaten.')
    return {'rt': rt, 'umfang': umfang, 'jahr': jahr if umfang == 'jahr' else None,
            'quelle': quelle if umfang == 'jahr' else None, 'pos': pos, 'teile': teile, 'heute': EL.heute()}


def titel(g):
    if g['umfang'] == 'gesamt':
        return 'Gesamtexport seit Projektbeginn'
    t = g['teile'][0]
    return f'Jahresexport {t["quelle"]}'


# --------------------------------------------------------------------------------------------------------------
# Stufen heute (A3/A10) und Inhaltsuebersicht (16.4)
# --------------------------------------------------------------------------------------------------------------

def _nachweise_heute(rt, pos):
    """{eintrag_id: [(nachweis_id, stufe heute)]} -- alle Nachweise bis zu den Positionen (nachgereichte bis
    nachweis_bis), Stufe = letzter Stufen-Vorgang bis stufe_bis, sonst die Anfangsstufe."""
    vorgaenge = {}
    for v in JS._stufen_vorgaenge(rt).filter(ElStufeVorgang.id <= pos['stufe_bis']).order_by(ElStufeVorgang.id):
        vorgaenge[v.nachweis_id] = v.stufe
    erg = defaultdict(list)
    for n in (ElNachweis.query.join(ElEintrag, ElEintrag.id == ElNachweis.eintrag_id)
              .filter(ElEintrag.rechtstraeger_id == rt.id).order_by(ElNachweis.id)):
        if n.nachgereicht and n.id > pos['nachweis_bis']:
            continue
        erg[n.eintrag_id].append((n.id, vorgaenge.get(n.id, n.stufe)))
    return erg


def _ergebnis_heute(er_id, pos, heute):
    er = db.session.get(ElErgebnis, er_id)
    return ER.stand(er, stichtag=heute, bis_glied=pos['ergebnis_kette'])['stufe']


def uebersicht(g):
    """Inhaltsuebersicht: {'gruppen': [...], 'ergebnisse': [...], 'zaehlung', 'sha', 'dateien'}. Jede Eintragsgruppe
    (Wurzel-Nummer) mit ihren Jahresteilen und Nachweisen; Stufe heute einer Gruppe = strengste Stufe aller ihrer
    heutigen Nachweise, mindestens intern (16.4) -- auch Nachweise, die erst nach dem Stand nachgereicht wurden."""
    rt, pos = g['rt'], g['pos']
    je_eintrag = _nachweise_heute(rt, pos)
    id_von_kette = dict(db.session.query(ElEintrag.kette_nr, ElEintrag.id).filter(
        ElEintrag.rechtstraeger_id == rt.id, ElEintrag.status == 'fest').all())
    gruppen, ergebnisse = {}, {}
    for t in g['teile']:
        for e in t['daten']['eintraege']:
            k = 'E:' + e['wurzel']
            gr = gruppen.setdefault(k, {'schluessel': k, 'art': 'eintrag', 'nummer': e['wurzel'], 'teile': [],
                                        'damals_liste': [], 'heute_liste': [], 'nachweise': {},
                                        'taetigkeit': e['taetigkeit'], 'jahre': []})
            gr['teile'].append(e['nummer'])
            gr['jahre'].append(t['jahr'])
            gr['damals_liste'].append(e['stufe'])
            heute_n = dict(je_eintrag.get(id_von_kette.get(e['kette_nr']), []))
            gr['heute_liste'] += list(heute_n.values())
            for n in e['nachweise']:
                nk = f'N:{n["id"]}'
                gr['nachweise'][nk] = {'schluessel': nk, 'art': 'nachweis', 'eintrag': k, 'typ': n['art'],
                                       'name': n['name'] or n['verweis'], 'sha256': n['sha256'],
                                       'damals': n['stufe'], 'heute': heute_n.get(n['id'], n['stufe'])}
        for r in t['daten']['ergebnisse']:
            k = 'R:' + r['nummer']
            x = ergebnisse.setdefault(k, {'schluessel': k, 'art': 'ergebnis', 'id': r['id'], 'nummer': r['nummer'],
                                          'bezeichnung': r['bezeichnung'], 'damals_liste': []})
            x['damals_liste'].append(r['stufe'])
    gruppen_liste = []
    for gr in gruppen.values():
        nachweise = sorted(gr.pop('nachweise').values(), key=lambda n: int(n['schluessel'][2:]))
        gr['nachweise'] = nachweise
        gr['damals'] = _strengste(gr.pop('damals_liste'), 'intern')
        gr['heute'] = _strengste(gr.pop('heute_liste') + [n['heute'] for n in nachweise], 'intern')
        gruppen_liste.append(gr)
    gruppen_liste.sort(key=lambda gr: gr['nummer'])
    ergebnis_liste = []
    for x in sorted(ergebnisse.values(), key=lambda x: x['nummer']):
        x['damals'] = _strengste(x.pop('damals_liste'))
        x['heute'] = _ergebnis_heute(x['id'], pos, g['heute'])
        ergebnis_liste.append(x)
    zaehlung = {art: {s: 0 for s, _ in EL.STUFEN} for art in ('eintrag', 'nachweis', 'ergebnis')}
    for gr in gruppen_liste:
        zaehlung['eintrag'][gr['heute']] += 1
        for n in gr['nachweise']:
            zaehlung['nachweis'][n['heute']] += 1
    for x in ergebnis_liste:
        zaehlung['ergebnis'][x['heute']] += 1
    ue = {'gruppen': gruppen_liste, 'ergebnisse': ergebnis_liste, 'zaehlung': zaehlung,
          'dateien': DATEIEN[g['umfang']]}
    ue['sha'] = JS.sha(JS.kanonisch({
        'umfang': g['umfang'], 'pos': g['pos'],
        'teile': [[t['jahr'], t['js'].id if t['js'] else None, t['js'].pruefsumme if t['js'] else None]
                  for t in g['teile']],
        'gruppen': [[gr['schluessel'], gr['damals'], gr['heute'], gr['teile'],
                     [[n['schluessel'], n['damals'], n['heute']] for n in gr['nachweise']]] for gr in gruppen_liste],
        'ergebnisse': [[x['schluessel'], x['damals'], x['heute']] for x in ergebnis_liste]}))
    return ue


def alle_punkte(ue):
    """Alle waehlbaren Punkte der Uebersicht (Gruppen, Nachweise, Ergebnisse) als {schluessel: punkt}."""
    erg = {}
    for gr in ue['gruppen']:
        erg[gr['schluessel']] = gr
        for n in gr['nachweise']:
            erg[n['schluessel']] = n
    for x in ue['ergebnisse']:
        erg[x['schluessel']] = x
    return erg


def auswahl(ue, mit, zweck=None, bestaetigt=False, summen='gefiltert'):
    """Regeln 16.4: oeffentlich immer, intern + vertraulich nur, wenn in `mit` (die Haken der Uebersicht; intern ist
    dort vorbelegt, vertraulich nie). Nachweis nur mit seinem Eintrag. Vertraulich -> Zweck + Bestaetigung Pflicht."""
    mit = set(mit or ())
    if summen not in dict(SUMMEN_MODI):
        raise ExportFehler('Bitte wählen, wie die Summen gebildet werden.')

    def rein(x):
        return x['heute'] == 'oeffentlich' or x['schluessel'] in mit

    enthalten = set()
    for gr in ue['gruppen']:
        if rein(gr):
            enthalten.add(gr['schluessel'])
            enthalten |= {n['schluessel'] for n in gr['nachweise'] if rein(n)}
    enthalten |= {x['schluessel'] for x in ue['ergebnisse'] if rein(x)}
    punkte = alle_punkte(ue)
    vertraulich = sorted(k for k in enthalten if punkte[k]['heute'] == 'vertraulich')
    zweck = (zweck or '').strip()[:500]
    if vertraulich:
        if len(zweck) < ZWECK_MIN:
            raise ExportFehler(f'Vertrauliche Inhalte gewählt ({len(vertraulich)}): bitte den Zweck der Weitergabe '
                               f'angeben (mindestens {ZWECK_MIN} Zeichen).')
        if not bestaetigt:
            raise ExportFehler('Vertrauliche Inhalte gewählt: bitte ausdrücklich bestätigen, dass sie in dieses '
                               'Paket gehören.')
    return {'enthalten': enthalten, 'vertraulich': vertraulich, 'zweck': zweck or None,
            'bestaetigt': bool(bestaetigt and vertraulich), 'summen': summen}


# --------------------------------------------------------------------------------------------------------------
# Gefilterter Inhalt -- die EINE Quelle aller Dateien des Pakets (A9)
# --------------------------------------------------------------------------------------------------------------

def _person(t, pid, personen):
    p = personen.get(pid)
    if p is not None and (p.art == 'intern' or p.einwilligung_veroeffentlichung):
        return t['anzeige']['personen'].get(str(pid)) or p.name
    return ANONYM


def _summen(zeilen):
    s = {'gesamt': 0, 'eigen': 0, 'ki': 0, 'dritter': 0, **{k: 0 for k in JS.ERFASSUNG_SCHLUESSEL},
         'unbekannt_eintraege': 0, 'wert_cent': 0}
    unbekannt = set()
    for e in zeilen:
        if e['minuten'] is None:
            unbekannt.add(e['wurzel'])
            continue
        s[e['herkunft']] += e['minuten']
        if e['herkunft'] != 'dritter':
            s['gesamt'] += e['minuten']
            s[e['erfassungsart']] += e['minuten']
        s['wert_cent'] += e['wert_cent'] or 0
    s['unbekannt_eintraege'] = len(unbekannt)
    return s


def _gruppiert(zeilen, schluessel):
    erg = defaultdict(list)
    for e in zeilen:
        erg[schluessel(e) or '–'].append(e)
    return [{'name': k, **_summen(v)} for k, v in sorted(erg.items())]


def _stand_meta(js):
    """Nur Kennwerte eines Stands -- ohne Grund und Veraenderungsliste (Freitext/Nummern, A9)."""
    return {'jahr': js.jahr, 'art': js.art, 'nr': js.nr, 'text': JS.stand_text(js),
            'stichtag': js.stichtag.isoformat(), 'kette_nr': js.kette_nr, 'bw': js.bw_nr,
            'angelegt_am': zeit_text(js.angelegt_am), 'schnappschuss_sha256': js.schnappschuss_sha,
            'pruefsumme': js.pruefsumme}


def _anker_liste(g):
    alle = EA.anker(g['rt'])
    if g['umfang'] == 'gesamt':
        return alle
    t = g['teile'][0]
    liste = [a for a in alle if a.datum.year == t['jahr']]
    if t['js'] is not None:                         # der erste Anker, der diesen Stand umfasst
        danach = next((a for a in alle if (a.stand_nr or 0) >= t['js'].kette_nr), None)
    else:
        danach = alle[-1] if alle else None
    if danach is not None and danach not in liste:
        liste.append(danach)
    return liste


def _summen_daten(d, wert_bewertet):
    """Kennzahlen im Format der Schnappschuesse, aus den Zeilen von d gebildet (fuer gefilterte Aenderungszeilen)."""
    s = _summen(d['eintraege'])
    return {'summen': s, 'wert': {'cent': s['wert_cent']} if wert_bewertet else None}


def _gefiltert(d, rein):
    """Daten eines Stands (oder des aktuellen Bestands) beschraenkt auf enthaltene Eintragsgruppen und Ergebnisse --
    die Kennzahlen NEU aus genau diesen Zeilen (Grundlage der gefilterten Aenderungszeile)."""
    eintraege = [e for e in d['eintraege'] if 'E:' + e['wurzel'] in rein]
    nummern = {e['nummer'] for e in eintraege}
    erg = {**d, 'eintraege': eintraege,
           'ergebnisse': [r for r in d['ergebnisse'] if 'R:' + r['nummer'] in rein],
           'verknuepfungen': [v for v in d['verknuepfungen']
                              if v['eintrag'] in nummern and v['ergebnis'] and 'R:' + v['ergebnis'] in rein]}
    erg['kennzahlen'] = _summen_daten(erg, d['kennzahlen']['wert'] is not None)
    return erg


def _aenderung(t, rein, vollstaendig):
    if t['jetzt'] is None:
        return None
    a = (JS.veraenderung(t['daten'], t['jetzt']) if vollstaendig
         else JS.veraenderung(_gefiltert(t['daten'], rein), _gefiltert(t['jetzt'], rein)))
    if not a['anzahl']:
        return None
    return {'anzahl': a['anzahl'], 'minuten': a['minuten'], 'unbekannt_eintraege': a['unbekannt_eintraege'],
            'wert_cent': a['wert_cent']}


NUR_AUSGESCHLOSSEN = 'nur nicht enthaltene Einträge (Kategorie nicht genannt)'


def _aufgeschluesselt(zeilen, schluessel):
    """Aufschluesselung ueber die Summen-Basis. Eine Kategorie, die nur bei nicht enthaltenen Eintraegen vorkommt,
    wird nicht genannt (Sammelzeile)."""
    genannt = {schluessel(e) for e in zeilen if e['enthalten']}
    return _gruppiert(zeilen, lambda e: schluessel(e) if schluessel(e) in genannt else NUR_AUSGESCHLOSSEN)


def inhalt(g, ue, ausw, erzeugt_am):
    """Der gefilterte Inhalt des Pakets. Kein Feld enthaelt etwas Ausgeschlossenes ausser seinem Platzhalter."""
    rt, rein = g['rt'], ausw['enthalten']
    punkte = alle_punkte(ue)
    personen = {p.id: p for p in ElPerson.query.filter_by(rechtstraeger_id=rt.id)}
    platzhalter = []

    vollstaendig = ausw['summen'] == 'vollstaendig'

    def platz(art, x):
        # Nur Art, heutige Stufe und Grund -- KEINE Datei-, Inhalts- oder Ketten-Pruefsumme (erratbar) und kein
        # Bezug zu einem anderen Inhalt (Punkt 2 der Durchsicht EL3b).
        platzhalter.append({'platzhalter': f'P{len(platzhalter) + 1}', 'art': art, 'stufe_heute': x['heute'],
                            'hinweis': ('vertraulich, nicht angehakt' if x['heute'] == 'vertraulich'
                                        else 'intern, abgewählt')})

    # 1) Platzhalter in fester Reihenfolge: Eintragsgruppen, Nachweise ENTHALTENER Eintraege, Ergebnisse. Nachweise
    #    nicht enthaltener Eintraege bekommen keinen eigenen Platzhalter (waere ein Verweis auf den Eintrag).
    for gr in ue['gruppen']:
        if gr['schluessel'] not in rein:
            platz('Eintrag', gr)
    for gr in ue['gruppen']:
        if gr['schluessel'] in rein:
            for n in gr['nachweise']:
                if n['schluessel'] not in rein:
                    platz('Nachweis', n)
    for x in ue['ergebnisse']:
        if x['schluessel'] not in rein:
            platz('Ergebnis', x)

    # 2) Ergebnisse (je Nummer die Angaben aus dem spaetesten Teil), Versionsbeziehungen nur zwischen enthaltenen
    er_daten = {}
    for t in g['teile']:
        for r in t['daten']['ergebnisse']:
            if 'R:' + r['nummer'] in rein:
                er_daten[r['nummer']] = (t, r)
    nummer_von_id = {r['id']: n for n, (_, r) in er_daten.items()}

    # 3) Eintraege (Jahresteile), nur enthaltene; sichtbare Verknuepfungen nur zu enthaltenen Ergebnissen
    eintraege, nachweise, fundstellen, alle_zeilen = [], [], [], []
    for t in g['teile']:
        d = t['daten']
        verkn = defaultdict(list)
        for v in d['verknuepfungen']:
            if v['zustand'] == 'aktiv' and v['ergebnis'] and 'R:' + v['ergebnis'] in rein:
                verkn[v['eintrag']].append(v['ergebnis'])
        for e in d['eintraege']:
            gk = 'E:' + e['wurzel']
            # Summen-Basis: gefiltert nur enthaltene Zeilen, vollstaendig alle (nie mit Text/Nummer im Paket)
            if gk in rein or vollstaendig:
                alle_zeilen.append({
                    'jahr': t['jahr'], 'enthalten': gk in rein, 'wurzel': e['wurzel'], 'minuten': e['minuten'],
                    'herkunft': e['herkunft'], 'erfassungsart': e['erfassungsart'], 'wert_cent': e['wert_cent'],
                    'taetigkeitsart': e['taetigkeitsart'],
                    'bereich': t['anzeige']['bereiche'].get(str(e['bereich_id'])) if e['bereich_id'] else None,
                    'ergebnisse': set(verkn.get(e['nummer'], []))})
            if gk not in rein:
                continue
            gr = punkte[gk]
            eintraege.append({
                'nummer': e['nummer'], 'jahr': t['jahr'], 'quelle': t['quelle'], 'teil': e['teil'],
                'wurzel': e['wurzel'], 'von': e['von'], 'bis': e['bis'], 'minuten': e['minuten'],
                'erfassungsart': e['erfassungsart'], 'herkunft': e['herkunft'],
                'person': _person(t, e['person_id'], personen), 'taetigkeitsart': e['taetigkeitsart'],
                'bereich': t['anzeige']['bereiche'].get(str(e['bereich_id'])) if e['bereich_id'] else None,
                'taetigkeit': e['taetigkeit'], 'stufe_damals': e['stufe'], 'stufe_heute': gr['heute'],
                'wert_cent': e['wert_cent'], 'satz_cent': e['satz_cent'], 'kette_nr': e['kette_nr'],
                'pruefsumme': e['pruefsumme'], 'ergebnisse': sorted(set(verkn.get(e['nummer'], [])))})
            for n in e['nachweise']:
                nk = f'N:{n["id"]}'
                if nk not in rein:
                    continue
                nachweise.append({'eintrag': e['nummer'], 'art': n['art'], 'name': n['name'], 'verweis': n['verweis'],
                                  'sha256': n['sha256'], 'stufe_damals': n['stufe'], 'stufe_heute': punkte[nk]['heute'],
                                  'nachgereicht': n['nachgereicht'], 'aus_der_zeit': n['aus_der_zeit']})

    ergebnisse = []
    for nummer, (t, r) in sorted(er_daten.items()):
        x = punkte['R:' + nummer]
        verknuepft = [e for e in alle_zeilen if nummer in e['ergebnisse']]
        nachfolger = sorted(n for n, (_, r2) in er_daten.items() if r2['vorgaenger_id'] == r['id'])
        sr = r['schutzrecht']
        ergebnisse.append({
            'nummer': nummer, 'quelle': t['quelle'], 'typ': ER.wahl_text(ER.TYPEN, r['typ']),
            'bezeichnung': r['bezeichnung'], 'version': r['version'], 'datum': r['datum'],
            'nach_stichtag': r['nach_stichtag'], 'angaben_zum': r['angaben_zum'],
            'lizenz': r['lizenz_text'] if r['lizenz'] == 'andere' else ER.wahl_text(ER.LIZENZEN, r['lizenz']),
            'stufe_damals': r['stufe'], 'stufe_heute': x['heute'], 'storniert': r['storniert'],
            'vorgaenger': nummer_von_id.get(r['vorgaenger_id']), 'nachfolger': nachfolger,
            'schutzrecht': ({'art': ER.wahl_text(ER.SR_ARTEN, sr['art']),
                             'amt': sr['amt_text'] if sr['amt'] == 'anderes' else ER.wahl_text(ER.AEMTER, sr['amt']),
                             **{f: sr.get(f) for f in ER.SR_FELDER},
                             'status': ER.wahl_text(ER.SR_STATUS, sr.get('sr_status'))} if sr else None),
            'fundstellen': len(r['fundstellen']),
            'sicht': _summen(verknuepft)})
        for f in r['fundstellen']:
            fundstellen.append({'ergebnis': nummer, 'art': f['art'], 'wert': f['wert'], 'name': f['name'],
                                'sha256': f['sha256'],
                                'zustand': FUNDSTELLE_ZUSTAND.get(f['art'], 'Verweis/Kennung')})

    # 4) Teile mit Summen nach dem gewaehlten Modus (Punkt 1 der Durchsicht EL3b):
    #    gefiltert (Voreinstellung) = jede Zahl nur aus enthaltenen Eintraegen; vollstaendig = die Summen des
    #    eingefrorenen Stands (auch nicht Enthaltenes), ausdruecklich gewaehlt und mit Warnung. Die Schnappschuesse
    #    bleiben in beiden Faellen unveraendert.
    teile = []
    for t in g['teile']:
        k = t['daten']['kennzahlen']
        bewertet = k['wert'] is not None
        if vollstaendig:
            summen = {**{s_: k['summen'][s_] for s_ in JS.SUMMEN_SCHLUESSEL},
                      'unbekannt_eintraege': k['summen']['unbekannt_eintraege']}
            wert = k['wert']['cent'] if bewertet else None
        else:
            gef = _summen([e for e in alle_zeilen if e['jahr'] == t['jahr']])
            summen = {s_: gef[s_] for s_ in (*JS.SUMMEN_SCHLUESSEL, 'unbekannt_eintraege')}
            wert = gef['wert_cent'] if bewertet else None
        teile.append({
            'jahr': t['jahr'], 'quelle': t['quelle'], 'aktuell': t['aktuell'],
            'stand': _stand_meta(t['js']) if t['js'] else None,
            'summen': summen, 'wert_cent': wert, 'bw': (t['daten']['bewertung'] or {}).get('nr'),
            'aenderung': _aenderung(t, rein, vollstaendig)})
    eingefroren = [t for t in teile if not t['aktuell']]
    summe = None
    if g['umfang'] == 'gesamt':
        summe = {s_: sum(t['summen'][s_] for t in eingefroren) for s_ in (*JS.SUMMEN_SCHLUESSEL,
                                                                           'unbekannt_eintraege')}
        summe['wert_cent'] = sum(t['wert_cent'] or 0 for t in eingefroren)
        summe['wert_vollstaendig'] = all(t['wert_cent'] is not None for t in eingefroren)
        summe['jahre'] = [t['jahr'] for t in eingefroren]

    # 5) Uebersicht fuer das Paket: Enthaltenes mit Nummer, Ausgeschlossenes nur als Platzhalter
    ue_zeilen = []
    for gr in ue['gruppen']:
        if gr['schluessel'] in rein:
            ue_zeilen.append({'art': 'Eintragsgruppe', 'bezeichnung': gr['nummer'] + (
                f' ({len(gr["teile"])} Jahresteile)' if len(gr['teile']) > 1 else ''), 'stufe_damals': gr['damals'],
                'stufe_heute': gr['heute'], 'enthalten': True})
            for n in gr['nachweise']:
                if n['schluessel'] in rein:
                    ue_zeilen.append({'art': 'Nachweis', 'bezeichnung': f'{n["name"]} (zu {gr["nummer"]})',
                                      'stufe_damals': n['damals'], 'stufe_heute': n['heute'], 'enthalten': True})
    for x in ue['ergebnisse']:
        if x['schluessel'] in rein:
            ue_zeilen.append({'art': 'Ergebnis', 'bezeichnung': f'{x["nummer"]} {x["bezeichnung"]}',
                              'stufe_damals': x['damals'], 'stufe_heute': x['heute'], 'enthalten': True})
    for p in platzhalter:
        ue_zeilen.append({'art': p['art'], 'bezeichnung': f'Platzhalter {p["platzhalter"]}', 'stufe_damals': None,
                          'stufe_heute': p['stufe_heute'], 'enthalten': False})

    staende = ([_stand_meta(js) for js in JS.staende(rt)] if g['umfang'] == 'gesamt'
               else [_stand_meta(js) for js in JS.staende(rt, g['teile'][0]['jahr'])])
    zaehlung_fund = {'datei': sum(f['art'] == 'datei' for f in fundstellen),
                     'datei_extern': sum(f['art'] == 'datei_extern' for f in fundstellen),
                     'verweis': sum(f['art'] not in ('datei', 'datei_extern') for f in fundstellen)}
    return {
        'format': FORMAT, 'umfang': g['umfang'], 'titel': titel(g), 'rechtstraeger': rt.name,
        'erzeugt_am': zeit_text(erzeugt_am), 'aktuell': any(t['aktuell'] for t in teile),
        'vertraulich_enthalten': len(ausw['vertraulich']),
        'summen_modus': ausw['summen'], 'summen_hinweis': WARNUNG_VOLLSTAENDIG if vollstaendig else HINWEIS_GEFILTERT,
        'zaehlung': {'eintraege': len(eintraege), 'eintragsgruppen': len({e['wurzel'] for e in eintraege}),
                     'nachweise': len(nachweise), 'ergebnisse': len(ergebnisse), 'platzhalter': len(platzhalter),
                     'fundstellen': zaehlung_fund},
        'teile': teile, 'summe': summe, 'eintraege': eintraege, 'nachweise': nachweise, 'ergebnisse': ergebnisse,
        'fundstellen': fundstellen, 'platzhalter': platzhalter, 'uebersicht': ue_zeilen,
        'aufschluesselung': {
            'taetigkeitsart': _aufgeschluesselt(alle_zeilen, lambda e: e['taetigkeitsart']),
            'bereich': _aufgeschluesselt(alle_zeilen, lambda e: e['bereich']),
            'ergebnis': [{'name': r['nummer'], **r['sicht']} for r in ergebnisse]},
        'staende': staende, 'anker': [EA.ausgabe(a) for a in _anker_liste(g)],
        'grenzen': GRENZEN, 'pruefaussagen': [{'frage': f, 'aussage': a} for f, a in PRUEFAUSSAGEN],
    }


# --------------------------------------------------------------------------------------------------------------
# Dateien
# --------------------------------------------------------------------------------------------------------------

def _st(s):
    return STUFE_TEXT.get(s, '') if s else ''


def _ja(b):
    return 'ja' if b else 'nein'


def uebersicht_csv(inh):
    kopf = (('Art', 'text'), ('Bezeichnung', 'text'), ('Stufe damals (im Stand)', 'text'), ('Stufe heute', 'text'),
            ('Enthalten', 'text'))
    return FX._csv(kopf, [(z['art'], z['bezeichnung'], _st(z['stufe_damals']), _st(z['stufe_heute']),
                           _ja(z['enthalten'])) for z in inh['uebersicht']])


def platzhalter_csv(inh):
    kopf = (('Platzhalter', 'text'), ('Art', 'text'), ('Stufe heute', 'text'), ('Hinweis', 'text'))
    return FX._csv(kopf, [(p['platzhalter'], p['art'], _st(p['stufe_heute']), p['hinweis'])
                          for p in inh['platzhalter']])


EINTRAG_KOPF = (('Nummer', 'roh'), ('Jahr', 'roh'), ('Grundlage', 'text'), ('Jahresteil', 'text'),
                ('Gehört zu', 'roh'), ('Von', 'roh'), ('Bis', 'roh'), ('Minuten', 'roh'), ('Stunden', 'roh'),
                ('Erfassungsart', 'text'), ('Herkunft', 'text'), ('Person', 'text'), ('Tätigkeitsart', 'text'),
                ('Bereich', 'text'), ('Tätigkeit', 'text'), ('Stufe damals', 'text'), ('Stufe heute', 'text'),
                ('Kalk. Wert (EUR)', 'roh'), ('Satz (EUR/h)', 'roh'), ('Verknüpfte Ergebnisse', 'text'),
                ('Ketten-Nr.', 'roh'), ('Prüfsumme', 'roh'))


def eintraege_csv(inh):
    return FX._csv(EINTRAG_KOPF, [(
        e['nummer'], e['jahr'], e['quelle'], e['teil'] or '', e['wurzel'], e['von'], e['bis'],
        '' if e['minuten'] is None else e['minuten'], _stunden_csv(e['minuten']),
        EL.wahl_text(EL.ERFASSUNGSARTEN, e['erfassungsart']), EL.wahl_text(EL.HERKUENFTE, e['herkunft']),
        e['person'], e['taetigkeitsart'], e['bereich'] or '', e['taetigkeit'], _st(e['stufe_damals']),
        _st(e['stufe_heute']), _euro_csv(e['wert_cent']), _euro_csv(e['satz_cent']), ', '.join(e['ergebnisse']),
        e['kette_nr'], e['pruefsumme']) for e in inh['eintraege']])


def ergebnisse_csv(inh):
    kopf = (('Nummer', 'roh'), ('Grundlage', 'text'), ('Art', 'text'), ('Bezeichnung', 'text'), ('Version', 'text'),
            ('Datum', 'roh'), ('Nach dem Stichtag entstanden', 'text'), ('Lizenz', 'text'), ('Stufe damals', 'text'),
            ('Stufe heute', 'text'), ('Storniert', 'text'), ('Vorgänger', 'roh'), ('Nachfolger', 'text'),
            ('Schutzrecht', 'text'), ('Fundstellen', 'roh'), ('Stunden verknüpft (Sicht)', 'roh'),
            ('Dritte verknüpft (Stunden)', 'roh'), ('Kalk. Wert verknüpft (EUR)', 'roh'))
    zeilen = []
    for r in inh['ergebnisse']:
        sr = r['schutzrecht']
        zeilen.append((r['nummer'], r['quelle'], r['typ'], r['bezeichnung'], r['version'] or '', r['datum'],
                       _ja(r['nach_stichtag']), r['lizenz'], _st(r['stufe_damals']), _st(r['stufe_heute']),
                       _ja(r['storniert']), r['vorgaenger'] or '', ', '.join(r['nachfolger']),
                       (f'{sr["art"]}, {sr["amt"]}, {sr["status"]}' + (f', Az. {sr["sr_aktenzeichen"]}'
                                                                       if sr.get('sr_aktenzeichen') else ''))
                       if sr else '', r['fundstellen'], _stunden_csv(r['sicht']['gesamt']),
                       _stunden_csv(r['sicht']['dritter']), _euro_csv(r['sicht']['wert_cent'])))
    return FX._csv(kopf, zeilen)


def fundstellen_csv(inh):
    kopf = (('Ergebnis', 'roh'), ('Art', 'text'), ('Wert/Adresse', 'text'), ('Dateiname', 'text'),
            ('SHA-256', 'roh'), ('Zustand', 'text'))
    return FX._csv(kopf, [(f['ergebnis'], f['art'], f['wert'] or '', f['name'] or '', f['sha256'] or '',
                           f['zustand']) for f in inh['fundstellen']])


def nachweise_csv(inh):
    kopf = (('Eintrag', 'roh'), ('Art', 'text'), ('Dateiname', 'text'), ('Verweis', 'text'), ('SHA-256', 'roh'),
            ('Stufe damals', 'text'), ('Stufe heute', 'text'), ('Nachgereicht', 'text'), ('Aus der Zeit', 'text'))
    return FX._csv(kopf, [(n['eintrag'], n['art'], n['name'] or '', n['verweis'] or '', n['sha256'] or '',
                           _st(n['stufe_damals']), _st(n['stufe_heute']), _ja(n['nachgereicht']),
                           _ja(n['aus_der_zeit'])) for n in inh['nachweise']])


def staende_csv(inh):
    kopf = (('Jahr', 'roh'), ('Stand', 'text'), ('Stichtag', 'roh'), ('Ketten-Nr.', 'roh'), ('BW', 'roh'),
            ('Eingefroren am', 'roh'), ('Schnappschuss SHA-256', 'roh'), ('Prüfsumme (Kette)', 'roh'))
    return FX._csv(kopf, [(s['jahr'], s['text'], s['stichtag'], s['kette_nr'], f'BW-{s["bw"]}' if s['bw'] else '',
                           s['angelegt_am'], s['schnappschuss_sha256'], s['pruefsumme']) for s in inh['staende']])


def anker_csv(inh):
    kopf = (('Datum', 'roh'), ('Einträge Nr.', 'roh'), ('Einträge Prüfsumme', 'roh'), ('Ergebnis-Kette Nr.', 'roh'),
            ('Ergebnis-Kette Prüfsumme', 'roh'), ('BW', 'roh'), ('BW Prüfsumme', 'roh'), ('Jahresstände Nr.', 'roh'),
            ('Jahresstände Prüfsumme', 'roh'), ('Nachgereichte Nachweise', 'roh'), ('Liste Nachweise', 'roh'),
            ('Stufen-Vorgänge', 'roh'), ('Liste Stufen', 'roh'))
    return FX._csv(kopf, [(a['datum'], a['eintrag_nr'], a['eintrag_pruefsumme'] or '', a['ergebnis_nr'],
                           a['ergebnis_pruefsumme'] or '', a['bw_nr'], a['bw_pruefsumme'] or '', a['stand_nr'],
                           a['stand_pruefsumme'] or '', a['nachweis_anzahl'], a['nachweis_liste'], a['stufe_anzahl'],
                           a['stufe_liste']) for a in inh['anker']])


def summen_zusatz(inh):
    return ('nur enthaltene Einträge' if inh['summen_modus'] == 'gefiltert'
            else 'vollständig, einschließlich nicht enthaltener Einträge')


def summen_ueberschrift(inh):
    """Ueberschrift der Summen -- sagt, ob eingefrorene Staende, der aktuelle (nicht eingefrorene) Stand oder beides
    zugrunde liegen, und wie gebildet wurde."""
    eing = any(not t['aktuell'] for t in inh['teile'])
    akt = any(t['aktuell'] for t in inh['teile'])
    if inh['umfang'] == 'jahr':
        kern = 'Summen des eingefrorenen Stands' if eing else 'Summen des aktuellen, noch nicht eingefrorenen Stands'
    else:
        kern = 'Summen je Jahr – ' + ('eingefrorene Jahresstände und noch nicht eingefrorene Jahre' if eing and akt
                                      else 'eingefrorene Jahresstände' if eing else 'noch nicht eingefrorene Jahre')
    return f'{kern} ({summen_zusatz(inh)})'


def gesamtsumme_text(inh):
    return f'Gesamtsumme der eingefrorenen Jahresstände ({summen_zusatz(inh)})'


JAHRE_KOPF = (('Jahr', 'roh'), ('Zeile', 'text'), ('Stand', 'text'), ('Stunden gesamt (eigen + KI)', 'roh'),
              ('davon zeitlich dokumentiert', 'roh'), ('davon rekonstruiert', 'roh'), ('davon geschätzt', 'roh'),
              ('davon KI-unterstützt', 'roh'), ('Dritte (getrennt)', 'roh'), ('Einträge mit unbekanntem Umfang', 'roh'),
              ('Kalk. Wert (EUR)', 'roh'), ('BW', 'roh'), ('Stand-Prüfsumme', 'roh'))


def _jahr_zeile(jahr, zeile, stand, s, wert, bw, pruef):
    return (jahr, zeile, stand, _stunden_csv(s['gesamt']), _stunden_csv(s['dokumentiert']),
            _stunden_csv(s['rekonstruiert']), _stunden_csv(s['geschaetzt']), _stunden_csv(s['ki']),
            _stunden_csv(s['dritter']), s['unbekannt_eintraege'], _euro_csv(wert), bw, pruef)


def jahre_csv(inh):
    zeilen = []
    for t in inh['teile']:
        if t['aktuell']:
            continue
        st = t['stand']
        zeilen.append(_jahr_zeile(t['jahr'], 'Jahresstand', st['text'], t['summen'], t['wert_cent'],
                                  f'BW-{t["bw"]}' if t['bw'] else 'nicht bewertet', st['pruefsumme']))
    s = inh['summe']
    zeilen.append(_jahr_zeile('', gesamtsumme_text(inh),
                              ', '.join(str(j) for j in s['jahre']), s, s['wert_cent'],
                              '' if s['wert_vollstaendig'] else 'Wert unvollständig (Jahr ohne Bewertung)', ''))
    for t in inh['teile']:
        a = t['aenderung']
        if a:
            zeilen.append(_jahr_zeile(t['jahr'], f'seit dem letzten Stand geändert ({summen_zusatz(inh)}; nicht '
                                                 'in der Gesamtsumme)',
                                      f'{a["anzahl"]} Änderung(en)', {**a['minuten'],
                                                                      'unbekannt_eintraege': a['unbekannt_eintraege']},
                                      (a['wert_cent'][1] or 0) - (a['wert_cent'][0] or 0) if a['wert_cent'] else None,
                                      '', ''))
    for t in inh['teile']:
        if t['aktuell']:
            zeilen.append(_jahr_zeile(t['jahr'], 'noch nicht eingefroren (nicht in der Gesamtsumme)', AKTUELL_TEXT,
                                      t['summen'], t['wert_cent'],
                                      f'BW-{t["bw"]}' if t['bw'] else 'nicht bewertet', ''))
    return FX._csv(JAHRE_KOPF, zeilen)


def inhalt_json(inh):
    return json.dumps(inh, ensure_ascii=False, sort_keys=True, indent=1) + '\n'


def _umbruch(text, einzug=''):
    return textwrap.fill(text, width=112, initial_indent=einzug, subsequent_indent=einzug, break_long_words=False,
                         break_on_hyphens=False)


def lies_mich(inh):
    z = inh['zaehlung']
    teile = '\n'.join(f'  - {t["quelle"]}' + (f' (Prüfsumme {t["stand"]["pruefsumme"]})' if t['stand'] else '')
                      for t in inh['teile'])
    pruef = []
    for a in inh['pruefaussagen']:
        pruef.append(f'{a["frage"]}:\n' + _umbruch(a['aussage'], '   '))
        if a['frage'].startswith('1.'):
            pruef.append('   Manifest prüfen, z. B. unter Linux/macOS:  sha256sum -c pruefsummen.sha256\n'
                         '   unter Windows (PowerShell):  Get-FileHash -Algorithm SHA256 <Datei>')
    pruef = '\n'.join(pruef)
    summen = _umbruch(('Summen: GEFILTERT – ' if inh['summen_modus'] == 'gefiltert' else
                       'Summen: VOLLSTÄNDIG – ACHTUNG: ') + inh['summen_hinweis'])
    grenzen = _umbruch('Grenzen: ' + inh['grenzen'])
    aktuell = ('\nACHTUNG: Mindestens ein Teil ist der AKTUELLE STAND, NOCH NICHT EINGEFROREN. Er kann sich noch '
               'ändern und ist durch keinen Jahresstand gesichert.\n' if inh['aktuell'] else '')
    return f'''{inh["titel"]} – Eigenleistung (kalkulatorisch)
Rechtsträger: {inh["rechtstraeger"]}
Erzeugt: {inh["erzeugt_am"]} (deutsche Zeit)

Grundlage:
{teile}
{aktuell}
{summen}

Inhalt: {z["eintraege"]} Einträge (Jahresteile) in {z["eintragsgruppen"]} Eintragsgruppen, {z["nachweise"]} Nachweise
(nur Prüfsummenliste, keine Dateien), {z["ergebnisse"]} Ergebnisse, {z["platzhalter"]} Platzhalter für nicht
enthaltene Inhalte. Fundstellen: {z["fundstellen"]["datei"]} Datei(en) auf dem Server (SHA-256 hinterlegt),
{z["fundstellen"]["datei_extern"]} externe Datei(en) – nur Prüfsumme hinterlegt, Inhalt nicht geprüft,
{z["fundstellen"]["verweis"]} Verweis(e).

Dateien:
  bericht.pdf                 Übersicht, Summen, Aufschlüsselungen, Ergebnisse, Platzhalter, Prüfhinweise
  inhalt.json                 derselbe Inhalt maschinenlesbar
  inhaltsuebersicht.csv       jeder Punkt mit Stufe damals/heute und ob er enthalten ist
  platzhalter.csv             nicht enthaltene Inhalte, nur Art und Stufe (ohne Prüfsumme)
{"  jahre.csv                   Tabelle je Jahr, Gesamtsumme der eingefrorenen Jahresstände, Änderungen" + chr(10) if inh["umfang"] == "gesamt" else ""}  eintraege.csv               enthaltene Einträge (Jahresteile) mit Nummer und Ketten-Prüfsumme
  ergebnisse.csv              enthaltene Ergebnisse mit Versionsbeziehungen (nur zwischen enthaltenen)
  fundstellen.csv             Fundstellen der enthaltenen Ergebnisse
  nachweise_pruefsummen.csv   enthaltene Nachweise mit SHA-256 (Dateien liegen nicht bei)
  jahresstaende.csv           Jahres-/Zwischenstände mit Prüfsummen
  anker.csv                   externe Kettenanker des Zeitraums
  pruefsummen.sha256          SHA-256 jeder Datei dieses Pakets (Manifest)

Vertraulichkeit: Maßgeblich ist die HEUTE geltende Stufe (öffentlich – intern – vertraulich); die eingefrorenen
Stände bleiben unverändert und nennen die damalige Stufe. Was nicht enthalten ist, fehlt in allen Dateien und
erscheint nur als Platzhalter (Art und Stufe, ohne Prüfsumme). Beziehungen zu nicht enthaltenen Inhalten sind
weggelassen.

Nachprüfen – drei Aussagen, die ausdrücklich zu unterscheiden sind:
{pruef}

{grenzen}

Der kalkulatorische Wert misst den Aufwand (Stunden × Satz der Bewertungsversion BW-n). Er ist nicht der Marktwert
eines Ergebnisses, keine Buchung und keine Forderung.
'''


def _h(m):
    return EL.stunden(m)


def bericht_pdf(inh):
    pdf = FX.pdf_basis(f'Eigenleistung – {inh["titel"]}',
                       f'{inh["rechtstraeger"]} · erzeugt {inh["erzeugt_am"]} (deutsche Zeit) · kalkulatorisch, '
                       'keine Buchung', 'Eigenleistung (kalkulatorisch)')
    if inh['aktuell']:
        FX.pdf_absatz(pdf, '**Aktueller Stand, noch nicht eingefroren** (mindestens ein Teil): kann sich noch ändern '
                           'und ist durch keinen Jahresstand gesichert.', kasten='rot')
    FX.pdf_absatz(pdf, 'Der kalkulatorische Wert misst den Aufwand (Stunden × Satz). Er ist nicht der Marktwert '
                       'eines Ergebnisses, keine Buchung und keine Forderung.', kasten='grau')
    z = inh['zaehlung']
    FX.pdf_h2(pdf, 'Inhalt und Vertraulichkeit')
    FX.pdf_absatz(pdf, f'{z["eintraege"]} Einträge (Jahresteile) in {z["eintragsgruppen"]} Gruppen, {z["nachweise"]} '
                       f'Nachweise (nur Prüfsummen), {z["ergebnisse"]} Ergebnisse, {z["platzhalter"]} Platzhalter. '
                       f'Vertrauliche Inhalte enthalten: {inh["vertraulich_enthalten"]}. Maßgeblich ist die heute '
                       'geltende Stufe; die eingefrorenen Stände bleiben unverändert. Nicht Enthaltenes erscheint nur '
                       'als Platzhalter (Art und Stufe, ohne Prüfsumme); Beziehungen zu ihm sind weggelassen.')
    FX.pdf_absatz(pdf, f'Fundstellen: {z["fundstellen"]["datei"]} Datei(en) auf dem Server (SHA-256 hinterlegt) · '
                       f'{z["fundstellen"]["datei_extern"]} externe Datei(en) – nur Prüfsumme hinterlegt, Inhalt nicht '
                       f'geprüft · {z["fundstellen"]["verweis"]} Verweis(e).', groesse=8.8)

    FX.pdf_h2(pdf, summen_ueberschrift(inh))
    FX.pdf_absatz(pdf, ('**Vollständige Stand-Summen – Achtung:** ' if inh['summen_modus'] == 'vollstaendig' else
                        '**Gefilterte Summen:** ') + inh['summen_hinweis'],
                  kasten='rot' if inh['summen_modus'] == 'vollstaendig' else 'grau', groesse=8.4)
    zeilen = []
    for t in inh['teile']:
        s = t['summen']
        zeilen.append((t['quelle'], _h(s['gesamt']), _h(s['dokumentiert']), _h(s['rekonstruiert']),
                       _h(s['geschaetzt']), _h(s['ki']), _h(s['dritter']), str(s['unbekannt_eintraege']),
                       B.euro(t['wert_cent']) if t['wert_cent'] is not None else 'nicht bewertet',
                       f'BW-{t["bw"]}' if t['bw'] else '–'))
    if inh['summe']:
        s = inh['summe']
        zeilen.append(('Gesamtsumme der eingefrorenen Jahresstände', _h(s['gesamt']), _h(s['dokumentiert']),
                       _h(s['rekonstruiert']), _h(s['geschaetzt']), _h(s['ki']), _h(s['dritter']),
                       str(s['unbekannt_eintraege']),
                       B.euro(s['wert_cent']) + ('' if s['wert_vollstaendig'] else ' (unvollst.)'), ''))
        for t in inh['teile']:
            a = t['aenderung']
            if a:
                m = a['minuten']
                zeilen.append((f'{t["jahr"]}: seit dem letzten Stand geändert ({a["anzahl"]}), nicht in der '
                               'Gesamtsumme',
                               _h(m['gesamt']), _h(m['dokumentiert']), _h(m['rekonstruiert']), _h(m['geschaetzt']),
                               _h(m['ki']), _h(m['dritter']), str(a['unbekannt_eintraege']), '', ''))
    FX.pdf_tabelle(pdf, ('Grundlage', 'Gesamt', 'dokum.', 'rekon.', 'gesch.', 'KI', 'Dritte', 'unbek.', 'Wert', 'BW'),
                   zeilen, (34, 19, 13, 19, 13, 12, 13, 13, 24, 12), rechts=(1, 2, 3, 4, 5, 6, 7, 8), groesse=7.4)
    FX.pdf_absatz(pdf, '„Gesamt“ = eigene Arbeitszeit (eigen + KI-unterstützt); Beiträge Dritter stehen getrennt. '
                       'Einträge mit unbekanntem Umfang zählen nie als 0 h.'
                  + (' Noch nicht eingefrorene Jahre und Änderungen seit dem letzten Stand gehen nicht in die '
                     'Gesamtsumme der eingefrorenen Jahresstände ein.' if inh['summe'] else ''), groesse=8.4)

    zusatz = summen_zusatz(inh)
    for titel_, schluessel in ((f'Aufschlüsselung nach Tätigkeitsart ({zusatz})', 'taetigkeitsart'),
                               (f'Aufschlüsselung nach Bereich ({zusatz})', 'bereich'),
                               (f'Ergebnis als Sicht ({zusatz}; keine Summe über Ergebnisse)', 'ergebnis')):
        liste = inh['aufschluesselung'][schluessel]
        if not liste:
            continue
        FX.pdf_h2(pdf, titel_)
        FX.pdf_tabelle(pdf, ('', 'Gesamt', 'Dritte', 'unbek.', 'Wert'),
                       [(x['name'], _h(x['gesamt']), _h(x['dritter']), str(x['unbekannt_eintraege']),
                         B.euro(x['wert_cent'])) for x in liste], (90, 24, 24, 14, 26), rechts=(1, 2, 3, 4))

    if inh['ergebnisse']:
        FX.pdf_h2(pdf, 'Ergebnisse')
        FX.pdf_tabelle(pdf, ('Nummer', 'Bezeichnung', 'Datum', 'Lizenz', 'Stufe (damals / heute)', 'Vorgänger'),
                       [(r['nummer'] + (' (storniert)' if r['storniert'] else ''),
                         r['bezeichnung'] + (f' {r["version"]}' if r['version'] else ''), r['datum'], r['lizenz'],
                         f'{_st(r["stufe_damals"])} / {_st(r["stufe_heute"])}', r['vorgaenger'] or '–')
                        for r in inh['ergebnisse']], (25, 52, 18, 32, 30, 21), groesse=7.6)
    if inh['eintraege']:
        FX.pdf_h2(pdf, 'Einträge (Jahresteile)')
        FX.pdf_tabelle(pdf, ('Nummer', 'Zeitraum', 'Umfang', 'Erfassung', 'Herkunft', 'Tätigkeit'),
                       [(e['nummer'], f'{e["von"]} – {e["bis"]}', _h(e['minuten']),
                         EL.wahl_text(EL.ERFASSUNGSARTEN, e['erfassungsart']).split(' ')[-1],
                         EL.wahl_text(EL.HERKUENFTE, e['herkunft']).replace('Eigene Arbeitsleistung', 'eigen'),
                         (e['taetigkeit'] or '')[:90]) for e in inh['eintraege']],
                       (24, 34, 17, 22, 26, 55), groesse=7.2)
    if inh['platzhalter']:
        FX.pdf_h2(pdf, 'Platzhalter für nicht enthaltene Inhalte')
        FX.pdf_tabelle(pdf, ('', 'Art', 'Stufe heute', 'Hinweis'),
                       [(p['platzhalter'], p['art'], _st(p['stufe_heute']), p['hinweis'])
                        for p in inh['platzhalter']], (14, 30, 30, 104), groesse=7.4)
    FX.pdf_h2(pdf, 'Nachprüfen: drei Aussagen, ausdrücklich zu unterscheiden')
    for a in inh['pruefaussagen']:
        FX.pdf_absatz(pdf, f'**{a["frage"]}:** {a["aussage"]}',
                      kasten='rot' if a['frage'].startswith('3.') else 'gruen')
    FX.pdf_absatz(pdf, '**Grenzen:** ' + inh['grenzen'], groesse=8.4, kasten='grau')
    if inh['anker']:
        FX.pdf_tabelle(pdf, ('Anker vom', 'Einträge', 'Ergebnis-Kette', 'Jahresstände', 'BW'),
                       [(a['datum'], f'Nr. {a["eintrag_nr"]} {(a["eintrag_pruefsumme"] or "")[:16]}',
                         f'Nr. {a["ergebnis_nr"]} {(a["ergebnis_pruefsumme"] or "")[:16]}',
                         f'Nr. {a["stand_nr"]} {(a["stand_pruefsumme"] or "")[:16]}', f'BW-{a["bw_nr"]}' if a['bw_nr']
                         else '–') for a in inh['anker'][-40:]], (22, 46, 46, 46, 18), groesse=7)
    return bytes(pdf.output())


def dateiname(g):
    tag = g['heute'].isoformat()                       # Kalendertag deutscher Zeit
    if g['umfang'] == 'gesamt':
        return f'eigenleistung_gesamt_{tag}.zip'
    t = g['teile'][0]
    if t['js'] is None:
        return f'eigenleistung_{t["jahr"]}_aktuell_{tag}.zip'
    js = t['js']
    return f'eigenleistung_{js.jahr}_{"zwischenstand" if js.art == "zwischenstand" else "stand"}{js.nr}.zip'


def paket(inh, erzeugt_am):
    """(zip-bytes, {datei: sha256}, manifest-text). Alle Dateien aus EINEM Inhalt; feste Dateinamen."""
    zeitpunkt = erzeugt_am.astimezone(BERLIN).timetuple()[:6]
    dateien = {'lies_mich.txt': lies_mich(inh).encode('utf-8'), 'bericht.pdf': bericht_pdf(inh),
               'inhalt.json': inhalt_json(inh).encode('utf-8'),
               'inhaltsuebersicht.csv': uebersicht_csv(inh).encode('utf-8'),
               'platzhalter.csv': platzhalter_csv(inh).encode('utf-8'),
               'eintraege.csv': eintraege_csv(inh).encode('utf-8'),
               'ergebnisse.csv': ergebnisse_csv(inh).encode('utf-8'),
               'fundstellen.csv': fundstellen_csv(inh).encode('utf-8'),
               'nachweise_pruefsummen.csv': nachweise_csv(inh).encode('utf-8'),
               'jahresstaende.csv': staende_csv(inh).encode('utf-8'), 'anker.csv': anker_csv(inh).encode('utf-8')}
    if inh['umfang'] == 'gesamt':
        dateien['jahre.csv'] = jahre_csv(inh).encode('utf-8')
    pruef = {name: hashlib.sha256(daten).hexdigest() for name, daten in dateien.items()}
    manifest = ''.join(f'{pruef[n]}  {n}\n' for n in sorted(pruef))
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, 'w') as z:
        for name in sorted(dateien):
            info = zipfile.ZipInfo(name, date_time=zeitpunkt)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, dateien[name])
        info = zipfile.ZipInfo('pruefsummen.sha256', date_time=zeitpunkt)
        z.writestr(info, manifest.encode('utf-8'))
    return puffer.getvalue(), pruef, manifest


# --------------------------------------------------------------------------------------------------------------
# Erzeugen + Protokoll
# --------------------------------------------------------------------------------------------------------------

def _protokoll_uebersicht(ue, ausw):
    """Inhaltsuebersicht fuer el_mappe (intern, auf dem Server): jeder Punkt mit Stufen und ob enthalten."""
    rein = ausw['enthalten']
    zeilen = []
    for gr in ue['gruppen']:
        zeilen.append([gr['schluessel'], gr['damals'], gr['heute'], gr['schluessel'] in rein])
        zeilen += [[n['schluessel'], n['damals'], n['heute'], n['schluessel'] in rein] for n in gr['nachweise']]
    zeilen += [[x['schluessel'], x['damals'], x['heute'], x['schluessel'] in rein] for x in ue['ergebnisse']]
    return {'punkte': zeilen, 'zaehlung': ue['zaehlung'], 'sha': ue['sha']}


def erzeugen(rt, umfang, jahr, quelle, uebersicht_sha, mit, zweck, bestaetigt, von, summen='gefiltert'):
    """Baut Grundlage + Uebersicht NEU, lehnt ab, wenn sich die Uebersicht seit dem Anzeigen geaendert hat, wendet die
    Auswahl an, erzeugt das Paket und legt die Protokollzeile an (commit macht der Aufrufer).
    Liefert (zip-bytes, dateiname, mappe).

    Konsistenz (Punkt 4 der Durchsicht EL3b): ZUERST wird der Rechtstraeger gesperrt -- dieselbe Sperre, die jede
    Stufenaenderung (Nachweis und Ergebnis), jedes Nachreichen und jedes Festschreiben nimmt. Erneute Pruefung der
    Uebersicht, heutige Stufen und Datenauswahl laufen damit auf EINEM Stand: Eine gleichzeitige Umstufung ist
    entweder vorher fertig (dann aendert sich die Uebersichts-Pruefsumme -> Ablehnung) oder wartet, bis dieses
    Paket protokolliert ist (gehalten bis zum Commit bzw. Rollback des Aufrufers)."""
    rt = B._sperren(rt)
    g = grundlage(rt, umfang, jahr, quelle)
    ue = uebersicht(g)
    if uebersicht_sha != ue['sha']:
        raise ExportFehler('Der Inhalt hat sich seit dem Anzeigen der Inhaltsübersicht geändert (neuer Eintrag, '
                           'neue Stufe o. Ä.). Bitte die Übersicht neu laden und die Auswahl prüfen.')
    ausw = auswahl(ue, mit, zweck, bestaetigt, summen)
    erzeugt_am = EL.jetzt()
    inh = inhalt(g, ue, ausw, erzeugt_am)
    daten, pruef, manifest = paket(inh, erzeugt_am)
    name = dateiname(g)
    t0 = g['teile'][0]
    mappe = ElMappe(
        rechtstraeger_id=rt.id, art='export', umfang=umfang, jahr=g['jahr'],
        stand_id=t0['js'].id if umfang == 'jahr' and t0['js'] else None,
        aktuell=bool(inh['aktuell']), titel=inh['titel'][:200], dateiname=name,
        auswahl=JS.kanonisch(sorted(ausw['enthalten'])),
        uebersicht=JS.kanonisch(_protokoll_uebersicht(ue, ausw)), uebersicht_sha=ue['sha'],
        dateien=JS.kanonisch(pruef), manifest_sha=hashlib.sha256(manifest.encode('utf-8')).hexdigest(),
        paket_sha=hashlib.sha256(daten).hexdigest(), zweck=ausw['zweck'], summen=ausw['summen'],
        vertraulich_anzahl=len(ausw['vertraulich']), vertraulich_bestaetigt=ausw['bestaetigt'],
        platzhalter_anzahl=len(inh['platzhalter']), angelegt_am=erzeugt_am, angelegt_von=von)
    db.session.add(mappe)
    db.session.flush()
    return daten, name, mappe


def protokoll(rt, art='export'):
    return (ElMappe.query.filter_by(rechtstraeger_id=rt.id, art=art)
            .order_by(ElMappe.angelegt_am.desc(), ElMappe.id.desc()).all())


def uebersicht_exporte(rt):
    """Je Jahr (neueste zuerst) die waehlbaren Grundlagen fuer die Exportseite."""
    erstes = JS.fruehestes_jahr(rt)
    if erstes is None:
        return []
    return [{'jahr': j, 'quellen': quellen(rt, j)} for j in range(max(EL.heute().year, erstes), erstes - 1, -1)]
