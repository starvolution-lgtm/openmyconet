"""Admin: Entwicklungsergebnisse und Schutzrechte (/admin/eigenleistung/ergebnisse), Stufe EL2a (06.12.2026).
Logik: omn/eigenleistung_ergebnisse.py. Reiter im Menuepunkt „Eigenleistung“. Nur Superadmin, CSRF (admin_bp),
aendernde Aktionen nur per POST, jede Aenderung im Audit-Log.
"""
import os
from datetime import date

from flask import abort, flash, redirect, render_template, request, send_file, url_for

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_bewertung as BW
from omn import eigenleistung_ergebnisse as ER
from omn import eigenleistung_verknuepfung as VK
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, role_required
from omn.admin.eigenleistung import UNTERSEITEN, _rt, _von, _zahl
from omn.extensions import db
from omn.models import ElErgebnis, ElFundstelle


def _seite(vorlage, rt, **kw):
    return render_template(vorlage, EL=EL, ER=ER, rt=rt, unterseiten=UNTERSEITEN, beginn=EL.projektbeginn(rt), **kw)


def _ergebnis_oder_404(ergebnis_id, rt):
    er = db.session.get(ElErgebnis, ergebnis_id)
    if er is None or er.rechtstraeger_id != rt.id:
        abort(404)
    return er


def _fundstelle_oder_404(fundstelle_id, rt):
    f = db.session.get(ElFundstelle, fundstelle_id) or abort(404)
    return f, _ergebnis_oder_404(f.ergebnis_id, rt)


def _datum(roh, was, pflicht=True):
    if not (roh or '').strip() and not pflicht:
        return None
    try:
        return B.datum_lesen(roh, was=was)
    except B.BuchungsFehler as f:
        raise ER.ErgebnisFehler(str(f)) from None


def _zurueck(er):
    return redirect(url_for('admin.eigenleistung_ergebnis', ergebnis_id=er.id))


# --------------------------------------------------------------------------------------------------------------
# Liste + Versionsketten
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/eigenleistung/ergebnisse')
@role_required('superadmin')
def eigenleistung_ergebnisse():
    rt = _rt()
    status, typ, stufe = request.args.get('status', ''), request.args.get('typ', ''), request.args.get('stufe', '')
    gefiltert = bool(status or typ or stufe)
    return _seite('eigenleistung_ergebnisse.html', rt, liste=ER.ergebnisse(rt, status, typ, stufe),
                  baum=ER.versionsbaum(rt) if not gefiltert else [], gefiltert=gefiltert,
                  entwuerfe=ER.ergebnisse(rt, 'entwurf'), status=status, typ=typ, stufe=stufe)


@admin_bp.route('/admin/eigenleistung/ergebnis/<int:ergebnis_id>')
@role_required('superadmin')
def eigenleistung_ergebnis(ergebnis_id):
    rt = _rt()
    er = _ergebnis_oder_404(ergebnis_id, rt)
    ok, warum = ER.korrigierbar(er)
    try:
        ER.pruefen(er) if er.status == 'entwurf' else None
        fehler = None
    except ER.ErgebnisFehler as f:
        fehler = str(f)
    return _seite('eigenleistung_ergebnis.html', rt, er=er, s=ER.stand(er), alle_fundstellen=ER.fundstellen(er),
                  verlauf=ER.verlauf(er), hinweise=ER.hinweise(er), fehler=fehler,
                  kette_ok=(not ER.kette_pruefen(rt)) if er.status == 'fest' else None,
                  vorgaengerkette=ER.vorgaengerkette(er), nachfolger=ER.nachfolger(er) if er.status == 'fest' else [],
                  storno=ER.storno_vorgang(er), berichtigt_durch=ER.berichtigung_von(er),
                  ersetzt=db.session.get(ElErgebnis, er.ersetzt_id) if er.ersetzt_id else None,
                  korrigierbar=ok, warum=warum, berichtigung=ER.berichtigung_entwurf(er), heute=EL.heute(),
                  **_verknuepfung_daten(rt, er))


