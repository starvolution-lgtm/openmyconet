"""eigenleistung_wiederherstellung.py -- Abschnitt „Eigenleistung“ im Wiederherstellungstest, Stufe EL3a (07.12.2026).

Auflagen A1, A4, A5 (Umsetzungsplan EL3 3.5; Robby 06.12.2026: „liegt im Borg-Backup“ genuegt nicht):
- Beim Backup schreibt omn/finanz_wiederherstellung.kennzahlen() -- in DERSELBEN Transaktion (REPEATABLE READ,
  READ ONLY) -- je Rechtstraeger die Enden aller vier Eigenleistungs-Ketten, die Listen-Pruefsummen der
  nachgereichten Nachweise und Stufen-Vorgaenge, alle Jahresstaende mit Pruefsumme, den zuletzt versandten Anker und
  je Nachweis-/Fundstellendatei die SHA-256 (kennzahlen()).
- Beim Restore-Check prueft pruefen() die WIEDERHERGESTELLTE Datenbank und die WIEDERHERGESTELLTEN Dateien:
  Eintragskette, Nummern, Ergebnis-Kette (mit Vorgaengen, Fundstellen, Verknuepfungen, Widerrufen), BW-Kette, Kette
  der Jahresstaende, Schnappschuss == Rekonstruktion, alle Anker, und den Bestand gegen die Kennzahl-Datei der
  Sicherung (Praefix-Regel wie bei den Buchungen: alles bis zu den gesicherten Positionen exakt gleich, was danach
  kam, pruefen die Ketten selbst). Jede gespeicherte Datei muss vorhanden sein und ihre SHA-256 stimmen.
- Externe Fundstellen (datei_extern, nur SHA-256 hinterlegt, Inhalt nie bei uns) werden gezaehlt und ausgewiesen,
  aber nie als fehlende Datei gewertet (Auflage A5).
- Stufe EL3c1: die Kennzahl-Datei haelt zusaetzlich Blattzahl und Mappen-Wurzel ueber alle Blaetter fest; der
  Restore-Check rechnet JEDES wiederhergestellte Blatt aus den wiederhergestellten Ursprungsdaten und dem
  wiederhergestellten Salz neu (P5) und vergleicht die Wurzel ueber die gesicherte Blattzahl mit der Kennzahl-Datei;
  die Wurzeln aller Anker prueft EA.anker_pruefen mit.
Aendert nichts.
"""
import hashlib
import os
from datetime import date

from omn import eigenleistung as EL
from omn import eigenleistung_anker as EA
from omn import eigenleistung_blatt as BL
from omn import eigenleistung_bewertung as BW
from omn import eigenleistung_ergebnisse as ER
from omn import eigenleistung_jahresstand as JS
from omn import mappen_baum as MB
from omn import veroeffentlichung as V
from omn.extensions import db
from omn.models import (ElAnker, ElBewertung, ElEintrag, ElErgebnis, ElErgebnisKette, ElFundstelle, ElJahresstand,
                        ElNachweis, Rechtstraeger)

ANKER_FELDER = ('eintrag_nr', 'eintrag_pruefsumme', 'ergebnis_nr', 'ergebnis_pruefsumme', 'bw_nr', 'bw_pruefsumme',
                'stand_nr', 'stand_pruefsumme', 'nachweis_bis', 'nachweis_anzahl', 'nachweis_liste', 'stufe_bis',
                'stufe_anzahl', 'stufe_liste', 'blatt_anzahl', 'wurzel', 'wurzel_verfahren', 'veroeffentlichung_nr',
                'veroeffentlichung_pruefsumme')


def tabellen_da():
    insp = db.inspect(db.engine)
    return all(insp.has_table(t) for t in ('el_eintrag', 'el_ergebnis_kette', 'el_jahresstand', 'el_anker'))


def _sha256(pfad):
    h = hashlib.sha256()
    with open(pfad, 'rb') as f:
        for stueck in iter(lambda: f.read(1 << 20), b''):
            h.update(stueck)
    return h.hexdigest()


# --------------------------------------------------------------------------------------------------------------
# Kennzahl-Datei (beim Backup)
# --------------------------------------------------------------------------------------------------------------

def kennzahlen_rt(rt):
    werte = EA.stand_jetzt(rt)
    a, versendet = EA.zuletzt_versendet(rt)
    blaetter = [b.blatt for b in BL.blaetter(rt)] if BL.tabelle_da() else []
    return {**werte, 'blatt_anzahl': len(blaetter), 'blatt_wurzel': MB.wurzel(blaetter),
            'eintraege_fest': ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='fest').count(),
            'staende': {JS.schluessel(js): js.pruefsumme for js in JS.staende(rt)},
            'anker_versendet': ({**EA.ausgabe(a), 'versendet_am': versendet.isoformat()} if a else None),
            'veroeffentlichung': V.kennzahlen_rt('el', rt)}        # Stufe EL4a


