"""Admin: Eigenleistungsdokumentation (/admin/eigenleistung), Stufe EL1a (06.12.2026). Logik: omn/eigenleistung.py.

Eigener Menuepunkt neben „Finanzen“ (Entscheidung 06.12.2026), raeumlich getrennt von den Geldzahlen. Nur Superadmin,
CSRF (admin_bp), aendernde Aktionen nur per POST, jede Aenderung im Audit-Log; /admin/* cacht der Service Worker nie.
"""
import json
import os
import re

from flask import abort, flash, redirect, render_template, request, send_file, session, url_for

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_ergebnisse as ER
from omn import eigenleistung_verknuepfung as VK
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, role_required
from omn.extensions import db
from omn.models import Buchung, ElEintrag, ElNachweis, ElPerson, ElTaetigkeitsart

UNTERSEITEN = (('admin.eigenleistung_uebersicht', 'Übersicht'), ('admin.eigenleistung_liste', 'Einträge'),
               ('admin.eigenleistung_neu', '+ Neuer Eintrag'), ('admin.eigenleistung_sammel', 'Sammelerfassung'),
               ('admin.eigenleistung_jahr', 'Jahresübersicht'), ('admin.eigenleistung_seit', 'Seit Projektbeginn'),
               ('admin.eigenleistung_ergebnisse', 'Ergebnisse'), ('admin.eigenleistung_bewertung', 'Satz & Bewertung'),
               ('admin.eigenleistung_jahresstaende', 'Jahresstände'), ('admin.eigenleistung_exporte', 'Exporte'), ('admin.eigenleistung_mappen', 'Nachweismappe'),
               ('admin.eigenleistung_veroeffentlichung', 'Veröffentlichung'), ('admin.eigenleistung_pruefung', 'Prüfung'), ('admin.eigenleistung_arten', 'Tätigkeitsarten'))
SAMMEL_ZEILEN = 12


def _von():
    return session.get('admin_username', '') or None


def _rt():
    """Rechtstraeger (aus der Finanzverwaltung) + Grunddaten der Eigenleistung; beim ersten Aufruf anlegen (Audit)."""
    if B.grunddaten_sicherstellen(_von() or 'system'):
        db.session.commit()
        protokollieren('buchhaltung_eingerichtet', 'Rechtsträger, Konten, Kategorien, Bereiche')
    rt = B.rechtstraeger()
    if EL.grunddaten_sicherstellen(rt, _von() or 'system'):
        db.session.commit()
        protokollieren('eigenleistung_eingerichtet', 'Tätigkeitsarten, interne Person')
    return rt


def _seite(vorlage, rt, **kw):
    return render_template(vorlage, EL=EL, rt=rt, unterseiten=UNTERSEITEN, beginn=EL.projektbeginn(rt),
                           bereich_name={b.id: b.name for b in B.bereiche(nur_aktiv=False)},
                           person_name={p.id: p.name for p in ElPerson.query.filter_by(rechtstraeger_id=rt.id)},
                           **kw)


def _eintrag_oder_404(eintrag_id, rt):
    e = db.session.get(ElEintrag, eintrag_id)
    if e is None or e.rechtstraeger_id != rt.id:
        abort(404)
    return e


def _nachweis_oder_404(nachweis_id, rt):
    n = db.session.get(ElNachweis, nachweis_id)
    if n is None:
        abort(404)
    _eintrag_oder_404(n.eintrag_id, rt)
    return n


def _ohne_beginn(rt):
    if EL.projektbeginn(rt) is None:
        flash('Bitte zuerst den Projektbeginn festlegen.', 'error')
        return redirect(url_for('admin.eigenleistung_uebersicht'))
    return None


def _zahl(roh):
    roh = (roh or '').strip()
    return int(roh) if roh.isdigit() else None


# --------------------------------------------------------------------------------------------------------------
# Uebersicht + Projektbeginn
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/eigenleistung')
@role_required('superadmin')
def eigenleistung_uebersicht():
    rt = _rt()
    jahr = EL.heute().year
    im_jahr = [e for e in EL.aktive(rt) if e.jahr == jahr]
    letzte = (ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='fest')
              .order_by(ElEintrag.kette_nr.desc()).limit(8).all())
    from omn import eigenleistung_bewertung as BW
    bw = BW.aktuelle_bewertung(rt)
    return _seite('eigenleistung_uebersicht.html', rt, jahr=jahr, summen=EL.summen(im_jahr), anzahl=len(im_jahr),
                  bw=bw, wert=BW.bewertung_summe(im_jahr, bw), BW=BW,
                  entwuerfe=EL.entwuerfe(rt), letzte=letzte, storniert=EL.stornierte_ids(rt))


