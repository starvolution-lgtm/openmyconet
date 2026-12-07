"""eigenleistung_blatt.py -- Bausteine und Blaetter der Mappen-Wurzel, Stufe EL3c1 (07.12.2026).

EL3c-Umsetzungsplan Abschnitt 2 + 5, freigegeben 07.12.2026 mit den Praezisierungen P1-P5 (Robby):
- Jeder unveraenderliche Baustein eines Rechtstraegers bekommt GENAU EIN Blatt (Tabelle el_blatt, nie UPDATE/DELETE).
  Spaetere Aenderungen (Stufen-Vorgaenge, Ergebnis-Vorgaenge, Widerrufe, Folgestaende, neue Satz- und
  Bewertungsversionen) sind eigene Bausteine mit eigenem Blatt -- ein bestehendes Blatt aendert sich nie (P1).
- Blaetter entstehen nur im taeglichen Anker-Schritt unter der Sperre des Rechtstraegers (nachziehen()); Positionen
  lueckenlos 0, 1, 2, ... in Entstehungsreihenfolge, innerhalb eines Laufs nach ARTEN, dann nach Zeilen-ID (P5).
- Blattinhalte sind so geschnitten, dass sie einzeln freigabefaehig sein KOENNEN (P2): keine Datenbank-IDs (Bezuege
  ueber fachliche Schluessel wie EL-2026-0003, ER-2026-0001/F2, G17, SV-2, BW-1, 2025/1), keine Admin-Benutzernamen,
  keine Namen von Personen oder Bereichen (diese sind nach EL3a nur Anzeigeangaben und duerfen umbenannt werden).
  Was Ausgeschlossenes beruehren kann, liegt in eigenen Blaettern: Rueckfrage-Begruendungen (nennen andere
  Eintraege), jeder Nachweis, jeder Stufen-Vorgang, jede Fundstelle, der interne Teil eines Jahresstands (Grund,
  Veraenderung, ID-Positionen). Ob ein Blatt in einer Mappe offengelegt werden darf, entscheidet EL3c2.
- Pruefen (pruefen()): jedes Blatt wird aus den TATSAECHLICHEN Ursprungsdaten und dem gespeicherten Salz neu berechnet
  (P5) -- nicht aus der gespeicherten Blatt-Pruefsumme. Fehlender Baustein, anderer Schluessel, anderes Ergebnis,
  Luecke in den Positionen oder unbekanntes Verfahren = Fehler (rot).
Aendert nichts ausser in nachziehen().
"""
import json
import secrets
from collections import defaultdict

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_ergebnisse as ER
from omn import mappen_baum as MB
from omn.extensions import db
from omn.models import (Buchung, ElAnker, ElAnkerVersand, ElBewertung, ElBlatt, ElEintrag, ElErgebnis,
                        ElErgebnisKette, ElErgebnisVorgang, ElFundstelle, ElJahresstand, ElNachweis, ElPerson,
                        ElStufeVorgang, ElStundensatz, ElTaetigkeitsart, ElTaetigkeitsartVersion, ElVerknuepfung,
                        ElVerknuepfungWiderruf)

# Reihenfolge der Arten innerhalb eines Laufs (Teil des Verfahrens, P5 -- nie umstellen).
ARTEN = ('stundensatz', 'bewertung', 'eintrag', 'rueckfrage', 'nachweis', 'stufe', 'glied', 'fundstelle',
         'jahresstand', 'jahresstand_intern')
ART_TEXT = {'stundensatz': 'Satzversion', 'bewertung': 'Bewertungsversion', 'eintrag': 'Eintrag',
            'rueckfrage': 'Begründung zu Rückfragen', 'nachweis': 'Nachweis', 'stufe': 'Stufen-Vorgang',
            'glied': 'Glied der Ergebnis-Kette', 'fundstelle': 'Fundstelle', 'jahresstand': 'Jahresstand',
            'jahresstand_intern': 'Jahresstand (interner Teil)'}


def tabelle_da():
    return db.inspect(db.engine).has_table('el_blatt')


def _t(zeitpunkt):
    return B._utc_text(zeitpunkt)