def dateien():
    """[[art, id, sha256, pfad]] aller gespeicherten Dateien + [ids] der externen Fundstellen (nur Pruefsumme)."""
    liste = [['nachweis', n.id, n.sha256, n.pfad] for n in ElNachweis.query.filter_by(art='datei').order_by(ElNachweis.id)]
    liste += [['fundstelle', f.id, f.sha256, f.pfad] for f in
              ElFundstelle.query.filter_by(art='datei').order_by(ElFundstelle.id)]
    extern = [f.id for f in ElFundstelle.query.filter_by(art='datei_extern').order_by(ElFundstelle.id)]
    return liste, extern


def kennzahlen():
    """Abschnitt 'eigenleistung' der Kennzahl-Datei (nur JSON-Grundtypen); None ohne Tabellen."""
    if not tabellen_da():
        return None
    liste, extern = dateien()
    return {'rechtstraeger': {rt.kurz: kennzahlen_rt(rt) for rt in Rechtstraeger.query.order_by(Rechtstraeger.id)},
            'dateien': liste, 'extern': extern}


# --------------------------------------------------------------------------------------------------------------
# Pruefen (beim Restore-Check, auf der wiederhergestellten DB)
# --------------------------------------------------------------------------------------------------------------

def _hat_daten(rt):
    return any((ElEintrag.query.filter_by(rechtstraeger_id=rt.id).first(),
                ElErgebnis.query.filter_by(rechtstraeger_id=rt.id).first(),
                ElBewertung.query.filter_by(rechtstraeger_id=rt.id).first(),
                ElJahresstand.query.filter_by(rechtstraeger_id=rt.id).first()))


def _praefix(rt, soll):
    """Alles bis zu den gesicherten Positionen exakt wie bei der Sicherung."""
    fehler = []
    pruef = (('Eintragskette', ElEintrag, ElEintrag.kette_nr, 'eintrag_nr', 'eintrag_pruefsumme'),
             ('Ergebnis-Kette', ElErgebnisKette, ElErgebnisKette.kette_nr, 'ergebnis_nr', 'ergebnis_pruefsumme'),
             ('Bewertungsversionen', ElBewertung, ElBewertung.nr, 'bw_nr', 'bw_pruefsumme'),
             ('Jahresstände', ElJahresstand, ElJahresstand.kette_nr, 'stand_nr', 'stand_pruefsumme'))
    for name, modell, spalte, nr_feld, summe_feld in pruef:
        nr = soll.get(nr_feld) or 0
        if not nr:
            continue
        zeile = modell.query.filter(modell.rechtstraeger_id == rt.id, spalte == nr).first()
        if modell is ElEintrag and zeile is not None and zeile.status != 'fest':
            zeile = None
        if zeile is None or zeile.pruefsumme != soll.get(summe_feld):
            fehler.append(f'{name}: Ende Nr. {nr} der Sicherung fehlt oder hat eine andere Prüfsumme.')
    bis = ElEintrag.query.filter(ElEintrag.rechtstraeger_id == rt.id, ElEintrag.status == 'fest',
                                 ElEintrag.kette_nr <= (soll.get('eintrag_nr') or 0)).count()
    if 'eintraege_fest' in soll and bis != soll['eintrag_nr']:
        fehler.append(f'{bis} festgeschriebene Einträge bis Kette Nr. {soll["eintrag_nr"]} wiederhergestellt, '
                      f'gesichert waren {soll["eintrag_nr"]}.')
    if EA.nachweis_liste(rt, soll.get('nachweis_bis') or 0) != (soll.get('nachweis_anzahl'), soll.get('nachweis_liste')):
        fehler.append(f'Nachgereichte Nachweise bis ID {soll.get("nachweis_bis")}: Liste weicht von der Sicherung ab.')
    if EA.stufen_liste(rt, soll.get('stufe_bis') or 0) != (soll.get('stufe_anzahl'), soll.get('stufe_liste')):
        fehler.append(f'Stufen-Vorgänge bis ID {soll.get("stufe_bis")}: Liste weicht von der Sicherung ab.')
    da = {JS.schluessel(js): js.pruefsumme for js in JS.staende(rt)}
    for schluessel, summe in sorted((soll.get('staende') or {}).items()):
        if da.get(schluessel) != summe:
            jahr, _, nr = schluessel.partition('/')
            name = f'Zwischenstand {nr[1:]}' if nr.startswith('Z') else f'Stand {nr}'
            fehler.append(f'Jahresstand {jahr} · {name} fehlt oder hat eine andere Prüfsumme.')
    n = soll.get('blatt_anzahl')
    if n:
        w = BL.wurzel_aus(BL.pruefen(rt)[1], n)
        if w is None:
            fehler.append(f'Mappen-Wurzel: {n} gesicherte Blätter lassen sich aus der Wiederherstellung nicht '
                          'nachrechnen (Blatt oder Baustein fehlt).')
        elif w != soll.get('blatt_wurzel'):
            fehler.append(f'Mappen-Wurzel über {n} Blätter weicht von der Sicherung ab.')
    fehler += V.wiederherstellung_pruefen('el', rt, soll.get('veroeffentlichung'))
    a = soll.get('anker_versendet')
    if a:
        anker = ElAnker(rechtstraeger_id=rt.id, datum=date.fromisoformat(a['datum']),
                        **{f: a.get(f) for f in ANKER_FELDER})
        fehler += [f'Zuletzt per Mail versandter {f}' for f in EA.anker_pruefen_einzeln(rt, anker)]
    return fehler