def _verknuepfung_daten(rt, er):
    """EL2b: Auswertung je Ergebnis (heute oder „Stand am“, BW ausdruecklich), Verknuepfungen, Uebertragung."""
    stand_roh = (request.args.get('stand') or '').strip()
    try:
        stichtag = date.fromisoformat(stand_roh) if stand_roh else None
    except ValueError:
        stichtag = None
    zeitpunkt = VK.stichtag_grenze(stichtag) if stichtag else None
    bw_roh = (request.args.get('bw') or '').strip()
    bw, bw_hinweis = VK.bewertung_waehlen(rt, int(bw_roh) if bw_roh.isdigit() else None, zeitpunkt)
    if bw_roh.isdigit() and bw is None:
        abort(404)
    daten = {'VK': VK, 'BW': BW, 'stichtag': stichtag, 'bw': bw, 'bw_hinweis': bw_hinweis,
             'bewertungen': BW.bewertungen(rt), 'vk_gruppen': VK.gruppen(VK._zeilen(ergebnis_id=er.id), zeitpunkt),
             'uebertragung': VK.uebertragung_angebot(er) if er.status == 'entwurf' else []}
    if er.status == 'fest':
        daten['auswertung'] = VK.auswertung(er, bw, zeitpunkt)
        daten['vorgaenger_auswertungen'] = VK.vorgaenger_auswertungen(er, bw, zeitpunkt)
        daten['damals'] = VK.ergebnis_damals(er, zeitpunkt) if zeitpunkt else None
        daten['damals_stand'] = ER.stand(er, erfasst_vor=zeitpunkt) if zeitpunkt else None
    return daten


# --------------------------------------------------------------------------------------------------------------
# Formular (neu / Entwurf bearbeiten)
# --------------------------------------------------------------------------------------------------------------

def _formular_lesen(er):
    f = request.form
    er.typ = f.get('typ', '')
    er.bezeichnung = ' '.join((f.get('bezeichnung') or '').split())[:160]
    er.version = ER._text(f.get('version'), 60)
    er.datum = _datum(f.get('datum'), 'das Datum')
    er.beschreibung = ER._text(f.get('beschreibung'), 500)
    er.vorgaenger_id = _zahl(f.get('vorgaenger_id'))
    er.lizenz = f.get('lizenz', '')
    er.lizenz_text = ER._text(f.get('lizenz_text'), 200) if er.lizenz == 'andere' else None
    er.stufe = f.get('stufe', 'intern')
    if er.typ == 'schutzrecht':
        er.sr_art = f.get('sr_art') or None
        er.sr_amt = f.get('sr_amt') or None
        er.sr_amt_text = ER._text(f.get('sr_amt_text'), 80) if er.sr_amt == 'anderes' else None
        er.sr_status = f.get('sr_status') or None
        er.sr_aktenzeichen = ER._text(f.get('sr_aktenzeichen'), 80)
        er.sr_anmeldedatum = _datum(f.get('sr_anmeldedatum'), 'das Anmeldedatum', pflicht=False)
        er.sr_erteilungsdatum = _datum(f.get('sr_erteilungsdatum'), 'das Erteilungsdatum', pflicht=False)
        er.sr_inhaber = ER._text(f.get('sr_inhaber'), 200)
    else:
        for feld in ('sr_art', 'sr_amt', 'sr_amt_text', *ER.SR_FELDER):
            setattr(er, feld, None)
    if er.ersetzt_id:
        er.korrektur_grund = (f.get('grund') or '').strip()[:300]


def _fundstelle_angaben(praefix='fs_'):
    """Fundstelle aus dem Formular (oder None, wenn nichts angegeben). Datei: hochgeladen oder zwischengelagert."""
    f = request.form
    art = f.get(f'{praefix}art', '')
    datei = request.files.get(f'{praefix}datei')
    zwischen = None
    if datei is None or not datei.filename:
        geladen = B.zwischen_laden(f.get('zwischen'))
        datei, zwischen = (geladen[0], f.get('zwischen')) if geladen else (None, None)
    if not art or (art == 'datei' and datei is None) or (art not in ('datei', 'datei_extern')
                                                          and not (f.get(f'{praefix}wert') or '').strip()) \
            or (art == 'datei_extern' and not (f.get(f'{praefix}sha256') or '').strip()):
        return None, zwischen
    return dict(art=art, wert=f.get(f'{praefix}wert', ''), beschreibung=f.get(f'{praefix}beschreibung', ''),
                datei=datei if art == 'datei' else None, name=f.get(f'{praefix}name', ''),
                sha256=f.get(f'{praefix}sha256', '')), zwischen