def _d(d):
    return d.isoformat() if d else None


class Quelle:
    """Alle Bausteine eines Rechtstraegers, einmal geladen (fuer Anlegen und Pruefen gleich)."""

    def __init__(self, rt):
        self.rt = rt
        rid = rt.id
        self.eintraege = {e.id: e for e in ElEintrag.query.filter_by(rechtstraeger_id=rid, status='fest')}
        nachweise = (ElNachweis.query.join(ElEintrag, ElEintrag.id == ElNachweis.eintrag_id)
                     .filter(ElEintrag.rechtstraeger_id == rid).order_by(ElNachweis.id).all())
        self.nachweise_alle = {n.id: n for n in nachweise}
        self.nachweise = {i: n for i, n in self.nachweise_alle.items() if n.eintrag_id in self.eintraege}
        self._nw_nr = self._laufend(nachweise, lambda n: n.eintrag_id)
        stufen = (ElStufeVorgang.query.filter(ElStufeVorgang.nachweis_id.in_(list(self.nachweise_alle) or [0]))
                  .order_by(ElStufeVorgang.id).all())
        self.stufen = {v.id: v for v in stufen if v.nachweis_id in self.nachweise}
        self._st_nr = self._laufend(stufen, lambda v: v.nachweis_id)
        self.ergebnisse = {er.id: er for er in ElErgebnis.query.filter_by(rechtstraeger_id=rid, status='fest')}
        fundstellen = (ElFundstelle.query.join(ElErgebnis, ElErgebnis.id == ElFundstelle.ergebnis_id)
                       .filter(ElErgebnis.rechtstraeger_id == rid).order_by(ElFundstelle.id).all())
        self.fundstellen_alle = {f.id: f for f in fundstellen}
        self.fundstellen = {i: f for i, f in self.fundstellen_alle.items() if f.ergebnis_id in self.ergebnisse}
        self._fs_nr = self._laufend(fundstellen, lambda f: f.ergebnis_id)
        self.glieder = {g.id: g for g in ElErgebnisKette.query.filter_by(rechtstraeger_id=rid)}
        self._glied_von_verkn = {g.verknuepfung_id: g for g in self.glieder.values()
                                 if g.ereignis == 'verknuepfung' and g.verknuepfung_id}
        saetze = ElStundensatz.query.filter_by(rechtstraeger_id=rid).order_by(ElStundensatz.id).all()
        self.saetze = {s.id: s for s in saetze}
        self._sv_nr = {s.id: i for i, s in enumerate(saetze, 1)}
        self.bewertungen = {bw.id: bw for bw in ElBewertung.query.filter_by(rechtstraeger_id=rid)}
        self.staende = {js.id: js for js in ElJahresstand.query.filter_by(rechtstraeger_id=rid)}
        self._arten = {a.id: a for a in ElTaetigkeitsart.query}
        self._versionen = {}

    @staticmethod
    def _laufend(zeilen, eltern):
        """Laufende Nummer 1, 2, ... je Elternteil in ID-Reihenfolge (zeilen sind nach ID sortiert)."""
        zaehler, erg = defaultdict(int), {}
        for z in zeilen:
            zaehler[eltern(z)] += 1
            erg[z.id] = zaehler[eltern(z)]
        return erg

    # --- fachliche Schluessel --------------------------------------------------------------------------------
    def el_nr(self, eintrag_id):
        e = self.eintraege.get(eintrag_id) if eintrag_id else None
        if eintrag_id and e is None:
            e = db.session.get(ElEintrag, eintrag_id)
        return EL.nummer(e) if e is not None else None

    def er_nr(self, ergebnis_id):
        er = self.ergebnisse.get(ergebnis_id) if ergebnis_id else None
        if ergebnis_id and er is None:
            er = db.session.get(ElErgebnis, ergebnis_id)
        return ER.nummer(er) if er is not None else None

    def nachweis_schluessel(self, n):
        return f'{self.el_nr(n.eintrag_id)}/N{self._nw_nr[n.id]}'

    def stufe_schluessel(self, v):
        return f'{self.nachweis_schluessel(self.nachweise_alle[v.nachweis_id])}/S{self._st_nr[v.id]}'

    def fundstelle_schluessel(self, f):
        return f'{self.er_nr(f.ergebnis_id)}/F{self._fs_nr[f.id]}'

    def sv_schluessel(self, satz_id):
        return f'SV-{self._sv_nr[satz_id]}'

    def art_schluessel(self, art_id):
        return self._arten[art_id].schluessel if art_id is not None else None

    def version(self, version_id):
        if version_id not in self._versionen:
            self._versionen[version_id] = db.session.get(ElTaetigkeitsartVersion, version_id)
        return self._versionen[version_id]

    # --- Bausteine ---------------------------------------------------------------------------------------------
    def kandidaten(self):
        """[(art, bezug_id)] aller Bausteine in Verfahrensreihenfolge (ARTEN, dann Zeilen-ID)."""
        je_art = {
            'stundensatz': self.saetze, 'bewertung': self.bewertungen, 'eintrag': self.eintraege,
            'rueckfrage': {i: e for i, e in self.eintraege.items() if e.begruendungen},
            'nachweis': self.nachweise, 'stufe': self.stufen, 'glied': self.glieder, 'fundstelle': self.fundstellen,
            'jahresstand': self.staende, 'jahresstand_intern': self.staende}
        return [(art, i) for art in ARTEN for i in sorted(je_art[art])]

    def zeile(self, art, bezug_id):
        quelle = {'stundensatz': self.saetze, 'bewertung': self.bewertungen, 'eintrag': self.eintraege,
                  'rueckfrage': self.eintraege, 'nachweis': self.nachweise, 'stufe': self.stufen,
                  'glied': self.glieder, 'fundstelle': self.fundstellen, 'jahresstand': self.staende,
                  'jahresstand_intern': self.staende}.get(art)
        z = quelle.get(bezug_id) if quelle is not None else None
        if art == 'rueckfrage' and z is not None and not z.begruendungen:
            return None
        return z

    def baustein(self, art, bezug_id):
        """(schluessel, inhalt) des Bausteins oder None, wenn es ihn (so) nicht gibt."""
        z = self.zeile(art, bezug_id)
        if z is None:
            return None
        return getattr(self, f'_b_{art}')(z)

    # --- Inhalte je Art ----------------------------------------------------------------------------------------
    def _b_stundensatz(self, s):
        return self.sv_schluessel(s.id), {
            'nr': self._sv_nr[s.id], 'taetigkeitsart': self.art_schluessel(s.taetigkeitsart_id),
            'gueltig_ab': _d(s.gueltig_ab), 'cent_pro_stunde': s.cent_pro_stunde, 'begruendung': s.begruendung,
            'angelegt_am': _t(s.angelegt_am)}

    def _b_bewertung(self, bw):
        saetze = [{'satz': self.sv_schluessel(x['id']), 'taetigkeitsart': self.art_schluessel(x.get('taetigkeitsart_id')),
                   'gueltig_ab': x['gueltig_ab'], 'cent_pro_stunde': x['cent_pro_stunde']}
                  for x in json.loads(bw.saetze)]
        return f'BW-{bw.nr}', {'nr': bw.nr, 'saetze': saetze, 'grund': bw.grund, 'angelegt_am': _t(bw.angelegt_am)}

    def _b_eintrag(self, e):
        v = self.version(e.taetigkeitsart_version_id) if e.taetigkeitsart_version_id else None
        b = db.session.get(Buchung, e.buchung_id) if e.buchung_id else None
        p = db.session.get(ElPerson, e.person_id)
        teil = None
        if e.teil_nr is not None:
            teil = {'nr': e.teil_nr, 'anzahl': e.teil_anzahl, 'teil_von': self.el_nr(e.teil_von_id),
                    'gesamt_von': _d(e.gesamt_von), 'gesamt_bis': _d(e.gesamt_bis), 'gesamt_minuten': e.gesamt_minuten}
        return EL.nummer(e), {
            'nummer': EL.nummer(e), 'art': e.art, 'kette_nr': e.kette_nr, 'zeitraum_art': e.zeitraum_art,
            'von': _d(e.von), 'bis': _d(e.bis), 'uhr_von': e.uhr_von, 'uhr_bis': e.uhr_bis, 'minuten': e.minuten,
            'taetigkeit': e.taetigkeit,
            'taetigkeitsart': ({'schluessel': self.art_schluessel(v.taetigkeitsart_id), 'version': v.version,
                                'namen': json.loads(v.namen)} if v is not None else
                               {'schluessel': self.art_schluessel(e.taetigkeitsart_id), 'version': None, 'namen': None}),
            'erfassungsart': e.erfassungsart, 'umfang_belegt': bool(e.umfang_belegt), 'quelle': e.quelle,
            'methode': e.methode, 'schaetzgrundlage': e.schaetzgrundlage, 'herkunft': e.herkunft,
            'ki_werkzeug': e.ki_werkzeug, 'ki_art': e.ki_art, 'beitragsart': e.beitragsart,
            'buchung': B.nummer(b) if b is not None else None, 'person_art': p.art if p is not None else None,
            'aufteilung': json.loads(e.aufteilung) if e.aufteilung else None, 'teil': teil,
            'bezug': self.el_nr(e.bezug_id), 'ersetzt': self.el_nr(e.ersetzt_id), 'korrektur_grund': e.korrektur_grund,
            'erfasst_am': _t(e.erfasst_am), 'festgeschrieben_am': _t(e.festgeschrieben_am)}

    def _b_rueckfrage(self, e):
        # ohne den internen 'schluessel' der Rueckfrage (enthaelt Datenbank-IDs); 'bezug' nennt den anderen Eintrag
        liste = [{'pruefung': x.get('pruefung'), 'bezug': x.get('bezug'), 'text': x.get('text')}
                 for x in json.loads(e.begruendungen)]
        return f'{EL.nummer(e)}/R', {'eintrag': EL.nummer(e), 'begruendungen': liste}

    def _b_nachweis(self, n):
        return self.nachweis_schluessel(n), {
            'eintrag': self.el_nr(n.eintrag_id), 'nr': self._nw_nr[n.id], 'art': n.art,
            'original_name': n.original_name, 'mime': n.mime, 'groesse': n.groesse, 'sha256': n.sha256,
            'verweis': n.verweis, 'beschreibung': n.beschreibung, 'aus_der_zeit': bool(n.aus_der_zeit),
            'stufe_anfang': n.stufe, 'nachgereicht': bool(n.nachgereicht), 'hochgeladen_am': _t(n.hochgeladen_am)}

    def _b_stufe(self, v):
        n = self.nachweise_alle[v.nachweis_id]
        return self.stufe_schluessel(v), {'nachweis': self.nachweis_schluessel(n), 'nr': self._st_nr[v.id],
                                          'stufe': v.stufe, 'grund': v.grund, 'am': _t(v.am)}

    def _b_fundstelle(self, f):
        return self.fundstelle_schluessel(f), {
            'ergebnis': self.er_nr(f.ergebnis_id), 'nr': self._fs_nr[f.id], 'art': f.art, 'wert': f.wert,
            'beschreibung': f.beschreibung, 'original_name': f.original_name, 'mime': f.mime, 'groesse': f.groesse,
            'sha256': f.sha256, 'nachgetragen': bool(f.nachgetragen), 'angelegt_am': _t(f.angelegt_am)}

    def _glied_schluessel_verkn(self, verknuepfung_id):
        g = self._glied_von_verkn.get(verknuepfung_id) if verknuepfung_id else None
        return f'G{g.kette_nr}' if g is not None else None

    def _b_glied(self, g):
        inhalt = {'kette_nr': g.kette_nr, 'ereignis': g.ereignis, 'am': _t(g.am)}
        if g.ereignis == 'ergebnis':
            er = db.session.get(ElErgebnis, g.ergebnis_id)
            inhalt['ergebnis'] = {
                'nummer': ER.nummer(er), 'typ': er.typ, 'bezeichnung': er.bezeichnung, 'version': er.version,
                'datum': _d(er.datum), 'beschreibung': er.beschreibung, 'vorgaenger': self.er_nr(er.vorgaenger_id),
                'ersetzt': self.er_nr(er.ersetzt_id), 'korrektur_grund': er.korrektur_grund, 'lizenz': er.lizenz,
                'lizenz_text': er.lizenz_text, 'stufe': er.stufe, 'sr_art': er.sr_art, 'sr_amt': er.sr_amt,
                'sr_amt_text': er.sr_amt_text, 'sr_status': er.sr_status, 'sr_aktenzeichen': er.sr_aktenzeichen,
                'sr_anmeldedatum': _d(er.sr_anmeldedatum), 'sr_erteilungsdatum': _d(er.sr_erteilungsdatum),
                'sr_inhaber': er.sr_inhaber, 'erfasst_am': _t(er.erfasst_am),
                'festgeschrieben_am': _t(er.festgeschrieben_am)}
        elif g.ereignis == 'vorgang':
            v = db.session.get(ElErgebnisVorgang, g.vorgang_id)
            wert = v.wert
            if v.feld == 'storniert' and wert:       # Berichtigung: wert = Zeilen-ID des neuen Ergebnisses
                wert = self.er_nr(int(wert))
            f = self.fundstellen_alle.get(v.fundstelle_id) if v.fundstelle_id else None
            inhalt['vorgang'] = {'ergebnis': self.er_nr(v.ergebnis_id), 'feld': v.feld, 'wert': wert,
                                 'wert_text': v.wert_text,
                                 'fundstelle': self.fundstelle_schluessel(f) if f is not None else None,
                                 'gueltig_ab': _d(v.gueltig_ab), 'grund': v.grund, 'am': _t(v.am)}
        elif g.ereignis == 'verknuepfung':
            k = db.session.get(ElVerknuepfung, g.verknuepfung_id)
            inhalt['verknuepfung'] = {'eintrag': self.el_nr(k.eintrag_id), 'ergebnis': self.er_nr(k.ergebnis_id),
                                      'nachtraeglich': bool(k.nachtraeglich), 'herkunft': k.herkunft,
                                      'uebernommen_von': self._glied_schluessel_verkn(k.uebernommen_von_id),
                                      'grund': k.grund, 'am': _t(k.am)}
        elif g.ereignis == 'widerruf':
            w = db.session.get(ElVerknuepfungWiderruf, g.widerruf_id)
            inhalt['widerruf'] = {'verknuepfung': self._glied_schluessel_verkn(w.verknuepfung_id), 'grund': w.grund,
                                  'am': _t(w.am)}
        else:
            raise ValueError(f'Unbekanntes Ereignis „{g.ereignis}“.')
        return f'G{g.kette_nr}', inhalt

    def _stand_schluessel(self, js):
        return f'{js.jahr}/{"Z" if js.art == "zwischenstand" else ""}{js.nr}'

    def _b_jahresstand(self, js):
        vor = self.staende.get(js.vorgaenger_id) if js.vorgaenger_id else None
        return self._stand_schluessel(js), {
            'jahr': js.jahr, 'art': js.art, 'nr': js.nr, 'stichtag': _d(js.stichtag), 'kette_nr': js.kette_nr,
            'vorgaenger': self._stand_schluessel(vor) if vor is not None else None,
            'eintrag_kette_bis': js.eintrag_kette_bis, 'ergebnis_kette_bis': js.ergebnis_kette_bis,
            'bw_nr': js.bw_nr, 'schnappschuss_sha': js.schnappschuss_sha, 'angelegt_am': _t(js.angelegt_am)}

    def _b_jahresstand_intern(self, js):
        return f'{self._stand_schluessel(js)}/intern', {
            'stand': self._stand_schluessel(js), 'nachweis_bis': js.nachweis_bis, 'stufe_bis': js.stufe_bis,
            'grund': js.grund, 'veraenderung': json.loads(js.veraenderung) if js.veraenderung else None}


