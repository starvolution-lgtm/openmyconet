"""eigenleistung_anker.py -- externer Kettenanker der Eigenleistung, Stufe EL3a (07.12.2026).

Spezifikation V2.2 8.3 + 15.1, Umsetzungsplan EL3 3.2, Auflagen A2 + A4 + A8:
- Taeglich (im bestehenden `flask finanzen-taeglich`, eigener Schritt -- ein Fehler hier stoppt die Finanzen nicht)
  je Rechtstraeger ein Anker: Ende (Nr. + Pruefsumme) von Eintragskette, Ergebnis-Kette (enthaelt Ergebnisse,
  Vorgaenge mit Fundstellen, Verknuepfungen, Widerrufe -- Auflage A4), Kette der Bewertungsversionen und Kette der
  Jahresstaende; dazu (Auflage A2) zwei LISTEN-Pruefsummen: ueber alle nachgereichten Nachweise (inkl. Zuordnung zum
  Eintrag und Datei-SHA-256) und ueber alle Stufen-Vorgaenge, jeweils bis zur hoechsten ID. Beide Listen wachsen nur
  (Trigger), Nachreichen und Umstufen nehmen die Sperre des Rechtstraegers VOR dem Einfuegen -- die IDs entstehen
  also in Commit-Reihenfolge, und jede Listen-Pruefsumme laesst sich spaeter ueber „die Zeilen bis ID n“ nachrechnen.
  (Nachweise, die beim Festschreiben dabei waren, stehen schon in der Pruefsumme ihres Eintrags.)
- Woechentlich per Mail an Robby: eigener Abschnitt in der bestehenden Finanzanker-Mail (eine Mail,
  zahlungseingang.kettenanker_mailen). Der Versand steht in el_anker_versand (el_anker bleibt unveraenderbar).
- Pruefung: jeder gespeicherte Anker passt zu den heutigen Daten; Abweichung = Fehler (rot).
- Das lokale MCC holt die Anker beider Bereiche nur lesend ab (`flask anker-ausgeben`, deploy/mcc_lage.sh).
- Stufe EL3c1 (07.12.2026): jeder neue Anker traegt zusaetzlich die MAPPEN-WURZEL -- Wurzel des gesalzenen Hash-Baums
  ueber alle Blaetter (omn/eigenleistung_blatt.py, Verfahren omn/mappen_baum.py), samt Blattzahl und Verfahren. Die
  Blaetter neuer Bausteine entstehen im selben Schritt unter derselben Sperre. Die Pruefung rechnet jede Wurzel aus
  den Ursprungsdaten und den Salzen neu (P5); Abweichung = rot. Anker von vor EL3c1 haben keine Wurzel, ihre Ausgabe
  ans MCC bleibt byte-gleich (die neuen Felder erscheinen nur bei Ankern mit Wurzel).
"""
import hashlib
import json
from datetime import timezone

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_blatt as BL
from omn import mappen_baum as MB
from omn.extensions import db
from omn.models import (ElAnker, ElAnkerVersand, ElBewertung, ElEintrag, ElErgebnisKette, ElJahresstand,
                        ElNachweis, ElStufeVorgang)