def _integritaet(rt):
    # EA.anker_pruefen enthaelt BL.pruefen (jedes Blatt aus Ursprungsdaten + Salz) und die Wurzeln aller Anker
    return (EL.kette_pruefen(rt) + EL.nummern_pruefen(rt) + ER.kette_pruefen(rt) + ER.nummern_pruefen(rt)
            + BW.bw_kette_pruefen(rt) + JS.kette_pruefen(rt) + JS.rekonstruktion_pruefen(rt) + EA.anker_pruefen(rt))


def _dateien_pruefen(soll, wurzel, zahlen, geprueft):
    """Jede Nachweis-/Fundstellendatei der wiederhergestellten Kopie: vorhanden + SHA-256. geprueft bekommt NUR die
    Dateien, die hier tatsaechlich gelesen wurden und passten ([id, sha256] je Art) -- nur sie duerfen in der
    Oberflaeche „im Wiederherstellungstest geprueft“ heissen (Robbys Punkt 6, 07.12.2026)."""
    fehler = []
    nachweise = {n.id: n for n in ElNachweis.query.filter_by(art='datei')}
    fundstellen = {f.id: f for f in ElFundstelle.query.filter_by(art='datei')}
    for art, i, sha, _pfad in soll:
        zeile = (nachweise if art == 'nachweis' else fundstellen).get(i)
        if zeile is None or zeile.sha256 != sha:
            fehler.append(f'{"Nachweis" if art == "nachweis" else "Fundstelle"} {i} fehlt in der Datenbank oder hat '
                          'eine andere Prüfsumme.')
    if (nachweise or fundstellen) and not wurzel:
        return [*fehler, 'Ordner der Eigenleistungs-Dateien nicht angegeben – Nachweis- und Fundstellendateien nicht '
                         'geprüft.']
    ok = {'nachweis': 0, 'fundstelle': 0}
    for art, zeilen in (('nachweis', nachweise), ('fundstelle', fundstellen)):
        for z in sorted(zeilen.values(), key=lambda z: z.id):
            name = f'{"Nachweis" if art == "nachweis" else "Fundstelle"} {z.id} „{z.original_name}“'
            pfad = os.path.join(wurzel, z.pfad)
            if not os.path.exists(pfad):
                fehler.append(f'{name}: Datei fehlt in der Sicherung.')
            elif _sha256(pfad) != z.sha256:
                fehler.append(f'{name}: Datei in der Sicherung hat eine andere Prüfsumme.')
            else:
                ok[art] += 1
                geprueft[art].append([z.id, z.sha256])
    zahlen['nachweisdateien_ok'] = ok['nachweis']
    zahlen['fundstellendateien_ok'] = ok['fundstelle']
    zahlen['extern_nur_pruefsumme'] = ElFundstelle.query.filter_by(art='datei_extern').count()
    return fehler