def _vorbelegung(er):
    if er is None:
        return {'typ': 'hardware', 'lizenz': 'offen', 'stufe': 'intern', 'datum': EL.heute().isoformat()}
    w = {k: (getattr(er, k) or '') for k in ('typ', 'bezeichnung', 'version', 'beschreibung', 'lizenz', 'lizenz_text',
                                            'stufe', 'sr_art', 'sr_amt', 'sr_amt_text', 'sr_status',
                                            'sr_aktenzeichen', 'sr_inhaber', 'korrektur_grund')}
    w.update(datum=er.datum.isoformat(), vorgaenger_id=str(er.vorgaenger_id or ''), grund=er.korrektur_grund or '',
             sr_anmeldedatum=er.sr_anmeldedatum.isoformat() if er.sr_anmeldedatum else '',
             sr_erteilungsdatum=er.sr_erteilungsdatum.isoformat() if er.sr_erteilungsdatum else '')
    return w


def _formular(rt, modus, er=None):
    zwischen = None
    if request.method == 'POST':
        datei = request.files.get('fs_datei')
        if datei is not None and datei.filename:
            zwischen = B.zwischen_ablegen(datei)
        elif B.zwischen_laden(request.form.get('zwischen')):
            zwischen = (request.form.get('zwischen'), B.zwischen_laden(request.form.get('zwischen'))[1])
    moegliche = [v for v in ER.feste(rt) if not ER.ist_storniert(v) and (er is None or v.id != er.id)]
    return _seite('eigenleistung_ergebnis_formular.html', rt, modus=modus, er=er, zwischen=zwischen,
                  original=db.session.get(ElErgebnis, er.ersetzt_id) if er is not None and er.ersetzt_id else None,
                  werte=request.form if request.method == 'POST' else _vorbelegung(er), vorgaenger=moegliche,
                  heute=EL.heute())


def _protokoll_text(er):
    return f'{ER.wahl_text(ER.TYPEN, er.typ)} „{ER.titel(er)}“ {er.datum:%d.%m.%Y}'


@admin_bp.route('/admin/eigenleistung/ergebnisse/neu', methods=['GET', 'POST'])
@role_required('superadmin')
def eigenleistung_ergebnis_neu():
    rt = _rt()
    if request.method == 'GET':
        return _formular(rt, 'neu')
    er = ElErgebnis(rechtstraeger_id=rt.id, status='entwurf', erfasst_am=EL.jetzt(), erfasst_von=_von())
    try:
        with db.session.no_autoflush:
            _formular_lesen(er)
            ER.pruefen(er)
        db.session.add(er)
        db.session.flush()
        angaben, zwischen = _fundstelle_angaben()
        fs = ER.fundstelle_entwurf(er, _von(), **angaben) if angaben else None
        db.session.commit()
    except ER.ErgebnisFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return _formular(rt, 'neu')
    B.zwischen_entfernen(zwischen)
    protokollieren('eigenleistung_ergebnis_entwurf', _protokoll_text(er)
                   + (f' + Fundstelle {ER.fundstelle_text(fs)}' if fs else ''))
    flash('Ergebnis als Entwurf gespeichert. Es wird erst mit dem Festschreiben unveränderbar.', 'info')
    return _zurueck(er)


@admin_bp.route('/admin/eigenleistung/ergebnis/<int:ergebnis_id>/bearbeiten', methods=['GET', 'POST'])
@role_required('superadmin')
def eigenleistung_ergebnis_bearbeiten(ergebnis_id):
    rt = _rt()
    er = _ergebnis_oder_404(ergebnis_id, rt)
    if er.status != 'entwurf':
        flash('Festgeschriebene Ergebnisse sind unveränderbar – Änderungen als datierter Vorgang oder per Korrektur.',
              'error')
        return _zurueck(er)
    if request.method == 'GET':
        return _formular(rt, 'bearbeiten', er)
    try:
        with db.session.no_autoflush:
            _formular_lesen(er)
            ER.pruefen(er)
        angaben, zwischen = _fundstelle_angaben()
        fs = ER.fundstelle_entwurf(er, _von(), **angaben) if angaben else None
        db.session.commit()
    except ER.ErgebnisFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return _formular(rt, 'bearbeiten', db.session.get(ElErgebnis, ergebnis_id))
    B.zwischen_entfernen(zwischen)
    protokollieren('eigenleistung_ergebnis_entwurf_geaendert', _protokoll_text(er)
                   + (f' + Fundstelle {ER.fundstelle_text(fs)}' if fs else ''))
    flash('Entwurf gespeichert.', 'info')
    return _zurueck(er)