# --------------------------------------------------------------------------------------------------------------
# Anlegen (nur im Anker-Schritt, unter der Sperre)
# --------------------------------------------------------------------------------------------------------------

def blaetter(rt):
    return ElBlatt.query.filter_by(rechtstraeger_id=rt.id).order_by(ElBlatt.position).all()


def nachziehen(rt, zeitpunkt=None):
    """Legt fuer jeden Baustein ohne Blatt ein Blatt an (Aufrufer hat B._sperren(rt) und committet). Gibt die Liste
    ALLER Blatt-Pruefsummen in Positionsreihenfolge zurueck (fuer die Wurzel des Ankers)."""
    vorhanden = blaetter(rt)
    bekannt = {(b.art, b.bezug_id) for b in vorhanden}
    liste = [b.blatt for b in vorhanden]
    q = Quelle(rt)
    zeitpunkt = zeitpunkt or EL.jetzt()
    for art, bezug_id in q.kandidaten():
        if (art, bezug_id) in bekannt:
            continue
        schluessel, inhalt = q.baustein(art, bezug_id)
        salz = secrets.token_hex(32)
        b = ElBlatt(rechtstraeger_id=rt.id, position=len(liste), art=art, bezug_id=bezug_id, schluessel=schluessel,
                    verfahren=MB.VERFAHREN, salz=salz, blatt=MB.blatt(salz, art, schluessel, inhalt),
                    angelegt_am=zeitpunkt)
        db.session.add(b)
        liste.append(b.blatt)
    db.session.flush()
    return liste