def _kanonisch(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _nachgereichte(rt, bis):
    return (ElNachweis.query.join(ElEintrag, ElEintrag.id == ElNachweis.eintrag_id)
            .filter(ElEintrag.rechtstraeger_id == rt.id, ElNachweis.nachgereicht.is_(True), ElNachweis.id <= bis)
            .order_by(ElNachweis.id).all())


def _stufen(rt, bis):
    return (ElStufeVorgang.query.join(ElNachweis, ElNachweis.id == ElStufeVorgang.nachweis_id)
            .join(ElEintrag, ElEintrag.id == ElNachweis.eintrag_id)
            .filter(ElEintrag.rechtstraeger_id == rt.id, ElStufeVorgang.id <= bis)
            .order_by(ElStufeVorgang.id).all())


def nachweis_liste(rt, bis):
    """(anzahl, SHA-256) ueber die nachgereichten Nachweise bis ID bis: Zuordnung, Art, Datei-SHA, Verweis, Name,
    Stufe (Anfang), aus der Zeit, Zeitpunkt, wer."""
    zeilen = [[n.id, n.eintrag_id, n.art, n.sha256, n.verweis, n.original_name, n.stufe, bool(n.aus_der_zeit),
               B._utc_text(n.hochgeladen_am), n.hochgeladen_von] for n in _nachgereichte(rt, bis)]
    return len(zeilen), hashlib.sha256(_kanonisch(zeilen).encode('utf-8')).hexdigest()


def stufen_liste(rt, bis):
    zeilen = [[v.id, v.nachweis_id, v.stufe, v.grund, B._utc_text(v.am), v.von] for v in _stufen(rt, bis)]
    return len(zeilen), hashlib.sha256(_kanonisch(zeilen).encode('utf-8')).hexdigest()


def _letzte(modell, rt, spalte):
    return modell.query.filter_by(rechtstraeger_id=rt.id).order_by(spalte.desc()).first()


def stand_jetzt(rt):
    """Die Werte eines Ankers fuer heute (dict mit den Spalten von el_anker ohne datum/erstellt_am)."""
    e = (ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='fest').order_by(ElEintrag.kette_nr.desc()).first())
    g = _letzte(ElErgebnisKette, rt, ElErgebnisKette.kette_nr)
    bw = _letzte(ElBewertung, rt, ElBewertung.nr)
    js = _letzte(ElJahresstand, rt, ElJahresstand.kette_nr)
    from omn.eigenleistung_jahresstand import positionen_jetzt
    pos = positionen_jetzt(rt)
    n_anz, n_sha = nachweis_liste(rt, pos['nachweis_bis'])
    s_anz, s_sha = stufen_liste(rt, pos['stufe_bis'])
    return {'eintrag_nr': e.kette_nr if e else 0, 'eintrag_pruefsumme': e.pruefsumme if e else None,
            'ergebnis_nr': g.kette_nr if g else 0, 'ergebnis_pruefsumme': g.pruefsumme if g else None,
            'bw_nr': bw.nr if bw else 0, 'bw_pruefsumme': bw.pruefsumme if bw else None,
            'stand_nr': js.kette_nr if js else 0, 'stand_pruefsumme': js.pruefsumme if js else None,
            'nachweis_bis': pos['nachweis_bis'], 'nachweis_anzahl': n_anz, 'nachweis_liste': n_sha,
            'stufe_bis': pos['stufe_bis'], 'stufe_anzahl': s_anz, 'stufe_liste': s_sha}


def _leer(werte):
    return not (werte['eintrag_nr'] or werte['ergebnis_nr'] or werte['bw_nr'] or werte['stand_nr']
                or werte['nachweis_anzahl'] or werte['stufe_anzahl'])


def anker_speichern(rt, heute=None):
    """Anker fuer heute (Kalendertag Europe/Berlin) speichern und committen; None, wenn es schon einen gibt oder es
    noch keine Eigenleistungsdaten gibt. Unter der Sperre des Rechtstraegers (ein Zeitpunkt fuer alle Ketten)."""
    heute = heute or EL.heute()
    if ElAnker.query.filter_by(rechtstraeger_id=rt.id, datum=heute).first() is not None:
        return None
    rt = B._sperren(rt)
    werte = stand_jetzt(rt)
    if _leer(werte) or ElAnker.query.filter_by(rechtstraeger_id=rt.id, datum=heute).first() is not None:
        db.session.rollback()
        return None
    jetzt = EL.jetzt()
    liste = BL.nachziehen(rt, jetzt)
    from omn import veroeffentlichung as V
    v_nr, v_summe = V.ende('el', rt)           # Stufe EL4a: Ende der Kette der EL-Veroeffentlichungen
    a = ElAnker(rechtstraeger_id=rt.id, datum=heute, erstellt_am=jetzt, blatt_anzahl=len(liste),
                wurzel=MB.wurzel(liste), wurzel_verfahren=MB.VERFAHREN, veroeffentlichung_nr=v_nr,
                veroeffentlichung_pruefsumme=v_summe, **werte)
    db.session.add(a)
    db.session.commit()
    return a