@admin_bp.route('/admin/eigenleistung/projektbeginn', methods=['POST'])
@role_required('superadmin')
def eigenleistung_projektbeginn():
    rt = _rt()
    try:
        datum = B.datum_lesen(request.form.get('projektbeginn'), was='den Projektbeginn')
        alt, betroffene = EL.projektbeginn_setzen(rt, datum, _von(), bestaetigt=request.form.get('bestaetigt') == '1')
        db.session.commit()
    except (EL.ElFehler, B.BuchungsFehler) as f:
        db.session.rollback()
        flash(str(f), 'error')
        return redirect(url_for('admin.eigenleistung_uebersicht'))
    protokollieren('eigenleistung_projektbeginn',
                   f'{alt.strftime("%d.%m.%Y") if alt else "–"} → {datum:%d.%m.%Y}'
                   + (f' ({len(betroffene)} Einträge davor, bleiben gültig)' if betroffene else ''))
    flash(f'Projektbeginn: {datum:%d.%m.%Y}.' + (f' {len(betroffene)} Eintrag/Einträge liegen davor – sie bleiben gültig '
                                                 'und werden in der Prüfung gemeldet.' if betroffene else ''), 'info')
    return redirect(url_for('admin.eigenleistung_uebersicht'))


# --------------------------------------------------------------------------------------------------------------
# Liste + Detail
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/eigenleistung/eintraege')
@role_required('superadmin')
def eigenleistung_liste():
    rt = _rt()
    jahr = request.args.get('jahr', type=int)
    status = request.args.get('status', '')
    text = (request.args.get('q') or '').strip()[:80]
    jahre = sorted({e.jahr for e in ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='fest')}
                   | {EL.heute().year}, reverse=True)
    return _seite('eigenleistung_liste.html', rt, eintraege=EL.suche(rt, jahr, status, text), jahr=jahr, jahre=jahre,
                  status=status, text=text, storniert=EL.stornierte_ids(rt))


@admin_bp.route('/admin/eigenleistung/<int:eintrag_id>')
@role_required('superadmin')
def eigenleistung_detail(eintrag_id):
    rt = _rt()
    e = _eintrag_oder_404(eintrag_id, rt)
    teile = EL.gruppe(e) if e.status == 'fest' and e.art == 'eintrag' else [e]
    kette_ok = (not EL.kette_pruefen(rt)) if e.status == 'fest' else None
    ok, warum = EL.korrigierbar(e)
    return _seite('eigenleistung_detail.html', rt, e=e, teile=teile, kette_ok=kette_ok, nachweise=EL.nachweise(e),
                  ER=ER, VK=VK, vk_gruppen=VK.gruppen(VK.verknuepfungen_eintrag(e)), vormerkungen=VK.vormerkungen(e),
                  vk_waehlbar=VK.waehlbare_ergebnisse(rt) if e.status == 'fest' and e.art == 'eintrag' else [],
                  vk_aktiv={er.id for er in VK.aktive_ergebnisse(e)} if e.status == 'fest' else set(),
                  verlauf=EL.verlauf(e), storniert=EL.ist_storniert(e), korrigierbar=ok, warum=warum,
                  bezug=db.session.get(ElEintrag, e.bezug_id) if e.bezug_id else None,
                  ersetzt=db.session.get(ElEintrag, e.ersetzt_id) if e.ersetzt_id else None,
                  buchung=db.session.get(Buchung, e.buchung_id) if e.buchung_id else None,
                  buchung_nr=B.nummer(db.session.get(Buchung, e.buchung_id)) if e.buchung_id else '',
                  begruendungen=json.loads(e.begruendungen) if e.begruendungen else [],
                  teile_vorschau=EL.teile_berechnen(e) if e.status == 'entwurf' and len(EL.jahre(e)) > 1 else [],
                  berichtigung=EL.berichtigung_entwurf(e) if e.status == 'fest' else None)


# --------------------------------------------------------------------------------------------------------------
# Formular (neu / Entwurf bearbeiten)
# --------------------------------------------------------------------------------------------------------------

def _buchung_lesen(rt, roh):
    roh = (roh or '').strip().upper()
    if not roh:
        return None
    m = re.fullmatch(r'B-(\d{4})-(\d{1,4})', roh)
    b = Buchung.query.filter_by(rechtstraeger_id=rt.id, jahr=int(m.group(1)), nr=int(m.group(2)),
                                status='fest').first() if m else None
    if b is None:
        raise EL.ElFehler(f'Buchung „{roh}“ nicht gefunden (Form: B-2026-0007, festgeschrieben).')
    return b.id


