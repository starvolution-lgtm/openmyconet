"""anker_ausgabe.py -- Kettenanker beider Bereiche fuer das lokale MCC (Stufe EL3a, 07.12.2026; Umsetzungsplan EL3,
Frage 2: das MCC holt beim „↻ Prüfen“ NUR LESEND die Anker von Finanzen und Eigenleistung, legt sie im Kontrollzentrum
unter Buchhaltung/Anker/ ab (nur anhaengen) und meldet Abweichungen rot).

Ausgabe (`flask anker-ausgeben`, eine JSON-Zeile in deploy/mcc_lage.sh):
  {'format': 1, 'zeit': ..., 'finanzen': {kurz: [{datum, kette_nr, nummer, pruefsumme}]},
   'eigenleistung': {kurz: [{datum, eintrag_nr, ...}]}, 'pruefung': {'finanzen': [fehler], 'eigenleistung': [fehler]}}
'pruefung' = die Server-Pruefung „gespeicherte Anker passen zu den heutigen Daten“. Aendert nichts.
"""
from omn import buchhaltung as B
from omn.extensions import db
from omn.models import FinKettenanker, Rechtstraeger

FORMAT = 1


def veroeffentlichung_felder(a):
    """Stufe B4a/EL4a: Ende der Kette der Veroeffentlichungen -- NUR bei Ankern, die eines tragen (das MCC vergleicht
    mit der Ablage byte-genau; aeltere Anker behalten genau ihre bisherige Ausgabe)."""
    if a.veroeffentlichung_nr is None and a.veroeffentlichung_pruefsumme is None:
        return {}
    return {'veroeffentlichung_nr': a.veroeffentlichung_nr, 'veroeffentlichung_pruefsumme': a.veroeffentlichung_pruefsumme}


def ausgabe():
    erg = {'format': FORMAT, 'zeit': B.jetzt().isoformat(), 'finanzen': {}, 'eigenleistung': {},
           'pruefung': {'finanzen': [], 'eigenleistung': []}}
    insp = db.inspect(db.engine)
    if not insp.has_table('rechtstraeger') or not insp.has_table('fin_kettenanker'):
        return erg
    from omn import zahlungseingang as Z
    el_da = insp.has_table('el_anker')
    if el_da:
        from omn import eigenleistung_anker as EA
    for rt in Rechtstraeger.query.order_by(Rechtstraeger.id):
        erg['finanzen'][rt.kurz] = [{'datum': a.datum.isoformat(), 'kette_nr': a.kette_nr, 'nummer': a.nummer,
                                     'pruefsumme': a.pruefsumme, **veroeffentlichung_felder(a)}
                                    for a in FinKettenanker.query.filter_by(rechtstraeger_id=rt.id)
                                    .order_by(FinKettenanker.datum)]
        erg['pruefung']['finanzen'] += [f'{rt.kurz}: {f}' for f in Z.anker_pruefen(rt)]
        if el_da:
            erg['eigenleistung'][rt.kurz] = [EA.ausgabe(a) for a in EA.anker(rt)]
            erg['pruefung']['eigenleistung'] += [f'{rt.kurz}: {f}' for f in EA.anker_pruefen(rt)]
    db.session.rollback()
    return erg