@admin_bp.route('/admin/eigenleistung/ergebnis/<int:ergebnis_id>/loeschen', methods=['POST'])
@role_required('superadmin')
def eigenleistung_ergebnis_loeschen(ergebnis_id):
    rt = _rt()
    er = _ergebnis_oder_404(ergebnis_id, rt)
    text = _protokoll_text(er)
    try:
        ER.entwurf_loeschen(er)
        db.session.commit()
    except ER.ErgebnisFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return _zurueck(er)
    protokollieren('eigenleistung_ergebnis_entwurf_geloescht', text)
    flash('Entwurf gelöscht.', 'info')
    return redirect(url_for('admin.eigenleistung_ergebnisse'))


@admin_bp.route('/admin/eigenleistung/ergebnis/<int:ergebnis_id>/festschreiben', methods=['POST'])
@role_required('superadmin')
def eigenleistung_ergebnis_festschreiben(ergebnis_id):
    rt = _rt()
    er = _ergebnis_oder_404(ergebnis_id, rt)
    # EL2b: Verknuepfungen des alten Ergebnisses uebertragen -- vorausgewaehlt, abwaehlbar
    angebot = VK.uebertragung_angebot(er)
    gewaehlt = set(request.form.getlist('uebertragen'))
    abgewaehlt = ({str(g['wurzel'].id) for g in angebot} - gewaehlt) if request.form.get('uebertragung_formular') \
        else set()
    try:
        glieder = ER.festschreiben(er, _von(), abgewaehlt)
        db.session.commit()
    except ER.ErgebnisFehler as f:
        db.session.rollback()
        flash(f'Nicht festgeschrieben: {f}', 'error')
        return _zurueck(er)
    if er.ersetzt_id:
        alt = db.session.get(ElErgebnis, er.ersetzt_id)
        protokollieren('eigenleistung_ergebnis_storniert', f'{ER.nummer(alt)} – berichtigt durch {ER.nummer(er)} – '
                       f'Grund: {er.korrektur_grund}')
    protokollieren('eigenleistung_ergebnis_festgeschrieben', f'{ER.nummer(er)} {_protokoll_text(er)} '
                   f'(Kettenglied {glieder[-1].kette_nr})')
    for g in angebot:
        if str(g['wurzel'].id) not in abgewaehlt:
            protokollieren('eigenleistung_verknuepfung', f'{EL.nummer(g["wurzel"])} übertragen von '
                           f'{ER.nummer(g["ergebnis"])} auf {ER.nummer(er)} (Berichtigung)')
    flash(f'{ER.nummer(er)} festgeschrieben.', 'info')
    return _zurueck(er)


# --------------------------------------------------------------------------------------------------------------
# Fundstellen
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/eigenleistung/ergebnis/<int:ergebnis_id>/fundstelle', methods=['POST'])
@role_required('superadmin')
def eigenleistung_ergebnis_fundstelle(ergebnis_id):
    rt = _rt()
    er = _ergebnis_oder_404(ergebnis_id, rt)
    try:
        angaben, _ = _fundstelle_angaben()
        if angaben is None:
            raise ER.ErgebnisFehler('Bitte die Fundstelle vollständig angeben.')
        if er.status == 'entwurf':
            fs = ER.fundstelle_entwurf(er, _von(), **angaben)
        else:
            v = ER.fundstelle_nachtragen(er, _datum(request.form.get('gueltig_ab'), '„gültig ab“'),
                                         request.form.get('grund'), _von(), **angaben)[0]
            fs = db.session.get(ElFundstelle, v.fundstelle_id)
        db.session.commit()
    except ER.ErgebnisFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return _zurueck(er)
    if er.status == 'entwurf':
        protokollieren('eigenleistung_ergebnis_fundstelle', f'Entwurf „{ER.titel(er)}“: {ER.fundstelle_text(fs)}')
        flash('Fundstelle hinzugefügt.', 'info')
    else:
        protokollieren('eigenleistung_ergebnis_vorgang', f'{ER.nummer(er)} Fundstelle nachgetragen: '
                       f'{ER.fundstelle_text(fs)} – Grund: {request.form.get("grund", "").strip()[:300]}')
        flash('Fundstelle nachgetragen; das festgeschriebene Ergebnis bleibt unverändert.', 'info')
    return _zurueck(er)