def _aufteilung_lesen(e, form):
    if len(EL.jahre(e)) < 2:
        return None
    werte = {}
    for j in EL.jahre(e):
        roh = (form.get(f'aufteilung_{j}') or '').strip()
        if roh:
            werte[str(j)] = 0 if roh in ('0', '0,0', '0:00') else EL.minuten_lesen(roh)
    if not werte:
        return None
    for j in EL.jahre(e):
        werte.setdefault(str(j), 0)
    return json.dumps(werte, sort_keys=True)


def _formular_lesen(e, rt):
    f = request.form
    art = f.get('zeitraum_art', 'tag')
    e.zeitraum_art = art
    e.von, e.bis = EL.zeitraum_bestimmen(art, f.get('datum'), f.get('monat'), f.get('von'), f.get('bis'))
    e.uhr_von = EL.uhr_lesen(f.get('uhr_von')) if art == 'tag' else None
    e.uhr_bis = EL.uhr_lesen(f.get('uhr_bis')) if art == 'tag' else None
    e.herkunft = f.get('herkunft', '')
    e.minuten = EL.minuten_lesen(f.get('stunden'), pflicht=e.herkunft != 'dritter')
    e.taetigkeit = ' '.join((f.get('taetigkeit') or '').split())[:300]
    e.taetigkeitsart_id = _zahl(f.get('taetigkeitsart_id'))
    e.bereich_id = _zahl(f.get('bereich_id'))
    e.erfassungsart = f.get('erfassungsart', '')
    e.umfang_belegt = e.erfassungsart == 'dokumentiert' and f.get('umfang_belegt') == '1'
    rek = e.erfassungsart == 'rekonstruiert'
    e.quelle = (f.get('quelle') or '').strip()[:500] or None if rek else None
    e.methode = (f.get('methode') or '').strip()[:500] or None if rek else None
    e.schaetzgrundlage = ((f.get('schaetzgrundlage') or '').strip()[:500] or None
                          if e.erfassungsart == 'geschaetzt' else None)
    e.ki_werkzeug = (f.get('ki_werkzeug') or '').strip()[:80] or None if e.herkunft == 'ki' else None
    e.ki_art = (f.get('ki_art') or None) if e.herkunft == 'ki' else None
    if e.herkunft == 'dritter':
        p = EL.externe_person(rt, _zahl(f.get('person_id')), f.get('person_neu'), f.get('einwilligung') == '1', _von())
        e.person_id = p.id
        e.beitragsart = f.get('beitragsart') or None
        e.buchung_id = _buchung_lesen(rt, f.get('buchung_nr')) if e.beitragsart == 'beauftragt' else None
    else:
        e.person_id = EL.interne_person(rt).id
        e.beitragsart = None
        e.buchung_id = None
    e.aufteilung = _aufteilung_lesen(e, f)
    if e.ersetzt_id:
        e.korrektur_grund = (f.get('grund') or '').strip()[:300]


def _datei_aus_formular():
    datei = request.files.get('nachweis_datei')
    if datei is not None and datei.filename:
        return datei, None
    geladen = B.zwischen_laden(request.form.get('zwischen'))
    return (geladen[0], request.form.get('zwischen')) if geladen else (None, None)


def _nachweis_aus_formular(e, nachgereicht=False):
    """Datei und/oder Verweis aus dem Formular anlegen. Liefert die angelegten Nachweise."""
    f = request.form
    stufe = f.get('nachweis_stufe', 'intern')
    aus_der_zeit = f.get('nachweis_aus_der_zeit') == '1'
    beschreibung = f.get('nachweis_beschreibung', '')
    neu = []
    datei, zwischen = _datei_aus_formular()
    if datei is not None:
        neu.append(EL.nachweis_datei_speichern(e, datei, _von(), aus_der_zeit, stufe, beschreibung, nachgereicht))
    if (f.get('nachweis_verweis') or '').strip():
        neu.append(EL.nachweis_verweis_anlegen(e, f.get('nachweis_verweis'), _von(), aus_der_zeit, stufe, beschreibung,
                                               nachgereicht))
    return neu, zwischen


