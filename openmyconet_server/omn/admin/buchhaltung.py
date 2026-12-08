"""Admin: Finanzverwaltung (/admin/buchhaltung), Stufe B1 + B2 (03.12.2026). Logik: omn/buchhaltung.py,
Zahlungseingaenge (B2): omn/zahlungseingang.py.

Nur Superadmin, CSRF (admin_bp), jede Aenderung im Audit-Log, /admin/* cacht der Service Worker nie.
Oberflaeche nach den freigegebenen Entwuerfen 1-3 (Kontrollzentrum 03_Website_Backend/Buchhaltung/Entwuerfe).
"""
import json
import os
from datetime import timedelta

from flask import abort, flash, g, redirect, render_template, request, send_file, session, url_for

from omn import buchhaltung as B
from omn import einstellungen as E
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, role_required
from omn.extensions import db
from omn.models import Beleg, Buchung, ErstattungZuordnung, FinBereich, FinKategorie, FinKategorieVersion, FinKonto

UNTERSEITEN = (('admin.buchhaltung_uebersicht', 'Übersicht'), ('admin.buchhaltung_liste', 'Buchungen'),
               ('admin.buchhaltung_neu', '+ Neue Buchung'), ('admin.buchhaltung_sammel', 'Sammelerfassung'),
               ('admin.buchhaltung_eingaenge', 'Zahlungseingänge'),
               ('admin.buchhaltung_belege', 'Belege'), ('admin.buchhaltung_abgleich', 'Abgleich'),
               ('admin.buchhaltung_jahr', 'Jahresübersicht'), ('admin.buchhaltung_veroeffentlichung', 'Veröffentlichung'),
               ('admin.buchhaltung_pruefung', 'Prüfung'),
               ('admin.buchhaltung_stammdaten', 'Kategorien & Konten'))


@admin_bp.app_template_filter('euro')
def _euro_filter(cent, vorzeichen=False):
    return B.euro(cent, vorzeichen)


@admin_bp.app_template_filter('fromiso')
def _fromiso_filter(text):
    from datetime import datetime
    return datetime.fromisoformat(text)


@admin_bp.app_template_filter('dateigroesse')
def _dateigroesse_filter(byte):
    if byte < 1024:
        return f'{byte} Byte'
    if byte < 1024 * 1024:
        return f'{round(byte / 1024)} KB'
    return f'{byte / 1024 / 1024:.1f} MB'.replace('.', ',')


def _von():
    return session.get('admin_username', '') or None


def _rt():
    """Aktiver Rechtstraeger; beim allerersten Aufruf Grunddaten anlegen (Audit)."""
    if B.grunddaten_sicherstellen(_von() or 'system'):
        db.session.commit()
        protokollieren('buchhaltung_eingerichtet', 'Rechtsträger, Konten, Kategorien, Bereiche')
    return B.rechtstraeger()


def _seite(vorlage, **kw):
    rt = kw.pop('rt', None) or B.rechtstraeger()
    return render_template(vorlage, B=B, rt=rt, unterseiten=UNTERSEITEN, konto_name=_konto_namen(rt),
                           kat_name=_kat_namen(), **kw)


def _konto_namen(rt):
    return {k.id: k.name for k in B.konten(rt, nur_aktiv=False)} if rt else {}


def _kat_namen():
    return {k.id: B.kategorie_name(k) for k in B.kategorien(nur_aktiv=False)}


def _buchung_oder_404(buchung_id):
    b = db.session.get(Buchung, buchung_id)
    if b is None:
        abort(404)
    return b


# --------------------------------------------------------------------------------------------------------------
# Uebersicht + Liste
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/buchhaltung')
@role_required('superadmin')
def buchhaltung_uebersicht():
    from omn import sporist
    rt = _rt()
    jahr = B.heute().year
    staende = B.kontostaende(rt)
    projektkonten = [(k, staende.get(k.id, 0)) for k in B.konten(rt, projekt=True)]
    unbewertet = {k: [B.unbewertet_text(e) for e in liste] for k, liste in B.unbewertet_je_konto(rt).items()}
    return _seite('buchhaltung_uebersicht.html', rt=rt, jahr=jahr, steht_an=B.steht_an(rt), projektkonten=projektkonten,
                  unbewertet=unbewertet,
                  g=B.gegenueberstellung(rt, jahr), letzte=B.letzte(rt), storniert=B.stornierte_ids(rt),
                  plaetze=sporist.plaetze_stand(jahr), umsatz=sporist.umsatz_stand(jahr),
                  freigegeben=E.zahlungen_freigegeben(), anzahl=Buchung.query.filter_by(rechtstraeger_id=rt.id).count())