# --------------------------------------------------------------------------------------------------------------
# Pruefen: aus den Ursprungsdaten + Salzen neu rechnen (P5)
# --------------------------------------------------------------------------------------------------------------

def pruefen(rt, q=None):
    """(fehler, neu_gerechnet): neu_gerechnet = Blatt-Pruefsummen in Positionsreihenfolge, berechnet aus den heutigen
    Ursprungsdaten und dem gespeicherten Salz (bei fehlendem Baustein: None)."""
    if not tabelle_da():
        return [], []
    fehler, erg = [], []
    q = q or Quelle(rt)
    for i, b in enumerate(blaetter(rt)):
        name = f'Blatt {b.position} ({ART_TEXT.get(b.art, b.art)} {b.schluessel})'
        if b.position != i:
            fehler.append(f'Mappen-Wurzel: an Stelle {i} steht Blatt {b.position} – Positionen nicht lückenlos.')
        if b.verfahren != MB.VERFAHREN:
            fehler.append(f'{name}: unbekanntes Verfahren {b.verfahren}.')
            erg.append(None)
            continue
        try:
            bs = q.baustein(b.art, b.bezug_id)
        except (KeyError, ValueError, TypeError, AttributeError) as f:
            bs, grund = None, f'nicht lesbar ({type(f).__name__})'
        else:
            grund = 'fehlt'
        if bs is None:
            fehler.append(f'{name}: Baustein {grund} – Blatt lässt sich nicht nachrechnen.')
            erg.append(None)
            continue
        schluessel, inhalt = bs
        neu = MB.blatt(b.salz, b.art, schluessel, inhalt)
        if schluessel != b.schluessel:
            fehler.append(f'{name}: fachlicher Schlüssel ist heute „{schluessel}“.')
        if neu != b.blatt:
            fehler.append(f'{name}: aus den heutigen Daten ergibt sich eine andere Blatt-Prüfsumme – Inhalt nach '
                          'dem Verankern verändert.')
        erg.append(neu)
    return fehler, erg