def anker(rt):
    return ElAnker.query.filter_by(rechtstraeger_id=rt.id).order_by(ElAnker.datum).all()


def neuester(rt):
    return ElAnker.query.filter_by(rechtstraeger_id=rt.id).order_by(ElAnker.datum.desc()).first()


def zuletzt_versendet(rt):
    """(anker, versendet_am) des zuletzt per Mail versandten Ankers oder (None, None)."""
    v = (ElAnkerVersand.query.join(ElAnker, ElAnker.id == ElAnkerVersand.anker_id)
         .filter(ElAnker.rechtstraeger_id == rt.id).order_by(ElAnkerVersand.versendet_am.desc(),
                                                             ElAnkerVersand.id.desc()).first())
    return (db.session.get(ElAnker, v.anker_id), v.versendet_am) if v else (None, None)


def versand_vermerken(a):
    db.session.add(ElAnkerVersand(anker_id=a.id, versendet_am=EL.jetzt()))


def _glied(modell, rt, spalte, nr):
    return modell.query.filter(modell.rechtstraeger_id == rt.id, spalte == nr).first() if nr else None


def anker_pruefen_einzeln(rt, a, neu_gerechnet=None, memo=None):
    """Fehlerliste fuer EINEN Anker gegen die heutigen Daten (auch im Wiederherstellungstest genutzt).
    neu_gerechnet = Blatt-Pruefsummen aus BL.pruefen(rt) (sonst hier berechnet, nur wenn der Anker eine Wurzel hat)."""
    fehler = []
    tag = a.datum.strftime('%d.%m.%Y')
    pruef = (('Eintragskette', ElEintrag, ElEintrag.kette_nr, a.eintrag_nr, a.eintrag_pruefsumme),
             ('Ergebnis-Kette', ElErgebnisKette, ElErgebnisKette.kette_nr, a.ergebnis_nr, a.ergebnis_pruefsumme),
             ('Bewertungsversionen', ElBewertung, ElBewertung.nr, a.bw_nr, a.bw_pruefsumme),
             ('Jahresstände', ElJahresstand, ElJahresstand.kette_nr, a.stand_nr, a.stand_pruefsumme))
    for name, modell, spalte, nr, summe in pruef:
        if not nr:
            continue
        zeile = _glied(modell, rt, spalte, nr)
        if modell is ElEintrag and zeile is not None and zeile.status != 'fest':
            zeile = None
        if zeile is None or zeile.pruefsumme != summe:
            fehler.append(f'Anker vom {tag}: {name} Nr. {nr} passt nicht mehr (fehlt oder andere Prüfsumme).')
    if nachweis_liste(rt, a.nachweis_bis) != (a.nachweis_anzahl, a.nachweis_liste):
        fehler.append(f'Anker vom {tag}: nachgereichte Nachweise bis ID {a.nachweis_bis} passen nicht mehr '
                      '(Zuordnung, Datei-Prüfsumme oder Anzahl verändert).')
    if stufen_liste(rt, a.stufe_bis) != (a.stufe_anzahl, a.stufe_liste):
        fehler.append(f'Anker vom {tag}: Stufen-Vorgänge bis ID {a.stufe_bis} passen nicht mehr.')
    if a.wurzel is not None or a.blatt_anzahl is not None or a.wurzel_verfahren is not None:
        fehler += _wurzel_pruefen(rt, a, tag, neu_gerechnet, memo)
    from omn import veroeffentlichung as V
    return fehler + V.anker_pruefen('el', rt, [a])