@admin_bp.route('/admin/buchhaltung/buchungen')
@role_required('superadmin')
def buchhaltung_liste():
    rt = _rt()
    jahr = request.args.get('jahr', type=int)
    status = request.args.get('status', '')
    text = (request.args.get('q') or '').strip()[:80]
    jahre = sorted({b.jahr for b in Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest')} | {B.heute().year},
                   reverse=True)
    return _seite('buchhaltung_liste.html', rt=rt, buchungen=B.suche(rt, jahr, status, text), jahr=jahr, jahre=jahre,
                  status=status, text=text, storniert=B.stornierte_ids(rt))


@admin_bp.route('/admin/buchhaltung/festschreiben', methods=['POST'])
@role_required('superadmin')
def buchhaltung_festschreiben():
    rt = _rt()
    ids = [int(i) for i in request.form.getlist('ids') if i.isdigit()]
    auswahl = Buchung.query.filter(Buchung.id.in_(ids), Buchung.rechtstraeger_id == rt.id,
                                   Buchung.status == 'entwurf').all() if ids else []
    if not auswahl:
        flash('Bitte mindestens einen Entwurf auswählen.', 'error')
        return redirect(request.referrer or url_for('admin.buchhaltung_liste'))
    try:
        reihe = B.festschreiben(auswahl, _von())
        db.session.commit()
    except B.BuchungsFehler as f:
        db.session.rollback()
        flash(f'Nichts festgeschrieben: {f}', 'error')
        return redirect(request.referrer or url_for('admin.buchhaltung_liste'))
    for b in reihe:
        protokollieren('buchung_festgeschrieben', f'{B.nummer(b)} {B.euro(b.betrag_cent)}')
    flash(f'{len(reihe)} Buchung(en) festgeschrieben: {", ".join(B.nummer(b) for b in reihe)}.', 'info')
    return redirect(url_for('admin.buchhaltung_liste'))


# --------------------------------------------------------------------------------------------------------------
# Formular (neu / Entwurf bearbeiten / korrigieren)
# --------------------------------------------------------------------------------------------------------------

def _int(name, form):
    wert = (form.get(name) or '').strip()
    return int(wert) if wert.isdigit() else None


def _formular_lesen(b, form, rt):
    """Uebernimmt die Formularfelder in die (Entwurfs-)Buchung b. Wirft BuchungsFehler."""
    v = b.vorgang
    b.belegdatum = B.datum_lesen(form.get('belegdatum'), was='das Datum laut Beleg')
    b.zahlungsdatum = B.datum_lesen(form.get('zahlungsdatum'), pflicht=False)  # leer = noch nicht bezahlt
    b.betrag_cent = B.betrag_lesen(form.get('betrag'))
    b.beschreibung = (form.get('beschreibung') or '').strip()[:500]
    b.gegenpartei = (form.get('gegenpartei') or '').strip()[:160] or None
    b.bereich_id = _int('bereich_id', form)
    if b.bereich_id and db.session.get(FinBereich, b.bereich_id) is None:
        b.bereich_id = None
    b.kategorie_id = _int('kategorie_id', form) if v in ('einnahme', 'ausgabe', 'privat') else None
    b.erstattung = None
    b.gegenkonto_id = None
    b.bezug_id = None
    if v == 'privat':
        b.konto_id = B.privatkonto(rt).id
        b.erstattung = form.get('erstattung') if form.get('erstattung') in ('offen', 'keine') else None
    elif v in ('einlage', 'erstattung'):
        b.konto_id = _int('konto_id', form)
        b.gegenkonto_id = B.privatkonto(rt).id
    elif v == 'umbuchung':
        b.konto_id = _int('konto_id', form)
        b.gegenkonto_id = _int('gegenkonto_id', form)
    elif v == 'rueckerstattung':
        b.konto_id = _int('konto_id', form)
        b.bezug_id = _int('bezug_id', form)
        o = db.session.get(Buchung, b.bezug_id) if b.bezug_id else None
        if o is not None:
            b.kategorie_id = o.kategorie_id
    else:
        b.konto_id = _int('konto_id', form)
    if not b.beschreibung and v not in ('einlage', 'erstattung', 'umbuchung'):
        raise B.BuchungsFehler('Bitte „Wofür?“ ausfüllen.')
    if not b.beschreibung:
        b.beschreibung = B.VORGANG_KURZ[v]


def _zuordnung_lesen(b, form, rt):
    """Erstattung: Betraege je offener Auslage aus dem Formular; alle leer -> Vorschlag aelteste zuerst."""
    ErstattungZuordnung.query.filter_by(erstattung_id=b.id).delete()
    werte = []
    for a, _rest in B.offene_auslagen(rt):
        roh = (form.get(f'zuordnung_{a.id}') or '').strip()
        if roh:
            werte.append((a.id, B.betrag_lesen(roh)))
    if not werte:
        werte = B.zuordnung_vorschlagen(rt, b.betrag_cent)
    for auslage_id, cent in werte:
        db.session.add(ErstattungZuordnung(erstattung_id=b.id, auslage_id=auslage_id, betrag_cent=cent))
    db.session.flush()


def _belege_hochladen(b, form, files, nachgereicht=False):
    gespeichert = []
    for datei in files.getlist('belege'):
        if datei and datei.filename:
            gespeichert.append(B.beleg_speichern(b, datei, form.get('belegart') or 'sonstiges', _von(), nachgereicht))
    g.setdefault('belege_neu', []).extend(gespeichert)
    return gespeichert


def _doppelte_melden():
    """Nach dem Commit: Hinweis, wenn eine hochgeladene Datei schon an einer anderen Buchung haengt (keine Sperre --
    z. B. eine Sammelrechnung fuer mehrere Buchungen ist erlaubt)."""
    for beleg in g.pop('belege_neu', []):
        andere = B.beleg_doppelt(beleg)
        if andere:
            flash(f'Hinweis: „{beleg.original_name}“ ist inhaltsgleich (gleiche Prüfsumme) schon bei '
                  + ', '.join(B.nummer(x) if x.status == 'fest' else f'Entwurf {x.id}' for x in andere)
                  + ' gespeichert. Gespeichert wurde trotzdem – bitte prüfen, ob die Ausgabe doppelt erfasst ist.',
                  'warning')


def _formular_seite(b, vorgang, modus, form=None, status=200, original=None):
    rt = B.rechtstraeger()
    rueck_kandidaten = []
    if vorgang == 'rueckerstattung':
        storniert = B.stornierte_ids(rt)
        rueck_kandidaten = [x for x in Buchung.query.filter(
            Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest',
            Buchung.vorgang.in_(('einnahme', 'ausgabe'))).order_by(Buchung.zahlungsdatum.desc()).limit(200)
            if x.id not in storniert]
    zuordnung = {}
    bestaetigt, nach_abschluss = [], False
    if original is not None and modus == 'korrigieren':
        from omn import kontenabgleich as K
        bestaetigt = K.bestaetigt_durch(original)
        nach_abschluss = original.zahlungsdatum is not None and not B.jahr_offen(rt, original.zahlungsdatum.year)
    if b is not None and b.id and vorgang == 'erstattung':
        zuordnung = {z.auslage_id: z.betrag_cent for z in ErstattungZuordnung.query.filter_by(erstattung_id=b.id)}
    return _seite('buchhaltung_formular.html', rt=rt, b=b, vorgang=vorgang, modus=modus, form=form,
                  projektkonten=B.konten(rt, projekt=True), kategorien_ein=B.kategorien('einnahme'),
                  kategorien_aus=B.kategorien('ausgabe'), bereiche=B.bereiche(), offene=B.offene_auslagen(rt),
                  zuordnung=zuordnung, rueck_kandidaten=rueck_kandidaten, original=original,
                  bestaetigt=bestaetigt, nach_abschluss=nach_abschluss,
                  konto_namen_alle={k.id: k.name for k in B.konten(rt, nur_aktiv=False)},
                  belegarten=B.BELEGARTEN, belege=Beleg.query.filter_by(buchung_id=b.id).all() if b and b.id else [],
                  heute=B.heute()), status


def _wert(b, form, feld):
    """Feldwert fuers Formular: erst Formular (nach Fehler), sonst aus der Buchung."""
    if form is not None:
        return form.get(feld, '')
    if b is None:
        return ''
    if feld in ('belegdatum', 'zahlungsdatum'):
        d = getattr(b, feld)
        return d.isoformat() if d else ''
    if feld == 'betrag':
        return B.euro(b.betrag_cent).replace(' €', '') if b.betrag_cent else ''
    w = getattr(b, feld, '')
    return '' if w is None else w


@admin_bp.app_context_processor
def _buchhaltung_helfer():
    return {'bh_wert': _wert}


@admin_bp.route('/admin/buchhaltung/neu', methods=['GET', 'POST'])
@role_required('superadmin')
def buchhaltung_neu():
    rt = _rt()
    vorgang = request.values.get('vorgang') or ''
    if vorgang not in B.VORGAENGE:
        return _seite('buchhaltung_formular.html', rt=rt, b=None, vorgang='', modus='neu', form=None)
    if request.method == 'GET':
        # Vorbelegung per Link (z. B. „Rückerstattung erfassen“ von der Korrektur-Seite)
        return _formular_seite(None, vorgang, 'neu', form=request.args if request.args.get('bezug_id') else None)
    b = Buchung(rechtstraeger_id=rt.id, status='entwurf', vorgang=vorgang, erfasst_am=B.jetzt(), erfasst_von=_von(),
                belegdatum=B.heute(), betrag_cent=0)
    return _speichern(b, vorgang, 'neu')


def _speichern(b, vorgang, modus):
    rt = B.rechtstraeger()
    fest = request.form.get('aktion') == 'fest'
    try:
        _formular_lesen(b, request.form, rt)
        if b.id is None:
            db.session.add(b)
        db.session.flush()
        if vorgang == 'erstattung':
            _zuordnung_lesen(b, request.form, rt)
        B.pruefen(b, zum_festschreiben=False)
        _belege_hochladen(b, request.form, request.files)
        if fest:
            B.festschreiben([b], _von())
        db.session.commit()
        _doppelte_melden()
    except B.BuchungsFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        b_neu = db.session.get(Buchung, b.id) if b.id else None
        return _formular_seite(b_neu, vorgang, modus, form=request.form, status=400)
    if fest:
        protokollieren('buchung_festgeschrieben', f'{B.nummer(b)} {B.euro(b.betrag_cent)}')
        flash(f'Gespeichert und festgeschrieben: {B.nummer(b)}.', 'info')
    else:
        protokollieren('buchung_entwurf', f'Entwurf {b.id} {B.euro(b.betrag_cent)}')
        flash('Als Entwurf gespeichert – zählt noch nirgends mit.', 'info')
    return redirect(url_for('admin.buchhaltung_detail', buchung_id=b.id))


@admin_bp.route('/admin/buchhaltung/<int:buchung_id>/bearbeiten', methods=['GET', 'POST'])
@role_required('superadmin')
def buchhaltung_bearbeiten(buchung_id):
    _rt()
    b = _buchung_oder_404(buchung_id)
    if b.status != 'entwurf' or b.vorgang == 'storno':
        flash('Festgeschriebene Buchungen werden nur per Korrektur geändert.', 'error')
        return redirect(url_for('admin.buchhaltung_detail', buchung_id=b.id))
    if request.method == 'GET':
        return _formular_seite(b, b.vorgang, 'bearbeiten')
    return _speichern(b, b.vorgang, 'bearbeiten')


@admin_bp.route('/admin/buchhaltung/<int:buchung_id>/loeschen', methods=['POST'])
@role_required('superadmin')
def buchhaltung_entwurf_loeschen(buchung_id):
    _rt()
    b = _buchung_oder_404(buchung_id)
    if b.status != 'entwurf':
        flash('Festgeschriebene Buchungen können nicht gelöscht werden.', 'error')
        return redirect(url_for('admin.buchhaltung_detail', buchung_id=b.id))
    beschreibung = f'Entwurf {b.id} {B.euro(b.betrag_cent)} {b.beschreibung}'
    Beleg.query.filter_by(buchung_id=b.id).delete()
    ErstattungZuordnung.query.filter_by(erstattung_id=b.id).delete()
    db.session.delete(b)
    db.session.commit()
    protokollieren('buchung_entwurf_geloescht', beschreibung[:200])
    flash('Entwurf gelöscht.', 'info')
    return redirect(url_for('admin.buchhaltung_liste'))


@admin_bp.route('/admin/buchhaltung/<int:buchung_id>/korrigieren', methods=['GET', 'POST'])
@role_required('superadmin')
def buchhaltung_korrigieren(buchung_id):
    """Korrektur in einem Schritt (V2.15 Nr. 6): vorausgefuelltes Formular + Grund; Speichern schreibt Storno und
    berichtigte Buchung gemeinsam fest. „Nur stornieren“ ist der Ausnahmefall (Hinweis unter „Steht an“).
    Ist schon storniert mit „Berichtigung folgt“, legt dieselbe Seite nur noch die berichtigte Buchung an."""
    rt = _rt()
    original = _buchung_oder_404(buchung_id)
    nachtragen = original in [db.session.get(Buchung, s.bezug_id) for s in B.berichtigung_offen(rt)]
    if not nachtragen:
        ok, warum = B.korrigierbar(original)
        if not ok:
            flash(warum, 'error')
            return redirect(url_for('admin.buchhaltung_detail', buchung_id=original.id))
    modus = 'nachtragen' if nachtragen else 'korrigieren'
    if request.method == 'GET':
        return _formular_seite(original, original.vorgang, modus, original=original)
    grund = (request.form.get('grund') or '').strip()
    neu = Buchung(rechtstraeger_id=rt.id, status='entwurf', vorgang=original.vorgang, erfasst_am=B.jetzt(),
                  erfasst_von=_von(), belegdatum=original.belegdatum, betrag_cent=0)
    try:
        if request.form.get('aktion') == 'nur_storno' and not nachtragen:
            erg = B.stornieren(original, grund, _von(), berichtigung_folgt=bool(request.form.get('berichtigung_folgt')))
        else:
            _formular_lesen(neu, request.form, rt)
            if nachtragen:
                neu.ersetzt_id = original.id
                neu.korrektur_grund = next(s.korrektur_grund for s in B.berichtigung_offen(rt)
                                           if s.bezug_id == original.id)
                db.session.add(neu)
                db.session.flush()
                if neu.vorgang == 'erstattung':
                    _zuordnung_lesen(neu, request.form, rt)
                _belege_uebernehmen(original, neu)
                _belege_hochladen(neu, request.form, request.files)
                erg = B.festschreiben([neu], _von())
            else:
                db.session.add(neu)
                db.session.flush()
                if neu.vorgang == 'erstattung':
                    _zuordnung_lesen(neu, request.form, rt)
                _belege_uebernehmen(original, neu)
                _belege_hochladen(neu, request.form, request.files)
                erg = B.stornieren(original, grund, _von(), berichtigung=neu)
        db.session.commit()
        _doppelte_melden()
    except B.BuchungsFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return _formular_seite(original, original.vorgang, modus, form=request.form, status=400, original=original)
    for b in erg:
        protokollieren('buchung_storniert' if b.vorgang == 'storno' else 'buchung_festgeschrieben',
                       f'{B.nummer(b)} zu {B.nummer(original)}: {grund or b.korrektur_grund}'[:200])
    flash('Korrektur festgeschrieben: ' + ', '.join(B.nummer(b) for b in erg) + '.', 'info')
    return redirect(url_for('admin.buchhaltung_detail', buchung_id=erg[-1].id))


def _belege_uebernehmen(original, neu):
    if not request.form.get('belege_uebernehmen'):
        return
    for alt in Beleg.query.filter(Beleg.buchung_id == original.id, Beleg.geloescht_am.is_(None)):
        db.session.add(Beleg(buchung_id=neu.id, original_name=alt.original_name, mime=alt.mime, groesse=alt.groesse,
                             sha256=alt.sha256, pfad=alt.pfad, belegart=alt.belegart,
                             aufbewahren_bis=alt.aufbewahren_bis, hochgeladen_am=B.jetzt(), hochgeladen_von=_von()))


# --------------------------------------------------------------------------------------------------------------
# Detail + Belege
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/buchhaltung/<int:buchung_id>')
@role_required('superadmin')
def buchhaltung_detail(buchung_id):
    rt = _rt()
    b = _buchung_oder_404(buchung_id)
    version = db.session.get(FinKategorieVersion, b.kategorie_version_id) if b.kategorie_version_id else None
    kategorie = version or (db.session.get(FinKategorie, b.kategorie_id) if b.kategorie_id else None)
    ok, warum = B.korrigierbar(b)
    nachtragen = any(s.bezug_id == b.id for s in B.berichtigung_offen(rt))
    zuordnung = [(db.session.get(Buchung, z.auslage_id), z.betrag_cent)
                 for z in ErstattungZuordnung.query.filter_by(erstattung_id=b.id)]
    erstattet = B.erstattet_je_auslage(rt).get(b.id, 0) if b.vorgang == 'privat' else 0
    return _seite('buchhaltung_detail.html', rt=rt, b=b, kategorie=kategorie, korrigierbar=ok, warum=warum,
                  nachtragen=nachtragen, storniert=B.ist_storniert(b), verlauf=B.verlauf(b), zuordnung=zuordnung,
                  erstattet=erstattet, belege=Beleg.query.filter_by(buchung_id=b.id).order_by(Beleg.id).all(),
                  bereich=db.session.get(FinBereich, b.bereich_id) if b.bereich_id else None,
                  bezug=db.session.get(Buchung, b.bezug_id) if b.bezug_id else None,
                  ersetzt=db.session.get(Buchung, b.ersetzt_id) if b.ersetzt_id else None,
                  belegarten=B.BELEGARTEN, kette_ok=not B.kette_pruefen(rt) if b.status == 'fest' else None,
                  **_detail_b2(rt, b))


def _detail_b2(rt, b):
    """Stufe B2: Herkunft (Zahlungseingang) und Stornorechnung zu Rueckerstattungen von Sporist-Beitraegen."""
    from omn.models import FinNacharbeit, Zahlungseingang
    from omn.zahlungseingang import stornorechnung_offen
    eingang = db.session.get(Zahlungseingang, b.zahlungseingang_id) if b.zahlungseingang_id else None
    storno_rechnung = FinNacharbeit.query.filter_by(art='stornorechnung', bezug=f'buchung:{b.id}').first()
    storno_offen = b.vorgang == 'rueckerstattung' and any(r.id == b.id for _, r in stornorechnung_offen(rt))
    return {'eingang': eingang, 'storno_rechnung': storno_rechnung, 'storno_offen': storno_offen}


@admin_bp.route('/admin/buchhaltung/<int:buchung_id>/beleg', methods=['POST'])
@role_required('superadmin')
def buchhaltung_beleg_nachreichen(buchung_id):
    _rt()
    b = _buchung_oder_404(buchung_id)
    try:
        neu = _belege_hochladen(b, request.form, request.files, nachgereicht=b.status == 'fest')
        if not neu:
            raise B.BuchungsFehler('Bitte eine Datei auswählen.')
        db.session.commit()
        _doppelte_melden()
    except B.BuchungsFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return redirect(url_for('admin.buchhaltung_detail', buchung_id=b.id))
    for beleg in neu:
        protokollieren('beleg_nachgereicht' if beleg.nachgereicht else 'beleg_hinzugefuegt',
                       f'{B.nummer(b) if b.status == "fest" else "Entwurf " + str(b.id)}: {beleg.original_name}'[:200])
    flash(f'{len(neu)} Beleg(e) gespeichert.', 'info')
    return redirect(url_for('admin.buchhaltung_detail', buchung_id=b.id))


@admin_bp.route('/admin/buchhaltung/beleg/<int:beleg_id>')
@role_required('superadmin')
def buchhaltung_beleg(beleg_id):
    beleg = db.session.get(Beleg, beleg_id)
    if beleg is None or beleg.geloescht_am is not None:
        abort(404)
    if request.args.get('ansicht') and os.path.exists(B.vorschau_pfad(beleg)):
        antwort = send_file(B.vorschau_pfad(beleg), mimetype='image/jpeg')
    else:
        pfad = B.beleg_pfad_absolut(beleg)
        if not os.path.exists(pfad):
            abort(404)
        inline = beleg.mime == 'application/pdf' and request.args.get('ansicht')
        antwort = send_file(pfad, mimetype=beleg.mime, as_attachment=not inline, download_name=beleg.original_name)
    antwort.headers['Cache-Control'] = 'no-store'
    return antwort


@admin_bp.route('/admin/buchhaltung/beleg/<int:beleg_id>/loeschen', methods=['POST'])
@role_required('superadmin')
def buchhaltung_beleg_loeschen(beleg_id):
    beleg = db.session.get(Beleg, beleg_id)
    if beleg is None:
        abort(404)
    try:
        B.beleg_loeschen_nach_frist(beleg, _von())
        db.session.commit()
    except B.BuchungsFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return redirect(url_for('admin.buchhaltung_belege'))
    protokollieren('beleg_geloescht', f'Beleg {beleg.id} „{beleg.original_name}“ (Frist bis {beleg.aufbewahren_bis})')
    flash('Beleg gelöscht – die Buchung bleibt mit Vermerk.', 'info')
    return redirect(url_for('admin.buchhaltung_belege'))


@admin_bp.route('/admin/buchhaltung/belege')
@role_required('superadmin')
def buchhaltung_belege():
    rt = _rt()
    from omn.models import FinAbgleich
    belege = (db.session.query(Beleg, Buchung, FinAbgleich)
              .outerjoin(Buchung, Buchung.id == Beleg.buchung_id)
              .outerjoin(FinAbgleich, FinAbgleich.id == Beleg.abgleich_id)
              .filter(db.or_(Buchung.rechtstraeger_id == rt.id, FinAbgleich.rechtstraeger_id == rt.id))
              .order_by(Beleg.id.desc()).limit(300).all())
    return _seite('buchhaltung_belege.html', rt=rt, belege=belege, abgelaufen=B.belege_abgelaufen(),
                  fehlen=B.belege_fehlen(rt))


# --------------------------------------------------------------------------------------------------------------
# Sammelerfassung
# --------------------------------------------------------------------------------------------------------------

SAMMEL_FELDER = ('belegdatum', 'zahlungsdatum', 'betrag', 'gegenpartei', 'beschreibung', 'kategorie_id', 'bereich_id')
SAMMEL_PFLICHT = ('belegdatum', 'zahlungsdatum', 'betrag', 'gegenpartei', 'beschreibung')


@admin_bp.route('/admin/buchhaltung/sammel', methods=['GET', 'POST'])
@role_required('superadmin')
def buchhaltung_sammel():
    """Mehrere fruehere Belege auf einmal -> Entwuerfe. Bei einem Fehler (oder „+ 10 Zeilen“) bleibt ALLES erhalten:
    die Felder ueber das Formular, ausgewaehlte Dateien ueber die Zwischenablage (B.zwischen_*)."""
    rt = _rt()
    zeilen = min(max(request.values.get('zeilen', 10, type=int), 1), 60)
    if request.method == 'GET':
        return _sammel_seite(rt, zeilen, None, {}, {})
    vorgang = request.form.get('vorgang') if request.form.get('vorgang') in ('privat', 'ausgabe') else 'privat'
    erstattung = request.form.get('erstattung') if request.form.get('erstattung') in ('offen', 'keine') else 'keine'
    konto_id = _int('konto_id', request.form)
    # Dateien je Zeile: neu ausgewaehlt geht vor; sonst die aus dem letzten Versuch abgelegte
    dateien = {}
    for i in range(zeilen):
        datei = request.files.get(f'beleg_{i}')
        if datei and datei.filename:
            abgelegt = B.zwischen_ablegen(datei)
            if abgelegt:
                B.zwischen_entfernen(request.form.get(f'zwischen_{i}'))
                dateien[i] = abgelegt
        elif B.zwischen_laden(request.form.get(f'zwischen_{i}')):
            dateien[i] = (request.form.get(f'zwischen_{i}'), B.zwischen_laden(request.form.get(f'zwischen_{i}'))[1])
    if request.form.get('aktion') == 'mehr':
        return _sammel_seite(rt, min(zeilen + 10, 60), request.form, {}, dateien)
    fehler, neu = {}, []
    for i in range(zeilen):
        werte = {f: (request.form.get(f'{f}_{i}') or '').strip() for f in SAMMEL_FELDER}
        if not any(werte[f] for f in SAMMEL_PFLICHT) and i not in dateien:
            continue
        b = Buchung(rechtstraeger_id=rt.id, status='entwurf', vorgang=vorgang, erfasst_am=B.jetzt(),
                    erfasst_von=_von(), belegdatum=B.heute(), betrag_cent=0)
        form = dict(werte, erstattung=erstattung, konto_id=str(konto_id or ''))
        try:
            _formular_lesen(b, form, rt)
            db.session.add(b)
            db.session.flush()
            B.pruefen(b, zum_festschreiben=False)
            if i in dateien:
                geladen = B.zwischen_laden(dateien[i][0])
                if geladen is None:
                    raise B.BuchungsFehler('Die ausgewählte Datei ist nicht mehr da – bitte erneut auswählen.')
                beleg = B.beleg_speichern(b, geladen[0], request.form.get('belegart') or 'eingangsrechnung', _von())
                g.setdefault('belege_neu', []).append(beleg)
            neu.append(b)
        except B.BuchungsFehler as f:
            fehler[i] = str(f)
    if fehler or not neu:
        db.session.rollback()
        g.pop('belege_neu', None)
        if not neu and not fehler:
            flash('Keine Zeile ausgefüllt.', 'error')
        else:
            flash(f'Nichts gespeichert – {len(fehler)} Zeile(n) brauchen eine Korrektur (rot markiert). '
                  'Alle Eingaben und ausgewählten Dateien sind erhalten.', 'error')
        return _sammel_seite(rt, zeilen, request.form, fehler, dateien, 400)
    db.session.commit()
    for schluessel, _name in dateien.values():
        B.zwischen_entfernen(schluessel)
    _doppelte_melden()
    protokollieren('buchung_sammelerfassung', f'{len(neu)} Entwürfe, {B.euro(sum(b.betrag_cent for b in neu))}')
    flash(f'{len(neu)} Entwürfe gespeichert. Jetzt prüfen und festschreiben.', 'info')
    return redirect(url_for('admin.buchhaltung_liste', status='entwurf'))


def _sammel_seite(rt, zeilen, form, fehler, dateien, status=200):
    return _seite('buchhaltung_sammel.html', rt=rt, zeilen=zeilen, form=form, fehler=fehler, dateien=dateien,
                  kategorien_aus=B.kategorien('ausgabe'), bereiche=B.bereiche(),
                  projektkonten=B.konten(rt, projekt=True), belegarten=B.BELEGARTEN), status


# --------------------------------------------------------------------------------------------------------------
# Pruefung + Stammdaten
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/buchhaltung/pruefung')
@role_required('superadmin')
def buchhaltung_pruefung():
    rt = _rt()
    from omn import zahlungseingang as Z
    from omn.models import FinKettenanker
    anker = FinKettenanker.query.filter_by(rechtstraeger_id=rt.id).order_by(FinKettenanker.datum.desc()).first()
    from flask import current_app

    from omn import finanz_wiederherstellung as W
    return _seite('buchhaltung_pruefung.html', rt=rt, ergebnisse=B.pruefung(rt), Z=Z, lauf=Z.letzter_prueflauf(),
                  anker=anker, wiederherstellung=W.letztes_ergebnis(current_app.instance_path))


@admin_bp.route('/admin/buchhaltung/stammdaten')
@role_required('superadmin')
def buchhaltung_stammdaten():
    rt = _rt()
    return _seite('buchhaltung_stammdaten.html', rt=rt, konten_alle=B.konten(rt, nur_aktiv=False),
                  kategorien_alle=B.kategorien(nur_aktiv=False), bereiche_alle=B.bereiche(nur_aktiv=False),
                  konto_arten=B.KONTO_ARTEN, finanzierungsarten=dict(B.FINANZIERUNGSARTEN), version=B.aktuelle_version)


@admin_bp.route('/admin/buchhaltung/konto', methods=['POST'])
@role_required('superadmin')
def buchhaltung_konto():
    rt = _rt()
    konto_id = _int('konto_id', request.form)
    name = (request.form.get('name') or '').strip()[:80]
    hinweis = (request.form.get('hinweis') or '').strip()[:120] or None
    if konto_id:
        k = db.session.get(FinKonto, konto_id)
        if k is None or k.rechtstraeger_id != rt.id:
            abort(404)
        if request.form.get('aktion') == 'umschalten':
            if k.art == 'privat':
                flash('Das Konto „Privat“ bleibt immer aktiv.', 'error')
                return redirect(url_for('admin.buchhaltung_stammdaten'))
            k.aktiv = not k.aktiv
            text = f'{k.name}: {"aktiv" if k.aktiv else "deaktiviert"}'
        else:
            alt = f'{k.name} ({k.hinweis or "–"})'
            k.name = name or k.name
            k.hinweis = hinweis
            text = f'{alt} → {k.name} ({k.hinweis or "–"})'
    else:
        art = request.form.get('art')
        if art not in ('bank', 'paypal', 'bar') or not name:
            flash('Neues Konto: bitte Name und Art (Bank, PayPal, Bargeld) angeben.', 'error')
            return redirect(url_for('admin.buchhaltung_stammdaten'))
        k = FinKonto(rechtstraeger_id=rt.id, name=name, art=art, hinweis=hinweis,
                     sort=len(B.konten(rt, nur_aktiv=False)))
        db.session.add(k)
        text = f'neu: {name} ({art})'
    db.session.commit()
    protokollieren('konto_geaendert', text[:200])
    flash('Konto gespeichert.', 'info')
    return redirect(url_for('admin.buchhaltung_stammdaten'))


@admin_bp.route('/admin/buchhaltung/bereich', methods=['POST'])
@role_required('superadmin')
def buchhaltung_bereich():
    _rt()
    bereich_id = _int('bereich_id', request.form)
    if bereich_id:
        bereich = db.session.get(FinBereich, bereich_id)
        if bereich is None:
            abort(404)
        bereich.aktiv = not bereich.aktiv
        text = f'{bereich.name}: {"aktiv" if bereich.aktiv else "deaktiviert"}'
    else:
        name = (request.form.get('name') or '').strip()[:80]
        if not name or FinBereich.query.filter_by(name=name).first():
            flash('Bitte einen neuen, noch nicht vorhandenen Namen angeben.', 'error')
            return redirect(url_for('admin.buchhaltung_stammdaten'))
        db.session.add(FinBereich(name=name, sort=FinBereich.query.count()))
        text = f'neu: {name}'
    db.session.commit()
    protokollieren('bereich_geaendert', text[:200])
    flash('Bereich gespeichert.', 'info')
    return redirect(url_for('admin.buchhaltung_stammdaten'))


@admin_bp.route('/admin/buchhaltung/kategorie/<int:kategorie_id>', methods=['GET', 'POST'])
@admin_bp.route('/admin/buchhaltung/kategorie/neu', methods=['GET', 'POST'], defaults={'kategorie_id': None})
@role_required('superadmin')
def buchhaltung_kategorie(kategorie_id):
    _rt()
    kat = db.session.get(FinKategorie, kategorie_id) if kategorie_id else None
    if kategorie_id and kat is None:
        abort(404)
    art = kat.art if kat else (request.values.get('art') if request.values.get('art') in ('einnahme', 'ausgabe') else 'ausgabe')
    version = B.aktuelle_version(kat) if kat else None
    namen = json.loads(version.namen) if version else {}
    if request.method == 'POST':
        neue_namen = {s: (request.form.get(f'name_{s}') or '').strip()[:80] for s in B.SPRACHEN}
        if request.form.get('aktion') == 'uebersetzen':
            neue_namen, meldung = _namen_uebersetzen(neue_namen)
            flash(meldung, 'info')
            return _kategorie_seite(kat, art, neue_namen, request.form)
        if not neue_namen['de']:
            flash('Bitte mindestens den deutschen Namen angeben.', 'error')
            return _kategorie_seite(kat, art, neue_namen, request.form, 400)
        finart = request.form.get('finanzierungsart') if art == 'einnahme' else None
        if finart and finart not in dict(B.FINANZIERUNGSARTEN):
            finart = None
        inhalt = dict(namen=json.dumps(neue_namen, ensure_ascii=False), finanzierungsart=finart,
                      umsatz=bool(request.form.get('umsatz')) and art == 'einnahme',
                      balken=bool(request.form.get('balken')) and art == 'einnahme',
                      euer_zeile=(request.form.get('euer_zeile') or '').strip()[:20] or None)
        aenderungen = []
        if kat is None:
            schluessel = 'eigen_' + B.jetzt().strftime('%Y%m%d%H%M%S')
            kat = FinKategorie(schluessel=schluessel, art=art, version=1, sort=len(B.kategorien(art, nur_aktiv=False)) + 1)
            db.session.add(kat)
            db.session.flush()
            db.session.add(FinKategorieVersion(kategorie_id=kat.id, version=1, von=_von(), **inhalt))
            aenderungen.append(f'neu: {neue_namen["de"]}')
        else:
            alt = {f: getattr(version, f) for f in inhalt}
            if alt != inhalt:
                kat.version += 1
                db.session.add(FinKategorieVersion(kategorie_id=kat.id, version=kat.version, von=_von(), **inhalt))
                aenderungen.append(f'Version {kat.version}: ' + ', '.join(f for f in inhalt if alt[f] != inhalt[f]))
        for feld in ('oeffentlich', 'aktiv'):
            neu = bool(request.form.get(feld))
            if getattr(kat, feld) != neu:
                setattr(kat, feld, neu)
                aenderungen.append(f'{feld} → {"ja" if neu else "nein"}')
        db.session.commit()
        if aenderungen:
            protokollieren('kategorie_geaendert', f'{neue_namen["de"]}: {"; ".join(aenderungen)}'[:200])
            flash('Kategorie gespeichert.', 'info')
        else:
            flash('Keine Änderung.', 'info')
        return redirect(url_for('admin.buchhaltung_kategorie', kategorie_id=kat.id))
    return _kategorie_seite(kat, art, namen, None)


def _kategorie_seite(kat, art, namen, form, status=200):
    versionen = (FinKategorieVersion.query.filter_by(kategorie_id=kat.id).order_by(FinKategorieVersion.version.desc())
                 .all() if kat else [])
    benutzt = Buchung.query.filter_by(kategorie_id=kat.id).count() if kat else 0
    return _seite('buchhaltung_kategorie.html', kat=kat, art=art, namen=namen, form=form, versionen=versionen,
                  benutzt=benutzt, version=B.aktuelle_version(kat) if kat else None,
                  finanzierungsarten=B.FINANZIERUNGSARTEN, json=json), status


def _namen_uebersetzen(namen):
    """Leere Sprachen per omn/uebersetzung.py vorschlagen (nur wenn eingeschaltet; Tests nie die echte API)."""
    from omn import uebersetzung
    if not namen.get('de'):
        return namen, 'Bitte zuerst den deutschen Namen eintragen.'
    if not uebersetzung.aktiv():
        return namen, 'Automatische Übersetzung ist ausgeschaltet – bitte selbst eintragen.'
    erg, fehler = dict(namen), 0
    for s in B.SPRACHEN[1:]:
        if not erg.get(s):
            try:
                erg[s] = uebersetzung.uebersetze(namen['de'], 'de', s)[:80]
            except uebersetzung.UebersetzungFehler:
                fehler += 1
    return erg, ('Vorschläge eingetragen – bitte prüfen und speichern.' if not fehler
                 else f'{fehler} Sprache(n) nicht übersetzt – bitte selbst eintragen.')


# --------------------------------------------------------------------------------------------------------------
# Stufe B2: Zahlungseingaenge, Klaeren, Nacharbeit, Stornorechnung
# --------------------------------------------------------------------------------------------------------------

def _eingang_oder_404(eingang_id):
    from omn.models import Zahlungseingang
    e = db.session.get(Zahlungseingang, eingang_id)
    if e is None:
        abort(404)
    return e


@admin_bp.route('/admin/buchhaltung/eingaenge')
@role_required('superadmin')
def buchhaltung_eingaenge():
    from omn import zahlungseingang as Z
    from omn.models import FinNacharbeit, Zahlungseingang
    rt = _rt()
    alle = request.args.get('alle') == '1'
    q = Zahlungseingang.query
    if not alle:
        q = q.filter(Zahlungseingang.zustand != 'verarbeitet')
    eingaenge = q.order_by(Zahlungseingang.empfangen_am.desc()).limit(500).all()
    nacharbeit = (FinNacharbeit.query.filter(FinNacharbeit.zustand != 'erledigt')
                  .order_by(FinNacharbeit.erstellt_am).all())
    return _seite('buchhaltung_eingaenge.html', rt=rt, eingaenge=eingaenge, alle=alle, nacharbeit=nacharbeit, Z=Z,
                  haupt={e.id: Z.haupt_buchung(e) for e in eingaenge},
                  gesamt=Zahlungseingang.query.count())


@admin_bp.route('/admin/buchhaltung/eingang/<int:eingang_id>')
@role_required('superadmin')
def buchhaltung_eingang(eingang_id):
    from omn import zahlungseingang as Z
    rt = _rt()
    e = _eingang_oder_404(eingang_id)
    h = Z.haupt_buchung(e)
    rest = B.ungeklaert_rest(h) if h is not None and h.vorgang == 'ungeklaert' else 0
    storniert = B.stornierte_ids(rt)
    buchungen = (Buchung.query.filter_by(zahlungseingang_id=e.id, status='fest').order_by(Buchung.kette_nr).all())
    sporist_ok, sporist_info = Z.klaeren_sporist_moeglich(e) if rest else (False, '')
    return _seite('buchhaltung_eingang.html', rt=rt, e=e, Z=Z, h=h, rest=rest, buchungen=buchungen,
                  storniert=storniert, eintrag=Z.eintrag_von(e), verlauf=Z.eingang_verlauf(e),
                  nacharbeit=Z.nacharbeit_zu(e), kategorien=[k for k in B.kategorien('einnahme')
                                                              if k.schluessel != 'sporist'],
                  sporist_ok=sporist_ok, sporist_info=sporist_info, heute_iso=B.heute().isoformat(),
                  meldungen=_meldungen(e))


def _meldungen(e):
    from omn.models import ZahlungseingangMeldung
    return (ZahlungseingangMeldung.query.filter_by(eingang_id=e.id)
            .order_by(ZahlungseingangMeldung.zeitpunkt, ZahlungseingangMeldung.id).all())


def _eingang_aktion(eingang_id, aktion, audit, erfolg):
    """Gemeinsamer Rahmen: Aktion ausfuehren, Fehler als Hinweis zeigen, Audit, zurueck zur Detailseite."""
    from omn import zahlungseingang as Z
    _rt()
    e = _eingang_oder_404(eingang_id)
    try:
        ergebnis = aktion(e)
    except (Z.EingangFehler, B.BuchungsFehler) as f:
        db.session.rollback()
        flash(str(f), 'error')
    else:
        protokollieren(audit, f'{e.referenz}'[:200])
        flash(erfolg(ergebnis) if callable(erfolg) else erfolg, 'info')
    return redirect(url_for('admin.buchhaltung_eingang', eingang_id=eingang_id))


@admin_bp.route('/admin/buchhaltung/eingang/<int:eingang_id>/verarbeiten', methods=['POST'])
@role_required('superadmin')
def buchhaltung_eingang_verarbeiten(eingang_id):
    from omn import zahlungseingang as Z
    return _eingang_aktion(eingang_id, lambda e: Z.verarbeiten(e.id), 'zahlungseingang_verarbeitet',
                           lambda z: f'Erneut verarbeitet – Zustand jetzt: {Z.ZUSTAND_TEXT.get(z, z)}.')


@admin_bp.route('/admin/buchhaltung/eingang/<int:eingang_id>/zuordnen', methods=['POST'])
@role_required('superadmin')
def buchhaltung_eingang_zuordnen(eingang_id):
    from omn import zahlungseingang as Z
    f = request.form
    return _eingang_aktion(eingang_id, lambda e: Z.klaeren_zuordnen(
        e, _int('kategorie_id', f), B.betrag_lesen(f.get('betrag')), f.get('grund'), _von()),
        'zahlungseingang_zugeordnet', lambda b: f'Zugeordnet: {B.nummer(b)} über {B.euro(b.betrag_cent)}.')


@admin_bp.route('/admin/buchhaltung/eingang/<int:eingang_id>/sporist', methods=['POST'])
@role_required('superadmin')
def buchhaltung_eingang_sporist(eingang_id):
    from omn import zahlungseingang as Z
    return _eingang_aktion(eingang_id, lambda e: Z.klaeren_sporist(e, request.form.get('grund'), _von()),
                           'zahlungseingang_sporist',
                           lambda z: f'Als Sporist-Beitrag zugeordnet: veröffentlicht bis '
                                     f'{z.zeitraum_bis.strftime("%d.%m.%Y")}, Rechnung {z.rechnung_nr or "(folgt)"}.')


@admin_bp.route('/admin/buchhaltung/eingang/<int:eingang_id>/zurueck', methods=['POST'])
@role_required('superadmin')
def buchhaltung_eingang_zurueck(eingang_id):
    from omn import zahlungseingang as Z
    f = request.form
    return _eingang_aktion(eingang_id, lambda e: Z.klaeren_zurueck(
        e, B.betrag_lesen(f.get('betrag')), B.datum_lesen(f.get('datum'), was='das Datum der Rücküberweisung'),
        f.get('grund'), _von()), 'zahlungseingang_zurueckgezahlt',
        lambda b: f'Rückzahlung gebucht: {B.nummer(b)} über {B.euro(b.betrag_cent)}.')


@admin_bp.route('/admin/buchhaltung/eingang/<int:eingang_id>/eur', methods=['POST'])
@role_required('superadmin')
def buchhaltung_eingang_eur(eingang_id):
    from omn import zahlungseingang as Z
    return _eingang_aktion(eingang_id, lambda e: Z.eur_betrag_eintragen(
        e, B.betrag_lesen(request.form.get('betrag')), _von()), 'zahlungseingang_eur_betrag',
        lambda z: f'EUR-Betrag eingetragen – Zustand jetzt: {Z.ZUSTAND_TEXT.get(z, z)}.')


@admin_bp.route('/admin/buchhaltung/eingang/<int:eingang_id>/abhaken', methods=['POST'])
@role_required('superadmin')
def buchhaltung_eingang_abhaken(eingang_id):
    from omn import zahlungseingang as Z
    return _eingang_aktion(eingang_id, lambda e: Z.abhaken(e, request.form.get('grund'), _von()),
                           'zahlungseingang_abgehakt', 'Als geprüft abgehakt.')


@admin_bp.route('/admin/buchhaltung/klaerung/<int:buchung_id>/zuruecknehmen', methods=['POST'])
@role_required('superadmin')
def buchhaltung_klaerung_zuruecknehmen(buchung_id):
    from omn import zahlungseingang as Z
    _rt()
    k = _buchung_oder_404(buchung_id)
    try:
        Z.klaerung_zuruecknehmen(k, request.form.get('grund'), _von())
    except (Z.EingangFehler, B.BuchungsFehler) as f:
        db.session.rollback()
        flash(str(f), 'error')
    else:
        protokollieren('klaerung_zurueckgenommen', B.nummer(k))
        flash(f'Klärung {B.nummer(k)} zurückgenommen – der Betrag ist wieder ungeklärt.', 'info')
    if k.zahlungseingang_id:
        return redirect(url_for('admin.buchhaltung_eingang', eingang_id=k.zahlungseingang_id))
    return redirect(url_for('admin.buchhaltung_detail', buchung_id=k.id))


@admin_bp.route('/admin/buchhaltung/nacharbeit/<int:nacharbeit_id>/wiederholen', methods=['POST'])
@role_required('superadmin')
def buchhaltung_nacharbeit_wiederholen(nacharbeit_id):
    from omn import zahlungseingang as Z
    from omn.models import FinNacharbeit
    _rt()
    n = db.session.get(FinNacharbeit, nacharbeit_id)
    if n is None:
        abort(404)
    erledigt, _ = Z.nacharbeit_ausfuehren([n.id])
    n = db.session.get(FinNacharbeit, nacharbeit_id)
    protokollieren('nacharbeit_wiederholt', f'{n.art} {n.bezug}')
    if erledigt:
        flash(f'{Z.NACHARBEIT_TEXT.get(n.art, n.art)} erledigt.', 'info')
    else:
        flash(f'{Z.NACHARBEIT_TEXT.get(n.art, n.art)} wieder gescheitert: {n.letzter_fehler}', 'error')
    zurueck = request.form.get('zurueck') or ''
    if not (zurueck.startswith('/admin/buchhaltung/') and '//' not in zurueck and '\\' not in zurueck):
        zurueck = url_for('admin.buchhaltung_eingaenge')       # nur eigene Seiten (keine offene Weiterleitung)
    return redirect(zurueck)


@admin_bp.route('/admin/buchhaltung/<int:buchung_id>/stornorechnung', methods=['POST'])
@role_required('superadmin')
def buchhaltung_stornorechnung(buchung_id):
    from omn import zahlungseingang as Z
    _rt()
    r = _buchung_oder_404(buchung_id)
    try:
        n = Z.stornorechnung_anlegen(r, _von())
    except Z.EingangFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
    else:
        protokollieren('stornorechnung', f'{B.nummer(r)} {n.ergebnis or ""}')
        if n.zustand == 'erledigt':
            flash(f'Stornorechnung {n.ergebnis} erstellt und als Beleg angehängt.', 'info')
        else:
            flash(f'Stornorechnung {n.ergebnis or ""} noch nicht fertig: {n.letzter_fehler}', 'error')
    return redirect(url_for('admin.buchhaltung_detail', buchung_id=buchung_id))


# --------------------------------------------------------------------------------------------------------------
# Stufe B3a: Kontenabgleich (V2.8), Jahresuebersicht (B9), Jahresabschluss (B7)
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/buchhaltung/abgleich', methods=['GET', 'POST'])
@role_required('superadmin')
def buchhaltung_abgleich():
    from omn import kontenabgleich as K
    rt = _rt()
    if request.method == 'POST':
        try:
            stand = K.stand_lesen(request.form.get('stand'))
            stichtag = B.datum_lesen(request.form.get('stichtag'), was='den Stichtag')
            a = K.speichern(rt, _int('konto_id', request.form), stichtag, stand, request.files.get('auszug'), _von(),
                            request.form.get('bemerkung'))
            db.session.commit()
        except B.BuchungsFehler as f:
            db.session.rollback()
            flash(str(f), 'error')
            return _abgleich_seite(rt, form=request.form, status=400)
        konto = db.session.get(FinKonto, a.konto_id)
        protokollieren('kontenabgleich', f'{konto.name} zum {a.stichtag.strftime("%d.%m.%Y")}: Auszug '
                       f'{B.euro(a.stand_auszug_cent)}, gebucht {B.euro(a.stand_gebucht_cent)} – {a.ergebnis}')
        if a.ergebnis == 'abgestimmt':
            flash(f'✓ {konto.name} abgestimmt bis {a.stichtag.strftime("%d.%m.%Y")}.', 'info')
        else:
            flash(f'{konto.name}: Differenz {B.euro(a.stand_auszug_cent - a.stand_gebucht_cent, True)} – bitte die '
                  'Buchungen unten durchsehen.', 'error')
        return redirect(url_for('admin.buchhaltung_abgleich_detail', abgleich_id=a.id))
    return _abgleich_seite(rt)


def _Z():
    from omn import zahlungseingang
    return zahlungseingang


@admin_bp.route('/admin/buchhaltung/abgleich/<int:abgleich_id>/ungueltig', methods=['POST'])
@role_required('superadmin')
def buchhaltung_abgleich_ungueltig(abgleich_id):
    """Nachweislich fehlerhaften Abgleich dokumentiert fuer ungueltig erklaeren (Auflage 05.12.2026 abends)."""
    from omn import kontenabgleich as K
    from omn.models import FinAbgleich
    rt = _rt()
    a = db.session.get(FinAbgleich, abgleich_id)
    if a is None or a.rechtstraeger_id != rt.id:
        abort(404)
    try:
        w = K.ungueltig_erklaeren(rt, a, request.form.get('grund'), _von(), request.files.get('nachweis'),
                                  request.form.get('jahr_bestaetigt'))
        db.session.commit()
    except B.BuchungsFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return redirect(url_for('admin.buchhaltung_abgleich_detail', abgleich_id=abgleich_id))
    konto = db.session.get(FinKonto, a.konto_id)
    protokollieren('abgleich_ungueltig', f'{konto.name} zum {a.stichtag.strftime("%d.%m.%Y")}'
                   f'{f" (Abschluss {w.abschluss_jahr} bleibt unverändert)" if w.abschluss_jahr else ""}: {w.grund}'[:200])
    flash(f'Abgleich {konto.name} zum {a.stichtag.strftime("%d.%m.%Y")} ist für ungültig erklärt. Er bleibt '
          'unverändert sichtbar. Bitte neu abgleichen.', 'info')
    return redirect(url_for('admin.buchhaltung_abgleich_detail', abgleich_id=abgleich_id))


def _abgleich_seite(rt, form=None, status=200):
    from omn import kontenabgleich as K
    from omn.models import FinAbgleich, FinAbgleichWiderruf
    heute = B.heute()
    vorschlag = heute.replace(day=1) - timedelta(days=1)          # letzter Tag des Vormonats
    letzte = (FinAbgleich.query.filter_by(rechtstraeger_id=rt.id)
              .order_by(FinAbgleich.erfasst_am.desc(), FinAbgleich.id.desc()).limit(30).all())
    staende = K._Staende(rt)
    return _seite('buchhaltung_abgleich.html', rt=rt, stand=K.stand(rt), form=form or {}, letzte=letzte,
                  gilt={a.id: K.gueltig(a, staende) for a in letzte}, vorschlag=vorschlag.isoformat(),
                  widerrufen={w.abgleich_id for w in FinAbgleichWiderruf.query.filter_by(rechtstraeger_id=rt.id)},
                  heute_iso=heute.isoformat(), tage=K.TAGE_HINWEIS,
                  konto_vorwahl=request.args.get('konto', type=int), Z=_Z()), status


@admin_bp.route('/admin/buchhaltung/abgleich/<int:abgleich_id>')
@role_required('superadmin')
def buchhaltung_abgleich_detail(abgleich_id):
    from omn import kontenabgleich as K
    from omn.models import FinAbgleich
    rt = _rt()
    a = db.session.get(FinAbgleich, abgleich_id)
    if a is None or a.rechtstraeger_id != rt.id:
        abort(404)
    vorher = K.vorheriger_abgestimmter(rt, a)
    return _seite('buchhaltung_abgleich_detail.html', rt=rt, a=a, konto=db.session.get(FinKonto, a.konto_id),
                  gilt=K.gueltig(a), grund=K.ungueltig_grund(a), vorher=vorher, belege=K.belege(a),
                  widerruf=K.widerruf(a), jahr_zu=not B.jahr_offen(rt, a.stichtag.year),
                  buchungen=K.buchungen_seit(rt, a.konto_id, vorher.stichtag if vorher else None, a.stichtag),
                  entwuerfe=K.entwuerfe_bis(rt, a.konto_id, a.stichtag),
                  stand_heute=B.kontostaende(rt, a.stichtag).get(a.konto_id, 0), Z=_Z())


@admin_bp.route('/admin/buchhaltung/jahr')
@admin_bp.route('/admin/buchhaltung/jahr/<int:jahr>')
@role_required('superadmin')
def buchhaltung_jahr(jahr=None):
    from omn import jahresabschluss as J
    from omn import zahlungseingang as Z
    rt = _rt()
    heute = B.heute()
    start = J.erstes_jahr(rt) or heute.year
    if jahr is None:
        offen = J.offene_jahre(rt)
        jahr = offen[0] if offen else heute.year
    if jahr < min(start, heute.year) - 1 or jahr > heute.year:
        abort(404)
    ok, voraus, kenntnis = J.moeglich(rt, jahr) if jahr < heute.year else (False, [], False)
    return _seite('buchhaltung_jahr.html', rt=rt, jahr=jahr, u=J.jahresuebersicht(rt, jahr),
                  jahre=list(range(heute.year, min(start, heute.year) - 1, -1)), heute=heute,
                  moeglich=ok, voraussetzungen=voraus, kenntnis=kenntnis,
                  abgeschlossen={a.jahr for a in J.abschluesse(rt)}, Z=Z,
                  el=_el_nachrichtlich(rt, jahr))


def _el_nachrichtlich(rt, jahr):
    """Nachrichtlicher Kasten Eigenleistung (EL1b, Spezifikation 10): ausserhalb der Gegenueberstellung, liest nur
    el_*-Tabellen; die Finanzzahlen bleiben unberuehrt."""
    from omn import eigenleistung_bewertung as BW
    return BW.nachrichtlich(rt, jahr)


@admin_bp.route('/admin/buchhaltung/jahr/<int:jahr>/abschliessen', methods=['POST'])
@role_required('superadmin')
def buchhaltung_jahr_abschliessen(jahr):
    from omn import jahresabschluss as J
    rt = _rt()
    if request.form.get('bestaetigt') != str(jahr):
        flash(f'Bitte zur Bestätigung die Jahreszahl {jahr} eintippen.', 'error')
        return redirect(url_for('admin.buchhaltung_jahr', jahr=jahr))
    try:
        a = J.abschliessen(rt, jahr, _von(), kenntnis=bool(request.form.get('kenntnis')))
        db.session.commit()
    except B.BuchungsFehler as f:
        db.session.rollback()
        flash(str(f), 'error')
        return redirect(url_for('admin.buchhaltung_jahr', jahr=jahr))
    protokollieren('jahr_abgeschlossen', f'{jahr}: Geldbestand {B.euro(a.geldbestand_cent)}, frei {B.euro(a.frei_cent)}, '
                   f'Prüfsumme {a.pruefsumme[:12]}…')
    flash(f'🔒 {jahr} ist abgeschlossen. Übertrag nach {jahr + 1}: {B.euro(a.geldbestand_cent)}.', 'info')
    return redirect(url_for('admin.buchhaltung_jahr', jahr=jahr))


# --------------------------------------------------------------------------------------------------------------
# Stufe B3b: Exporte (CSV/ZIP/PDF) + Verfahrensdokumentation -- nur lesen; jeder Download steht im Audit-Log
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/buchhaltung/jahr/<int:jahr>/export/<art>')
@role_required('superadmin')
def buchhaltung_export(jahr, art):
    from omn import finanz_export as X
    from omn import jahresabschluss as J
    rt = _rt()
    heute = B.heute()
    start = J.erstes_jahr(rt) or heute.year
    if art not in X.ARTEN or jahr < min(start, heute.year) - 1 or jahr > heute.year:
        abort(404)
    st = X.stand(rt, jahr)
    daten, mime, name = X.erzeugen(st, art)
    protokollieren('finanz_export', f'{jahr} {art} ({"eingefroren" if st.eingefroren else "vorläufig"}, '
                   f'{len(st.buchungen)} Buchungen)')
    return send_file(daten, mimetype=mime, as_attachment=True, download_name=name, max_age=0)


@admin_bp.route('/admin/buchhaltung/verfahrensdokumentation.pdf')
@role_required('superadmin')
def buchhaltung_verfahrensdoku():
    import io

    from omn import verfahrensdoku
    protokollieren('finanz_export', 'Verfahrensdokumentation')
    return send_file(io.BytesIO(verfahrensdoku.pdf()), mimetype='application/pdf', as_attachment=True,
                     download_name='verfahrensdokumentation_finanzen.pdf', max_age=0)