def _fundstelle_glied_nr(q, f):
    """kette_nr des Glieds, mit dem die Fundstelle in die Ergebnis-Kette kam: nachgetragen -> Glied ihres Vorgangs
    'fundstelle_hinzu'; sonst das erste Glied ihres Ergebnisses (Festschreiben). None, wenn es keins gibt."""
    if not hasattr(q, '_fs_glied'):
        glied_von_vorgang = {g.vorgang_id: g.kette_nr for g in q.glieder.values() if g.vorgang_id}
        erstes = {}
        for g in q.glieder.values():
            if g.ergebnis_id and (g.ergebnis_id not in erstes or g.kette_nr < erstes[g.ergebnis_id]):
                erstes[g.ergebnis_id] = g.kette_nr
        hinzu = (ElErgebnisVorgang.query.filter(ElErgebnisVorgang.feld == 'fundstelle_hinzu',
                                                ElErgebnisVorgang.fundstelle_id.in_(list(q.fundstellen) or [0])).all())
        vorgang = {v.fundstelle_id: v.id for v in hinzu}
        q._fs_glied = {i: (glied_von_vorgang.get(vorgang.get(i)) if fs.nachgetragen else erstes.get(fs.ergebnis_id))
                       for i, fs in q.fundstellen.items()}
    return q._fs_glied.get(f.id)