@admin_bp.route('/admin/eigenleistung/fundstelle/<int:fundstelle_id>/entfernen', methods=['POST'])
@role_required('superadmin')
def eigenleistung_fundstelle_entfernen(fundstelle_id):
    rt = _rt()
    f, er = _fundstelle_oder_404(fundstelle_id, rt)
    text = ER.fundstelle_text(f)
    try:
        ER.fundstelle_entfernen(f)
        db.session.commit()
    except ER.ErgebnisFehler as fe:
        db.session.rollback()
        flash(str(fe), 'error')
        return _zurueck(er)
    protokollieren('eigenleistung_fundstelle_entfernt', f'Entwurf „{ER.titel(er)}“: {text}')
    flash('Fundstelle vom Entwurf entfernt.', 'info')
    return _zurueck(er)


@admin_bp.route('/admin/eigenleistung/fundstelle/<int:fundstelle_id>/zurueckziehen', methods=['POST'])
@role_required('superadmin')
def eigenleistung_fundstelle_zurueckziehen(fundstelle_id):
    rt = _rt()
    f, er = _fundstelle_oder_404(fundstelle_id, rt)
    try:
        ER.fundstelle_zurueckziehen(er, f, _datum(request.form.get('gueltig_ab'), '„gültig ab“'),
                                    request.form.get('grund'), _von())
        db.session.commit()
    except ER.ErgebnisFehler as fe:
        db.session.rollback()
        flash(str(fe), 'error')
        return _zurueck(er)
    protokollieren('eigenleistung_ergebnis_vorgang', f'{ER.nummer(er)} Fundstelle zurückgezogen: '
                   f'{ER.fundstelle_text(f)} – Grund: {request.form.get("grund", "").strip()[:300]}')
    flash('Fundstelle zurückgezogen; sie bleibt im Verlauf sichtbar.', 'info')
    return _zurueck(er)


@admin_bp.route('/admin/eigenleistung/fundstelle/<int:fundstelle_id>')
@role_required('superadmin')
def eigenleistung_fundstelle(fundstelle_id):
    rt = _rt()
    f, _ = _fundstelle_oder_404(fundstelle_id, rt)
    if f.art != 'datei':
        abort(404)
    pfad = ER.fundstelle_pfad_absolut(f)
    if not os.path.exists(pfad):
        abort(404)
    inline = f.mime == 'application/pdf' and request.args.get('ansicht')
    antwort = send_file(pfad, mimetype=f.mime, as_attachment=not inline, download_name=f.original_name)
    antwort.headers['Cache-Control'] = 'no-store'
    return antwort


# --------------------------------------------------------------------------------------------------------------
# Datierte Vorgaenge: Lizenz, Stufe, Schutzrecht
# --------------------------------------------------------------------------------------------------------------

def _vorgang_ausfuehren(er, aufruf, beschreibung):
    try:
        neu = aufruf()
        db.session.commit()
    except ER.ErgebnisFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return _zurueck(er)
    for v in neu:
        protokollieren('eigenleistung_ergebnis_vorgang', f'{ER.nummer(er)} {ER.FELDER_TEXT.get(v.feld, v.feld)}: '
                       f'{ER._wert_text(v)} ab {v.gueltig_ab:%d.%m.%Y} – Grund: {v.grund}')
    flash(f'{beschreibung} als datierter Vorgang gespeichert; der bisherige Stand bleibt im Verlauf.', 'info')
    return _zurueck(er)