def _wurzel_pruefen(rt, a, tag, neu_gerechnet, memo):
    if a.wurzel_verfahren != MB.VERFAHREN or a.wurzel is None or a.blatt_anzahl is None:
        return [f'Anker vom {tag}: Mappen-Wurzel unvollständig oder unbekanntes Verfahren {a.wurzel_verfahren}.']
    if neu_gerechnet is None:
        neu_gerechnet = BL.pruefen(rt)[1]
    w = BL.wurzel_aus(neu_gerechnet, a.blatt_anzahl, memo)
    if w is None:
        return [f'Anker vom {tag}: Mappen-Wurzel über {a.blatt_anzahl} Blätter lässt sich nicht nachrechnen '
                f'(nur {sum(1 for x in neu_gerechnet if x is not None)} Blätter aus den Daten berechenbar).']
    if w != a.wurzel:
        return [f'Anker vom {tag}: Mappen-Wurzel passt nicht mehr – aus den heutigen Daten und Salzen ergibt sich '
                'eine andere Wurzel.']
    return []


def _hat_wurzel(a):
    return a.wurzel is not None or a.blatt_anzahl is not None or a.wurzel_verfahren is not None


def _utc(zeitpunkt):
    """Zeitpunkt als tz-aware UTC (SQLite liefert timestamptz-Spalten naiv zurueck, gespeichert ist UTC)."""
    return zeitpunkt.replace(tzinfo=timezone.utc) if zeitpunkt.tzinfo is None else zeitpunkt.astimezone(timezone.utc)


def _wurzel_folge_pruefen(rt, liste, q):
    """Regeln ueber die Folge der Anker (EL3c1, Rueckfrage Robby 07.12.2026):
    - Ab dem ersten Anker mit Wurzel -- und ab dem Zeitpunkt, zu dem das erste Blatt entstand -- muss jeder Anker
      alle drei Wurzelfelder tragen; leere Felder sind dann kein „Anker von vor EL3c1“, sondern ein Fehler.
    - Die Blattzahl sinkt nie.
    - Jeder Baustein, den es beim Anker nachweislich schon gab (aus seinen linearen Feldern), hat ein Blatt
      innerhalb seiner Wurzel (BL.fehlende_pruefen).
    - Gibt es Blaetter, muss es einen Anker mit Wurzel geben."""
    fehler = []
    blaetter = BL.blaetter(rt)
    positionen = {(b.art, b.bezug_id): b.position for b in blaetter}
    erstes_blatt = min((_utc(b.angelegt_am) for b in blaetter), default=None)
    seit_wurzel, vorige = False, None
    for a in liste:
        tag = a.datum.strftime('%d.%m.%Y')
        if not _hat_wurzel(a):
            if seit_wurzel or (erstes_blatt is not None and _utc(a.erstellt_am) >= erstes_blatt):
                fehler.append(f'Anker vom {tag}: Mappen-Wurzel fehlt (Felder leer), obwohl er nach dem ersten Anker '
                              'mit Mappen-Wurzel entstanden ist.')
            continue
        seit_wurzel = True
        if a.blatt_anzahl is None:
            continue                                     # meldet bereits _wurzel_pruefen (unvollstaendig)
        if vorige is not None and a.blatt_anzahl < vorige:
            fehler.append(f'Anker vom {tag}: Mappen-Wurzel über {a.blatt_anzahl} Blätter – weniger als beim '
                          f'vorigen Anker ({vorige}).')
        vorige = a.blatt_anzahl
        fehler += BL.fehlende_pruefen(q, positionen, a)
    if blaetter and not seit_wurzel:
        fehler.append(f'Mappen-Wurzel: {len(blaetter)} Blätter gespeichert, aber kein Anker trägt eine Mappen-Wurzel.')
    return fehler