def abgedeckt(q, a):
    """Bausteine, die es beim Anker a nachweislich schon gab -- abgeleitet NUR aus seinen linearen Feldern
    (Ketten-Enden, Nachweis- und Stufen-Grenze, BW-Nummer), nie aus Zeitstempeln: set((art, bezug_id)).
    Jeder davon MUSS ein Blatt innerhalb der Wurzel dieses Ankers haben (Position < blatt_anzahl), denn der Anker-
    Schritt legt unter derselben Sperre fuer alle vorhandenen Bausteine Blaetter an."""
    eintraege = {i for i, e in q.eintraege.items() if e.kette_nr <= a.eintrag_nr}
    nachweise = {i for i, n in q.nachweise.items()
                 if n.eintrag_id in eintraege and (not n.nachgereicht or i <= a.nachweis_bis)}
    bws = [bw for bw in q.bewertungen.values() if bw.nr <= a.bw_nr]
    staende = {i for i, js in q.staende.items() if js.kette_nr <= a.stand_nr}
    erg = {('eintrag', i) for i in eintraege}
    erg |= {('rueckfrage', i) for i in eintraege if q.eintraege[i].begruendungen}
    erg |= {('nachweis', i) for i in nachweise}
    erg |= {('stufe', i) for i, v in q.stufen.items() if v.nachweis_id in nachweise and i <= a.stufe_bis}
    erg |= {('glied', i) for i, g in q.glieder.items() if g.kette_nr <= a.ergebnis_nr}
    erg |= {('fundstelle', i) for i, f in q.fundstellen.items()
            if (_fundstelle_glied_nr(q, f) or a.ergebnis_nr + 1) <= a.ergebnis_nr}
    erg |= {('bewertung', bw.id) for bw in bws}
    erg |= {('stundensatz', x['id']) for bw in bws for x in json.loads(bw.saetze) if x['id'] in q.saetze}
    erg |= {(art, i) for i in staende for art in ('jahresstand', 'jahresstand_intern')}
    return erg