@admin_bp.route('/admin/eigenleistung/ergebnis/<int:ergebnis_id>/lizenz', methods=['POST'])
@role_required('superadmin')
def eigenleistung_ergebnis_lizenz(ergebnis_id):
    rt = _rt()
    er = _ergebnis_oder_404(ergebnis_id, rt)
    f = request.form
    return _vorgang_ausfuehren(er, lambda: ER.lizenz_aendern(
        er, f.get('lizenz', ''), f.get('lizenz_text'), _datum(f.get('gueltig_ab'), '„gültig ab“'), f.get('grund'),
        _von()), 'Lizenzänderung')


@admin_bp.route('/admin/eigenleistung/ergebnis/<int:ergebnis_id>/stufe', methods=['POST'])
@role_required('superadmin')
def eigenleistung_ergebnis_stufe(ergebnis_id):
    rt = _rt()
    er = _ergebnis_oder_404(ergebnis_id, rt)
    f = request.form
    return _vorgang_ausfuehren(er, lambda: ER.stufe_aendern(
        er, f.get('stufe', ''), _datum(f.get('gueltig_ab'), '„gültig ab“'), f.get('grund'), _von()), 'Stufenänderung')


@admin_bp.route('/admin/eigenleistung/ergebnis/<int:ergebnis_id>/schutzrecht', methods=['POST'])
@role_required('superadmin')
def eigenleistung_ergebnis_schutzrecht(ergebnis_id):
    rt = _rt()
    er = _ergebnis_oder_404(ergebnis_id, rt)
    f = request.form

    def aendern():
        s = ER.stand(er)
        neu = {'sr_status': f.get('sr_status') or s['sr_status'],
               'sr_aktenzeichen': ER._text(f.get('sr_aktenzeichen'), 80) or s['sr_aktenzeichen'],
               'sr_anmeldedatum': _datum(f.get('sr_anmeldedatum'), 'das Anmeldedatum', pflicht=False)
               or s['sr_anmeldedatum'],
               'sr_erteilungsdatum': _datum(f.get('sr_erteilungsdatum'), 'das Erteilungsdatum', pflicht=False)
               or s['sr_erteilungsdatum'],
               'sr_inhaber': ER._text(f.get('sr_inhaber'), 200) or s['sr_inhaber']}
        return ER.schutzrecht_aendern(er, neu, _datum(f.get('gueltig_ab'), '„gültig ab“'), f.get('grund'), _von())
    return _vorgang_ausfuehren(er, aendern, 'Schutzrecht-Änderung')


# --------------------------------------------------------------------------------------------------------------
# Korrektur
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/eigenleistung/ergebnis/<int:ergebnis_id>/korrigieren', methods=['GET', 'POST'])
@role_required('superadmin')
def eigenleistung_ergebnis_korrigieren(ergebnis_id):
    rt = _rt()
    er = _ergebnis_oder_404(ergebnis_id, rt)
    ok, warum = ER.korrigierbar(er)
    if not ok:
        flash(warum, 'error')
        return _zurueck(er)
    if request.method == 'GET':
        return _seite('eigenleistung_ergebnis_korrigieren.html', rt, er=er, nachfolger=ER.nachfolger(er))
    grund = request.form.get('grund', '')
    stornieren = request.form.get('aktion') == 'stornieren'
    try:
        if stornieren:
            ER.stornieren(er, grund, _von())
        else:
            d = ER.berichtigung_anlegen(er, grund, _von())
        db.session.commit()
    except ER.ErgebnisFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return redirect(url_for('admin.eigenleistung_ergebnis_korrigieren', ergebnis_id=ergebnis_id))
    if stornieren:
        protokollieren('eigenleistung_ergebnis_storniert', f'{ER.nummer(er)} – Grund: {grund.strip()[:300]}')
        flash(f'{ER.nummer(er)} storniert. Es bleibt sichtbar, gilt aber nicht mehr.', 'info')
        return _zurueck(er)
    protokollieren('eigenleistung_ergebnis_berichtigung', f'zu {ER.nummer(er)} – Grund: {d.korrektur_grund}')
    flash('Berichtigungs-Entwurf angelegt. Beim Festschreiben wird das alte Ergebnis in derselben Transaktion storniert.',
          'info')
    return redirect(url_for('admin.eigenleistung_ergebnis_bearbeiten', ergebnis_id=d.id))