def pruefen(kenn, wurzel):
    """{'ok', 'fehler', 'hinweise', 'zahlen'} fuer den Abschnitt Eigenleistung. kenn = Abschnitt 'eigenleistung' der
    Kennzahl-Datei (None: aeltere Sicherung ohne diesen Abschnitt)."""
    fehler, hinweise, zahlen = [], [], {}
    if not tabellen_da():
        if kenn and any(k.get('eintrag_nr') or k.get('ergebnis_nr') for k in kenn['rechtstraeger'].values()):
            fehler.append('In der wiederhergestellten Datenbank fehlen die Tabellen der Eigenleistung.')
        else:
            hinweise.append('Eigenleistung (Stufe EL3a) in dieser Sicherung noch nicht vorhanden – nichts zu prüfen.')
        return {'ok': not fehler, 'fehler': fehler, 'hinweise': hinweise, 'zahlen': zahlen}
    rts = {rt.kurz: rt for rt in Rechtstraeger.query.order_by(Rechtstraeger.id)}
    if kenn is None:
        if any(_hat_daten(rt) for rt in rts.values()):
            hinweise.append('Kennzahl-Datei ohne Abschnitt Eigenleistung (Sicherung von vor Stufe EL3a) – nur die '
                            'Ketten selbst geprüft, kein Vergleich mit dem Sicherungszeitpunkt.')
        kenn = {'rechtstraeger': {}, 'dateien': [], 'extern': []}
    for kurz, soll in kenn['rechtstraeger'].items():
        rt = rts.get(kurz)
        if rt is None:
            if soll.get('eintrag_nr') or soll.get('ergebnis_nr') or soll.get('stand_nr'):
                fehler.append(f'Rechtsträger {kurz} fehlt in der Wiederherstellung.')
            continue
        fehler += [f'{kurz}: {f}' for f in _praefix(rt, soll)]
    for kurz, rt in rts.items():
        fehler += [f'{kurz}: {f}' for f in _integritaet(rt)]
        fest = ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='fest').count()
        zahlen[kurz] = {'eintraege': fest,
                        'ergebnis_glieder': ElErgebnisKette.query.filter_by(rechtstraeger_id=rt.id).count(),
                        'bewertungen': ElBewertung.query.filter_by(rechtstraeger_id=rt.id).count(),
                        'jahresstaende': ElJahresstand.query.filter_by(rechtstraeger_id=rt.id).count(),
                        'anker': ElAnker.query.filter_by(rechtstraeger_id=rt.id).count(),
                        'blaetter': len(BL.blaetter(rt)) if BL.tabelle_da() else 0}
        soll = kenn['rechtstraeger'].get(kurz)
        if soll is not None and fest > soll.get('eintraege_fest', fest):
            hinweise.append(f'{kurz}: {fest - soll["eintraege_fest"]} Eintrag/Einträge kamen zwischen Kennzahl-Datei '
                            'und Dump dazu (in der Kette mitgeprüft).')
    geprueft = {'nachweis': [], 'fundstelle': []}
    fehler += _dateien_pruefen(kenn['dateien'], wurzel, zahlen, geprueft)
    if zahlen.get('extern_nur_pruefsumme'):
        hinweise.append(f'{zahlen["extern_nur_pruefsumme"]} externe Fundstelle(n): nur Name + Prüfsumme hinterlegt, '
                        'Inhalt liegt nicht bei uns und wurde nicht geprüft (keine fehlende Datei).')
    return {'ok': not fehler, 'fehler': fehler, 'hinweise': hinweise, 'zahlen': zahlen, 'geprueft': geprueft}


def gepruefte_dateien(instance_path):
    """Aus dem letzten gespeicherten Wiederherstellungstest: {'datum': 'TT.MM.JJJJ', 'nachweis': {id: sha256},
    'fundstelle': {id: sha256}} -- nur Dateien, die dort tatsaechlich gelesen wurden und passten. Ohne Test (oder
    aelteres Ergebnis ohne diese Liste) leere Zuordnungen: dann heisst keine Datei „geprueft“."""
    from omn import finanz_wiederherstellung as W
    w = W.letztes_ergebnis(instance_path) or {}
    g = (w.get('eigenleistung') or {}).get('geprueft') or {}
    zeit = w.get('zeitpunkt') or ''
    datum = f'{zeit[8:10]}.{zeit[5:7]}.{zeit[:4]}' if len(zeit) >= 10 else None
    return {'datum': datum,
            'nachweis': {i: s for i, s in g.get('nachweis') or []},
            'fundstelle': {i: s for i, s in g.get('fundstelle') or []}}


def ist_geprueft(geprueft, art, eintrag_id, sha256):
    """True nur, wenn genau diese Datei (ID UND Pruefsumme) im letzten Wiederherstellungstest gelesen wurde."""
    return bool(geprueft) and sha256 is not None and (geprueft.get(art) or {}).get(eintrag_id) == sha256