def fehlende_pruefen(q, positionen, a):
    """Fehler, wenn ein beim Anker a schon vorhandener Baustein (abgedeckt()) kein Blatt innerhalb seiner Wurzel hat.
    positionen = {(art, bezug_id): position} der gespeicherten Blaetter."""
    tag = a.datum.strftime('%d.%m.%Y')
    fehler = []
    for art, i in sorted(abgedeckt(q, a), key=lambda x: (ARTEN.index(x[0]), x[1])):
        pos = positionen.get((art, i))
        if pos is None or pos >= a.blatt_anzahl:
            try:
                name = f'{ART_TEXT[art]} {q.baustein(art, i)[0]}'
            except (KeyError, ValueError, TypeError, AttributeError, IndexError):
                name = ART_TEXT.get(art, art)
            wo = 'hat kein Blatt' if pos is None else f'hat erst Blatt {pos}'
            fehler.append(f'Anker vom {tag}: {name} gab es schon, {wo} innerhalb der Mappen-Wurzel '
                          f'({a.blatt_anzahl} Blätter) – Baustein beim Verankern ausgelassen.')
    return fehler


def wurzel_aus(neu_gerechnet, n, memo=None):
    """Wurzel ueber die ersten n neu gerechneten Blaetter; None, wenn eines fehlt oder es weniger als n gibt."""
    teil = neu_gerechnet[:n]
    if len(teil) < n or any(x is None for x in teil):
        return None
    return MB.wurzel(teil, memo=memo)