def anker_pruefen(rt):
    q = BL.Quelle(rt) if BL.tabelle_da() else None
    fehler, neu_gerechnet = BL.pruefen(rt, q)
    memo = {}
    liste = anker(rt)
    for a in liste:
        fehler += anker_pruefen_einzeln(rt, a, neu_gerechnet, memo)
    if q is not None:
        fehler += _wurzel_folge_pruefen(rt, liste, q)
    return fehler


def mail_zeilen(rt, a):
    """Abschnitt Eigenleistung in der woechentlichen Kettenanker-Mail."""
    def ende(nr, summe):
        return f'Nr. {nr} · {summe}' if nr else 'noch leer'
    return [
        f'Eigenleistung (kalkulatorisch), Stand {a.datum.strftime("%d.%m.%Y")}:',
        f'  Eintragskette: {ende(a.eintrag_nr, a.eintrag_pruefsumme)}',
        f'  Ergebnis-Kette: {ende(a.ergebnis_nr, a.ergebnis_pruefsumme)}',
        f'  Bewertungsversionen: {ende(a.bw_nr, a.bw_pruefsumme)}',
        f'  Jahresstände: {ende(a.stand_nr, a.stand_pruefsumme)}',
        f'  Nachgereichte Nachweise bis ID {a.nachweis_bis} ({a.nachweis_anzahl}): {a.nachweis_liste}',
        f'  Stufen-Vorgänge bis ID {a.stufe_bis} ({a.stufe_anzahl}): {a.stufe_liste}',
        (f'  Mappen-Wurzel (Verfahren {a.wurzel_verfahren}, {a.blatt_anzahl} Bausteine): {a.wurzel}' if a.wurzel
         else '  Mappen-Wurzel: – (Anker von vor Stufe EL3c1)'),
    ] + ([f'  Veröffentlichungsstände: Nr. {a.veroeffentlichung_nr} · {a.veroeffentlichung_pruefsumme}']
         if a.veroeffentlichung_nr else [])


def ausgabe(a):
    """Anker als JSON-taugliches dict (fuer `flask anker-ausgeben` / das lokale MCC und die Kennzahl-Datei)."""
    return {'datum': a.datum.isoformat(), 'eintrag_nr': a.eintrag_nr, 'eintrag_pruefsumme': a.eintrag_pruefsumme,
            'ergebnis_nr': a.ergebnis_nr, 'ergebnis_pruefsumme': a.ergebnis_pruefsumme, 'bw_nr': a.bw_nr,
            'bw_pruefsumme': a.bw_pruefsumme, 'stand_nr': a.stand_nr, 'stand_pruefsumme': a.stand_pruefsumme,
            'nachweis_bis': a.nachweis_bis, 'nachweis_anzahl': a.nachweis_anzahl, 'nachweis_liste': a.nachweis_liste,
            'stufe_bis': a.stufe_bis, 'stufe_anzahl': a.stufe_anzahl, 'stufe_liste': a.stufe_liste,
            **wurzel_felder(a), **veroeffentlichung_felder(a)}


def veroeffentlichung_felder(a):
    from omn.anker_ausgabe import veroeffentlichung_felder as felder
    return felder(a)


def wurzel_felder(a):
    """Die drei Felder der Mappen-Wurzel -- NUR bei Ankern mit Wurzel: Anker von vor EL3c1 behalten genau ihre
    bisherige Ausgabe (das MCC vergleicht mit der Ablage byte-genau, neue leere Felder waeren eine Abweichung)."""
    if a.wurzel is None and a.blatt_anzahl is None and a.wurzel_verfahren is None:
        return {}
    return {'blatt_anzahl': a.blatt_anzahl, 'wurzel': a.wurzel, 'wurzel_verfahren': a.wurzel_verfahren}


INTERN_TITEL = ('Interne Prüfung: gespeicherte Kettenanker passen zu den heutigen Daten (alle vier Ketten, beide '
                'Listen und die Mappen-Wurzeln, aus den Ursprungsdaten neu gerechnet)')