def _stunden_feld(minuten):
    if minuten is None:
        return ''
    return f'{minuten // 60}:{minuten % 60:02d}' if minuten % 60 else str(minuten // 60)


def _vorbelegung(e):
    """Formularwerte aus einem Entwurf (bearbeiten) bzw. Startwerte (neu)."""
    if e is None:
        return {'zeitraum_art': 'tag', 'datum': EL.heute().isoformat(), 'herkunft': 'eigen', 'nachweis_stufe': 'intern'}
    w = {'zeitraum_art': e.zeitraum_art, 'datum': e.von.isoformat(), 'monat': e.von.strftime('%Y-%m'),
         'von': e.von.isoformat(), 'bis': e.bis.isoformat(), 'uhr_von': EL.uhr_text(e.uhr_von),
         'uhr_bis': EL.uhr_text(e.uhr_bis), 'stunden': _stunden_feld(e.minuten), 'taetigkeit': e.taetigkeit,
         'taetigkeitsart_id': str(e.taetigkeitsart_id or ''), 'bereich_id': str(e.bereich_id or ''),
         'erfassungsart': e.erfassungsart, 'umfang_belegt': '1' if e.umfang_belegt else '', 'quelle': e.quelle or '',
         'methode': e.methode or '', 'schaetzgrundlage': e.schaetzgrundlage or '', 'herkunft': e.herkunft,
         'ki_werkzeug': e.ki_werkzeug or '', 'ki_art': e.ki_art or '', 'beitragsart': e.beitragsart or '',
         'person_id': str(e.person_id) if e.herkunft == 'dritter' else '',
         'buchung_nr': B.nummer(db.session.get(Buchung, e.buchung_id)) if e.buchung_id else '',
         'grund': e.korrektur_grund or '', 'nachweis_stufe': 'intern'}
    for jahr, minuten in (EL.aufteilung_lesen(e) or {}).items():
        w[f'aufteilung_{jahr}'] = _stunden_feld(minuten) or '0'
    return w


def _formular(rt, modus, e=None, original=None):
    zwischen = None
    if request.method == 'POST':
        datei = request.files.get('nachweis_datei')
        if datei is not None and datei.filename:
            zwischen = B.zwischen_ablegen(datei)
        elif B.zwischen_laden(request.form.get('zwischen')):
            zwischen = (request.form.get('zwischen'), B.zwischen_laden(request.form.get('zwischen'))[1])
    return _seite('eigenleistung_formular.html', rt, modus=modus, e=e, original=original,
                  form=request.form if request.method == 'POST' else None, zwischen=zwischen,
                  werte=request.form if request.method == 'POST' else _vorbelegung(e),
                  arten=EL.taetigkeitsarten(), bereiche=B.bereiche(), personen=EL.externe_personen(rt),
                  heute=EL.heute(), ER=ER, vk_waehlbar=VK.waehlbare_ergebnisse(rt),
                  vorgemerkt=({int(i) for i in request.form.getlist('ergebnis_ids') if i.isdigit()}
                              if request.method == 'POST' else {er.id for er in VK.vormerkungen(e)} if e else set()))


def _nachweise_protokollieren(e, liste):
    for n in liste:
        protokollieren('eigenleistung_nachweis', f'{EL.nummer(e) if e.status == "fest" else "Entwurf"} '
                       f'{"nachgereicht " if n.nachgereicht else ""}{n.original_name or n.verweis} '
                       f'({n.sha256[:12] + "…" if n.sha256 else "Verweis"}, {n.stufe})')


def _protokoll_text(e):
    return f'„{e.taetigkeit}“ {EL.zeitraum_text(e)} {EL.stunden(e.minuten)}'


@admin_bp.route('/admin/eigenleistung/neu', methods=['GET', 'POST'])
@role_required('superadmin')
def eigenleistung_neu():
    rt = _rt()
    if (umleitung := _ohne_beginn(rt)) is not None:
        return umleitung
    if request.method == 'GET':
        return _formular(rt, 'neu')
    e = ElEintrag(rechtstraeger_id=rt.id, status='entwurf', art='eintrag', erfasst_am=EL.jetzt(), erfasst_von=_von())
    try:
        with db.session.no_autoflush:
            _formular_lesen(e, rt)
            EL.pruefen(e, zum_festschreiben=False)
        db.session.add(e)
        db.session.flush()
        angelegt, zwischen = _nachweis_aus_formular(e)
        VK.vormerken(e, request.form.getlist('ergebnis_ids'), _von())
        db.session.commit()
    except EL.ElFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return _formular(rt, 'neu')
    B.zwischen_entfernen(zwischen)
    protokollieren('eigenleistung_entwurf', _protokoll_text(e))
    _nachweise_protokollieren(e, angelegt)
    flash('Als Entwurf gespeichert. Er zählt erst nach dem Festschreiben.', 'info')
    return redirect(url_for('admin.eigenleistung_detail', eintrag_id=e.id))


@admin_bp.route('/admin/eigenleistung/<int:eintrag_id>/bearbeiten', methods=['GET', 'POST'])
@role_required('superadmin')
def eigenleistung_bearbeiten(eintrag_id):
    rt = _rt()
    e = _eintrag_oder_404(eintrag_id, rt)
    if e.status != 'entwurf':
        flash('Festgeschriebene Einträge sind unveränderbar – bitte „Korrigieren“ verwenden.', 'error')
        return redirect(url_for('admin.eigenleistung_detail', eintrag_id=e.id))
    original = db.session.get(ElEintrag, e.ersetzt_id) if e.ersetzt_id else None
    if request.method == 'GET':
        return _formular(rt, 'bearbeiten', e, original)
    try:
        with db.session.no_autoflush:
            _formular_lesen(e, rt)
            EL.pruefen(e, zum_festschreiben=False)
        angelegt, zwischen = _nachweis_aus_formular(e)
        VK.vormerken(e, request.form.getlist('ergebnis_ids'), _von())
        db.session.commit()
    except EL.ElFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return _formular(rt, 'bearbeiten', db.session.get(ElEintrag, eintrag_id), original)
    B.zwischen_entfernen(zwischen)
    protokollieren('eigenleistung_entwurf_geaendert', _protokoll_text(e))
    _nachweise_protokollieren(e, angelegt)
    flash('Entwurf gespeichert.', 'info')
    return redirect(url_for('admin.eigenleistung_detail', eintrag_id=e.id))


@admin_bp.route('/admin/eigenleistung/<int:eintrag_id>/loeschen', methods=['POST'])
@role_required('superadmin')
def eigenleistung_loeschen(eintrag_id):
    rt = _rt()
    e = _eintrag_oder_404(eintrag_id, rt)
    text = _protokoll_text(e)
    try:
        EL.entwurf_loeschen(e)
        db.session.commit()
    except EL.ElFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return redirect(url_for('admin.eigenleistung_detail', eintrag_id=eintrag_id))
    protokollieren('eigenleistung_entwurf_geloescht', text)
    flash('Entwurf gelöscht.', 'info')
    return redirect(url_for('admin.eigenleistung_liste'))


# --------------------------------------------------------------------------------------------------------------
# Sammelerfassung
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/eigenleistung/sammel', methods=['GET', 'POST'])
@role_required('superadmin')
def eigenleistung_sammel():
    rt = _rt()
    if (umleitung := _ohne_beginn(rt)) is not None:
        return umleitung
    fehler = []
    if request.method == 'POST':
        f = request.form
        art = f.get('zeitraum_art', 'tag')
        neu = []
        with db.session.no_autoflush:
            for i in range(SAMMEL_ZEILEN):
                if not ((f.get(f'stunden_{i}') or '').strip() or (f.get(f'taetigkeit_{i}') or '').strip()):
                    continue
                e = ElEintrag(rechtstraeger_id=rt.id, status='entwurf', art='eintrag', erfasst_am=EL.jetzt(),
                              erfasst_von=_von(), person_id=EL.interne_person(rt).id, zeitraum_art=art)
                try:
                    e.von, e.bis = EL.zeitraum_bestimmen(art, f.get(f'datum_{i}'), f.get(f'monat_{i}'))
                    e.minuten = EL.minuten_lesen(f.get(f'stunden_{i}'))
                    e.taetigkeit = ' '.join((f.get(f'taetigkeit_{i}') or '').split())[:300]
                    e.taetigkeitsart_id = _zahl(f.get(f'art_{i}'))
                    e.bereich_id = _zahl(f.get(f'bereich_{i}'))
                    e.erfassungsart = f.get(f'erfassungsart_{i}', '')
                    e.umfang_belegt = e.erfassungsart == 'dokumentiert' and f.get(f'umfang_{i}') == '1'
                    grundlage = (f.get(f'methode_{i}') or '').strip()[:500] or None
                    if e.erfassungsart == 'rekonstruiert':
                        e.quelle = (f.get(f'quelle_{i}') or '').strip()[:500] or None
                        e.methode = grundlage
                    elif e.erfassungsart == 'geschaetzt':
                        e.schaetzgrundlage = grundlage
                    e.herkunft = f.get(f'herkunft_{i}', 'eigen')
                    if e.herkunft == 'ki':
                        e.ki_werkzeug = (f.get('ki_werkzeug') or '').strip()[:80] or None
                        e.ki_art = f.get('ki_art') or None
                    elif e.herkunft != 'eigen':
                        raise EL.ElFehler('In der Sammelerfassung nur eigene Arbeit (auch KI-unterstützt); Beiträge '
                                          'Dritter bitte einzeln erfassen.')
                    EL.pruefen(e, zum_festschreiben=False)
                    neu.append(e)
                except EL.ElFehler as fe:
                    fehler.append(f'Zeile {i + 1}: {fe}')
        if not neu and not fehler:
            fehler.append('Keine Zeile ausgefüllt.')
        if not fehler:
            for e in neu:
                db.session.add(e)
            db.session.commit()
            for e in neu:
                protokollieren('eigenleistung_entwurf', _protokoll_text(e) + ' (Sammelerfassung)')
            flash(f'{len(neu)} Entwürfe angelegt. Nachweise bitte beim jeweiligen Eintrag ergänzen, dann festschreiben.',
                  'info')
            return redirect(url_for('admin.eigenleistung_liste', status='entwurf'))
        db.session.rollback()
    return _seite('eigenleistung_sammel.html', rt, fehler=fehler, form=request.form if request.method == 'POST' else {},
                  zeilen=SAMMEL_ZEILEN, arten=EL.taetigkeitsarten(), bereiche=B.bereiche(), heute=EL.heute())


# --------------------------------------------------------------------------------------------------------------
# Festschreiben (Vorschau mit Rueckfragen, dann POST)
# --------------------------------------------------------------------------------------------------------------

def _auswahl(rt, quelle):
    ids = [int(i) for i in quelle.getlist('ids') if str(i).isdigit()]
    return ElEintrag.query.filter(ElEintrag.id.in_(ids), ElEintrag.rechtstraeger_id == rt.id,
                                  ElEintrag.status == 'entwurf', ElEintrag.art == 'eintrag').all() if ids else []


@admin_bp.route('/admin/eigenleistung/festschreiben/vorschau')
@role_required('superadmin')
def eigenleistung_festschreiben_vorschau():
    rt = _rt()
    auswahl = _auswahl(rt, request.args)
    if not auswahl:
        flash('Bitte mindestens einen Entwurf auswählen.', 'error')
        return redirect(url_for('admin.eigenleistung_liste', status='entwurf'))
    return _seite('eigenleistung_festschreiben.html', rt, vorschau=EL.vorschau(rt, auswahl), eingaben={},
                  ER=ER, vk=VK.vorschau(auswahl), uebernahme_gewaehlt=None)


@admin_bp.route('/admin/eigenleistung/festschreiben', methods=['POST'])
@role_required('superadmin')
def eigenleistung_festschreiben():
    rt = _rt()
    auswahl = _auswahl(rt, request.form)
    if not auswahl:
        flash('Bitte mindestens einen Entwurf auswählen.', 'error')
        return redirect(url_for('admin.eigenleistung_liste', status='entwurf'))
    begruendungen = {k[len('begruendung_'):]: v for k, v in request.form.items() if k.startswith('begruendung_')}
    # Uebernahmen bei Berichtigungen: vorausgewaehlt, abwaehlbar (Robby 06.12.2026)
    gewaehlt = set(request.form.getlist('uebernahme'))
    abgewaehlt = set(request.form.getlist('uebernahme_angeboten')) - gewaehlt
    try:
        neu = EL.festschreiben(auswahl, _von(), begruendungen)
        vk_neu = VK.beim_festschreiben(rt, auswahl, _von(), abgewaehlt)
        db.session.commit()
    except EL.ElFehler as f:
        db.session.rollback()
        flash(f'Nichts festgeschrieben: {f}', 'error')
        auswahl = _auswahl(rt, request.form)
        return _seite('eigenleistung_festschreiben.html', rt, vorschau=EL.vorschau(rt, auswahl), eingaben=request.form,
                      ER=ER, vk=VK.vorschau(auswahl), uebernahme_gewaehlt=gewaehlt)
    for e in neu:
        if e.art == 'storno':
            protokollieren('eigenleistung_storniert', f'{EL.nummer(e)} hebt {EL.nummer(db.session.get(ElEintrag, e.bezug_id))} '
                           f'auf – Grund: {e.korrektur_grund}')
        else:
            protokollieren('eigenleistung_festgeschrieben', f'{EL.nummer(e)} {_protokoll_text(e)}'
                           + (f' – Begründungen: {e.begruendungen}' if e.begruendungen else ''))
    for g in VK.gruppen(vk_neu):
        protokollieren('eigenleistung_verknuepfung', f'{EL.nummer(g["wurzel"])} ↔ {ER.nummer(g["ergebnis"])} '
                       f'({VK.HERKUNFT_TEXT[g["herkunft"]]}{" – " + g["grund"] if g["grund"] else ""})')
    flash(f'{len(neu)} Eintrag/Einträge festgeschrieben: {", ".join(EL.nummer(e) for e in neu)}.', 'info')
    return redirect(url_for('admin.eigenleistung_liste'))


# --------------------------------------------------------------------------------------------------------------
# Korrektur
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/eigenleistung/<int:eintrag_id>/korrigieren', methods=['GET', 'POST'])
@role_required('superadmin')
def eigenleistung_korrigieren(eintrag_id):
    rt = _rt()
    e = _eintrag_oder_404(eintrag_id, rt)
    ok, warum = EL.korrigierbar(e)
    if not ok:
        flash(warum, 'error')
        return redirect(url_for('admin.eigenleistung_detail', eintrag_id=e.id))
    if request.method == 'GET':
        return _seite('eigenleistung_korrigieren.html', rt, e=e, teile=EL.gruppe(e))
    grund = request.form.get('grund', '')
    try:
        if request.form.get('aktion') == 'stornieren':
            neu = EL.stornieren(e, grund, _von())
            db.session.commit()
        else:
            d = EL.berichtigung_anlegen(e, grund, _von())
            db.session.commit()
    except EL.ElFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return redirect(url_for('admin.eigenleistung_korrigieren', eintrag_id=eintrag_id))
    if request.form.get('aktion') == 'stornieren':
        for s in neu:
            protokollieren('eigenleistung_storniert', f'{EL.nummer(s)} hebt {EL.nummer(db.session.get(ElEintrag, s.bezug_id))} '
                           f'auf – Grund: {s.korrektur_grund}')
        flash(f'Storniert: {", ".join(EL.nummer(s) for s in neu)}. Der Eintrag bleibt sichtbar, zählt aber nicht mehr.',
              'info')
        return redirect(url_for('admin.eigenleistung_detail', eintrag_id=e.id))
    protokollieren('eigenleistung_berichtigung_entwurf', f'zu {EL.nummer(e)} – Grund: {d.korrektur_grund}')
    flash('Berichtigungs-Entwurf angelegt. Beim Festschreiben wird der alte Eintrag in derselben Transaktion storniert.',
          'info')
    return redirect(url_for('admin.eigenleistung_bearbeiten', eintrag_id=d.id))


# --------------------------------------------------------------------------------------------------------------
# Nachweise
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/eigenleistung/<int:eintrag_id>/nachweis', methods=['POST'])
@role_required('superadmin')
def eigenleistung_nachweis_hinzu(eintrag_id):
    rt = _rt()
    e = _eintrag_oder_404(eintrag_id, rt)
    if e.art != 'eintrag':
        abort(404)
    ziele = EL.gruppe(e) if e.status == 'fest' else [e]
    try:
        neu = []
        for t in ziele:
            angelegt, zwischen = _nachweis_aus_formular(t, nachgereicht=e.status == 'fest')
            if not angelegt:
                raise EL.ElFehler('Bitte eine Datei auswählen oder einen Verweis angeben.')
            neu += angelegt
            if request.files.get('nachweis_datei'):
                request.files['nachweis_datei'].stream.seek(0)
        db.session.commit()
    except EL.ElFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return redirect(url_for('admin.eigenleistung_detail', eintrag_id=e.id))
    B.zwischen_entfernen(zwischen)
    _nachweise_protokollieren(e, neu[:len(neu) // len(ziele)])
    flash('Nachweis nachgereicht.' if e.status == 'fest' else 'Nachweis hinzugefügt.', 'info')
    return redirect(url_for('admin.eigenleistung_detail', eintrag_id=e.id))


@admin_bp.route('/admin/eigenleistung/nachweis/<int:nachweis_id>/entfernen', methods=['POST'])
@role_required('superadmin')
def eigenleistung_nachweis_entfernen(nachweis_id):
    rt = _rt()
    n = _nachweis_oder_404(nachweis_id, rt)
    e = db.session.get(ElEintrag, n.eintrag_id)
    if e.status != 'entwurf':
        flash('Nachweise festgeschriebener Einträge werden nie entfernt.', 'error')
        return redirect(url_for('admin.eigenleistung_detail', eintrag_id=e.id))
    name = n.original_name or n.verweis
    db.session.delete(n)
    db.session.commit()
    protokollieren('eigenleistung_nachweis_entfernt', f'Entwurf „{e.taetigkeit}“: {name}')
    flash('Nachweis vom Entwurf entfernt.', 'info')
    return redirect(url_for('admin.eigenleistung_detail', eintrag_id=e.id))


@admin_bp.route('/admin/eigenleistung/nachweis/<int:nachweis_id>/stufe', methods=['POST'])
@role_required('superadmin')
def eigenleistung_nachweis_stufe(nachweis_id):
    rt = _rt()
    n = _nachweis_oder_404(nachweis_id, rt)
    e = db.session.get(ElEintrag, n.eintrag_id)
    schluessel = EL.nachweis_schluessel(n)
    ziele = [x for t in (EL.gruppe(e) if e.status == 'fest' else [e]) for x in EL.nachweise(t)
             if EL.nachweis_schluessel(x) == schluessel]
    try:
        for x in ziele:
            EL.stufe_aendern(x, request.form.get('stufe'), request.form.get('grund'), _von())
        db.session.commit()
    except EL.ElFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return redirect(url_for('admin.eigenleistung_detail', eintrag_id=e.id))
    protokollieren('eigenleistung_stufe', f'{n.original_name or n.verweis} → {request.form.get("stufe")} – Grund: '
                   f'{request.form.get("grund", "").strip()[:300]}')
    flash('Stufe geändert; die bisherige bleibt im Verlauf sichtbar.', 'info')
    return redirect(url_for('admin.eigenleistung_detail', eintrag_id=e.id))


@admin_bp.route('/admin/eigenleistung/nachweis/<int:nachweis_id>')
@role_required('superadmin')
def eigenleistung_nachweis(nachweis_id):
    rt = _rt()
    n = _nachweis_oder_404(nachweis_id, rt)
    if n.art != 'datei':
        abort(404)
    pfad = EL.nachweis_pfad_absolut(n)
    if not os.path.exists(pfad):
        abort(404)
    inline = n.mime == 'application/pdf' and request.args.get('ansicht')
    antwort = send_file(pfad, mimetype=n.mime, as_attachment=not inline, download_name=n.original_name)
    antwort.headers['Cache-Control'] = 'no-store'
    return antwort


# --------------------------------------------------------------------------------------------------------------
# Pruefung + Taetigkeitsarten
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/eigenleistung/pruefung')
@role_required('superadmin')
def eigenleistung_pruefung():
    rt = _rt()
    return _seite('eigenleistung_pruefung.html', rt, ergebnisse=EL.pruefung(rt))


@admin_bp.route('/admin/eigenleistung/taetigkeitsarten')
@role_required('superadmin')
def eigenleistung_arten():
    rt = _rt()
    arten = EL.taetigkeitsarten(nur_aktiv=False)
    return _seite('eigenleistung_arten.html', rt, arten=arten,
                  namen={a.id: json.loads(EL.aktuelle_version(a).namen) for a in arten})


@admin_bp.route('/admin/eigenleistung/taetigkeitsarten/neu', methods=['POST'])
@role_required('superadmin')
def eigenleistung_art_neu():
    _rt()
    try:
        art = EL.taetigkeitsart_anlegen(EL.namen_lesen(request.form), _von())
        db.session.commit()
    except EL.ElFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return redirect(url_for('admin.eigenleistung_arten'))
    protokollieren('eigenleistung_taetigkeitsart', f'neu: {EL.art_name(art)}')
    flash(f'Tätigkeitsart „{EL.art_name(art)}“ angelegt.', 'info')
    return redirect(url_for('admin.eigenleistung_arten'))


@admin_bp.route('/admin/eigenleistung/taetigkeitsarten/<int:art_id>', methods=['POST'])
@role_required('superadmin')
def eigenleistung_art_aendern(art_id):
    _rt()
    art = db.session.get(ElTaetigkeitsart, art_id) or abort(404)
    alt = EL.art_name(art)
    try:
        neu = EL.taetigkeitsart_aendern(art, EL.namen_lesen(request.form), _von())
        db.session.commit()
    except EL.ElFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return redirect(url_for('admin.eigenleistung_arten'))
    if neu:
        protokollieren('eigenleistung_taetigkeitsart', f'{alt} → {EL.art_name(art)} (Version {art.version})')
        flash(f'Neue Version {art.version} gespeichert. Festgeschriebene Einträge behalten ihren Namen.', 'info')
    return redirect(url_for('admin.eigenleistung_arten'))


@admin_bp.route('/admin/eigenleistung/taetigkeitsarten/<int:art_id>/aktiv', methods=['POST'])
@role_required('superadmin')
def eigenleistung_art_aktiv(art_id):
    _rt()
    art = db.session.get(ElTaetigkeitsart, art_id) or abort(404)
    art.aktiv = not art.aktiv
    db.session.commit()
    protokollieren('eigenleistung_taetigkeitsart', f'{EL.art_name(art)} {"aktiviert" if art.aktiv else "deaktiviert"}')
    return redirect(url_for('admin.eigenleistung_arten'))


@admin_bp.app_template_filter('stunden')
def _stunden_filter(minuten):
    return EL.stunden(minuten)