# --------------------------------------------------------------------------------------------------------------
# Verankerungsstatus (P4)
# --------------------------------------------------------------------------------------------------------------

STATUS_NICHT = 'nicht_verankert'
STATUS_SERVER = 'server'
STATUS_VERSANDT = 'versandt'
STATUS_TEXT = {
    STATUS_NICHT: 'noch in keiner Mappen-Wurzel enthalten',
    STATUS_SERVER: 'serverseitig verankert: in der Mappen-Wurzel eines Ankers auf dem Server, noch nicht per Mail '
                   'versandt',
    STATUS_VERSANDT: 'in einer per Mail versandten Mappen-Wurzel enthalten',
}
EXTERN_TEXT = ('Unabhängig extern bestätigt ist ein Inhalt erst, wenn die Mappen-Wurzel mit einer unabhängigen '
               'Ankerkopie (Wochenmail oder MCC-Ablage) abgeglichen wurde – durch das Prüfprogramm der Mappe oder '
               'das MCC. Der Server stellt das nie selbst fest.')
ZEITPUNKT_TEXT = ('Über die Mappen-Wurzel nachweisbar ist ein Inhalt frühestens ab dem Datum des ersten Ankers, '
                  'dessen Wurzel ihn enthält – keine rückwirkende Datierung. Den früheren Schutz durch die linearen '
                  'Prüfsummen-Ketten zeigt nur das vollständige Nachrechnen auf dem Server.')


def verankerung(rt):
    """Zahlen fuer die Pruefseite: Bausteine gesamt, ohne Blatt, in einer Server-Wurzel, in einer versandten Wurzel,
    Datum des ersten Ankers mit Wurzel. Nie eine Aussage „extern bestaetigt“."""
    q = Quelle(rt)
    kandidaten = q.kandidaten()
    if tabelle_da():
        bekannt = {(b.art, b.bezug_id) for b in blaetter(rt)}
    else:
        bekannt = set()
    mit = (ElAnker.query.filter(ElAnker.rechtstraeger_id == rt.id, ElAnker.wurzel.isnot(None))
           .order_by(ElAnker.datum).all())
    versandt = (ElAnker.query.join(ElAnkerVersand, ElAnkerVersand.anker_id == ElAnker.id)
                .filter(ElAnker.rechtstraeger_id == rt.id, ElAnker.wurzel.isnot(None)).all())
    return {'bausteine': len(kandidaten), 'ohne_blatt': sum(1 for k in kandidaten if k not in bekannt),
            'server': max((a.blatt_anzahl for a in mit), default=0),
            'versandt': max((a.blatt_anzahl for a in versandt), default=0),
            'erster_anker': mit[0].datum if mit else None}


def status(rt, art, bezug_id):
    """{'status', 'seit', 'versandt_seit'} fuer einen Baustein: seit = Datum des ersten Ankers, dessen Wurzel ihn
    enthaelt; versandt_seit = Datum des ersten per Mail versandten solchen Ankers."""
    b = ElBlatt.query.filter_by(rechtstraeger_id=rt.id, art=art, bezug_id=bezug_id).first() if tabelle_da() else None
    if b is None:
        return {'status': STATUS_NICHT, 'seit': None, 'versandt_seit': None}
    erster = (ElAnker.query.filter(ElAnker.rechtstraeger_id == rt.id, ElAnker.blatt_anzahl > b.position)
              .order_by(ElAnker.datum).first())
    if erster is None:
        return {'status': STATUS_NICHT, 'seit': None, 'versandt_seit': None}
    v = (ElAnker.query.join(ElAnkerVersand, ElAnkerVersand.anker_id == ElAnker.id)
         .filter(ElAnker.rechtstraeger_id == rt.id, ElAnker.blatt_anzahl > b.position)
         .order_by(ElAnker.datum).first())
    return {'status': STATUS_VERSANDT if v is not None else STATUS_SERVER, 'seit': erster.datum,
            'versandt_seit': v.datum if v is not None else None}