VERSAND_SPAETESTENS_TAGE = 8      # woechentliche Mail + ein Tag Spielraum


def pruefpunkte(rt, heute=None):
    """[(titel, fehler, ist_hinweis)] fuer die Pruefseite (Nachtrag 07.12.2026, Robbys Punkt 5).

    Zwei getrennte Punkte, damit nichts gruen ist, was nicht geprueft wurde:
    1. INTERN: die auf dem Server gespeicherten Anker passen zu den heutigen Daten. Ohne gespeicherten Anker gibt es
       nichts zu pruefen -> Hinweis (gelb), nie gruen.
    2. EXTERN: mindestens ein Anker liegt ausserhalb des Servers (per Mail versandt, das MCC legt ihn zusaetzlich ab).
       Ohne Versand: „Erstverankerung ausstehend“ (gelb), nie gruen; liegt der letzte Versand zu lange zurueck, ebenfalls
       gelb. Den Abgleich mit der MCC-Ablage kann nur das MCC selbst zeigen -- er wird hier nicht behauptet."""
    heute = heute or EL.heute()
    liste = anker(rt)
    a, _versendet = zuletzt_versendet(rt)
    if liste:
        intern = (INTERN_TITEL, anker_pruefen(rt), False)
    else:
        intern = ('Interne Prüfung der Kettenanker',
                  ['Noch kein Kettenanker gespeichert – nichts zu prüfen. Ein Anker entsteht jeden Tag mit dem '
                   'Finanzen-Lauf, auch ohne Änderung, sobald es Eigenleistungsdaten gibt.'], True)
    if a is None:
        extern = ('Externe Verankerung', ['Erstverankerung ausstehend: noch kein Kettenanker per Mail versandt – '
                                          'bis dahin liegt kein Anker außerhalb des Servers und es gibt keine '
                                          'externe Prüfung.'], True)
    elif (heute - a.datum).days > VERSAND_SPAETESTENS_TAGE:
        extern = ('Externe Verankerung', [f'Letzter per Mail versandter Anker ist vom {a.datum:%d.%m.%Y} – älter als '
                                          f'{VERSAND_SPAETESTENS_TAGE} Tage.'], True)
    else:
        extern = (f'Externe Verankerung: Anker vom {a.datum:%d.%m.%Y} per Mail versandt (Abgleich mit der '
                  'Ablage zeigt das MCC)', [], True)
    return [intern, extern, _wurzel_punkt(rt)]


def _wurzel_punkt(rt):
    """Verankerungsstatus (P4): nicht verankert / serverseitig / per Mail versandt -- getrennt; „extern bestaetigt“
    behauptet der Server nie (das zeigt nur der Abgleich mit einer unabhaengigen Ankerkopie)."""
    v = BL.verankerung(rt)
    if v['erster_anker'] is None:
        return ('Mappen-Wurzel', ['Noch kein Anker mit Mappen-Wurzel – die erste entsteht mit dem nächsten täglichen '
                                  f'Lauf. {BL.ZEITPUNKT_TEXT}'], True)
    hinweise = []
    if v['ohne_blatt']:
        hinweise.append(f'{v["ohne_blatt"]} Baustein(e) noch in keiner Mappen-Wurzel enthalten – sie kommen mit dem '
                        'nächsten täglichen Anker hinzu.')
    if v['versandt'] < v['server']:
        hinweise.append(f'{v["server"] - v["versandt"]} Baustein(e) nur serverseitig verankert (Wurzel noch nicht per '
                        'Mail versandt).')
    titel = (f'Mappen-Wurzel seit {v["erster_anker"]:%d.%m.%Y}: {v["server"]} Baustein(e) serverseitig verankert, '
             f'davon {v["versandt"]} in einer per Mail versandten Wurzel. {BL.EXTERN_TEXT}')
    return (titel, hinweise, True)
