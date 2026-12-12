"""Redaktionelle Seiteninhalte: Content-Bloecke und der Unterstuetzungsbalken (nur Admin, Quelle: omn/balken.py)."""
from flask import abort, flash, redirect, render_template, request, session, url_for

from omn import balken as BK
from omn import buchhaltung as B
from omn import einstellungen as E
from omn import transparenz as TR
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, login_required
from omn.extensions import db
from omn.models import ContentBlock, Spende


# --- Unterstuetzungsbalken (nur im Admin; Adresse und Tabelle heissen historisch „spenden“) ---

def _betrag(name, titel):
    """Euro-Betrag ab 0 aus dem Formular. Wirft ValueError mit lesbarem Text."""
    roh = (request.form.get(name) or '0').strip().replace(',', '.')
    try:
        wert = float(roh)
    except ValueError:
        raise ValueError(f'{titel}: bitte eine Zahl angeben.') from None
    if not 0 <= wert <= 1e9:                                   # faengt auch nan und inf ab
        raise ValueError(f'{titel}: bitte einen Betrag ab 0 angeben.')
    return round(wert, 2)


@admin_bp.route('/admin/spenden', methods=['GET', 'POST'])
@login_required
def spenden_admin():
    chef = session.get('admin_role') == 'superadmin'
    spende = Spende.query.first() or Spende(ziel_betrag=0, aktueller_betrag=0, sichtbar=False)
    if request.method == 'POST':
        if not chef and ('quelle' in request.form or 'jahr' in request.form):
            abort(403)                                         # Finanzstaende sind Sache des Superadmins
        try:
            ziel = _betrag('ziel_betrag', 'Ziel')
            hand = _betrag('aktueller_betrag', 'Betrag von Hand')
            quelle, jahr = (_quelle_lesen() if chef else (BK.quelle(), BK.jahr()))
        except ValueError as f:
            return _balken_seite(spende, chef, str(f)), 400
        geaendert = []
        for titel, alt, neu in (('Ziel', spende.ziel_betrag or 0, ziel),
                                ('Betrag von Hand', spende.aktueller_betrag or 0, hand)):
            if alt != neu:
                geaendert.append(f'{titel}: {alt:.2f} → {neu:.2f}')
        spende.ziel_betrag, spende.aktueller_betrag = ziel, hand
        db.session.add(spende)
        if chef:
            for titel, schluessel, alt, neu in (('Quelle', BK.S_QUELLE, BK.quelle(), quelle),
                                                ('Jahr', BK.S_JAHR, BK.jahr(), jahr)):
                if alt != neu:
                    geaendert.append(f'{titel}: {alt} → {neu}')
                if E.wert(schluessel) != neu:
                    E.setzen(schluessel, neu, session.get('admin_username', ''))
        db.session.commit()
        if geaendert:
            protokollieren('balken_geaendert', '; '.join(geaendert)[:200])
        flash('Gespeichert.' if geaendert else 'Keine Änderung.', 'info')
        return redirect(url_for('admin.spenden_admin'))
    return _balken_seite(spende, chef)


def _geld(betrag):
    return f'{betrag:,.2f} €'.translate(str.maketrans(',.', '.,')).replace(',00 €', ' €')


def _quelle_lesen():
    quelle = request.form.get('quelle', BK.quelle())
    if quelle not in dict(BK.QUELLEN):
        raise ValueError('Quelle: ungültige Auswahl.')
    roh, heuer = (request.form.get('jahr') or str(BK.jahr())).strip(), B.heute().year
    if not (roh.isascii() and roh.isdigit() and 2025 <= int(roh) <= heuer):
        raise ValueError(f'Kalenderjahr: erlaubt sind 2025 bis {heuer}.')
    return quelle, int(roh)


def _balken_seite(spende, chef, fehler=None):
    quelle, jahr = BK.quelle(), BK.jahr()
    # Veroeffentlichungsstaende koennen freigegeben, aber noch nicht oeffentlich sein -> nur der Superadmin sieht sie.
    wert = BK.aus_veroeffentlichung(jahr) if chef and quelle == 'veroeffentlichung' else None
    betrag = spende.aktueller_betrag if quelle == 'hand' else (wert.euro if wert else None)
    return render_template('spenden.html', spende=spende, chef=chef, fehler=fehler, quelle=quelle, jahr=jahr,
                           quellen=BK.QUELLEN, wert=wert, betrag=betrag, geld=_geld, oeffentlich=TR.eingeschaltet())


# --- Website-Inhalte ---

@admin_bp.route('/admin/inhalte', methods=['GET', 'POST'])
@login_required
def inhalte_admin():
    nachricht = None
    fehler = None
    if request.method == 'POST':
        schluessel = request.form.get('schluessel', '').strip()
        sprache = request.form.get('sprache', 'de')
        inhalt = request.form.get('inhalt', '').strip()
        if not schluessel or not inhalt:
            fehler = 'Schlüssel und Inhalt erforderlich.'
        else:
            block = ContentBlock.query.filter_by(schluessel=schluessel, sprache=sprache).first()
            if block:
                block.inhalt = inhalt
            else:
                block = ContentBlock(schluessel=schluessel, sprache=sprache, inhalt=inhalt)
                db.session.add(block)
            db.session.commit()
            nachricht = f'Content-Block "{schluessel}" ({sprache}) gespeichert!'
    bloecke = ContentBlock.query.order_by(ContentBlock.schluessel, ContentBlock.sprache).all()
    return render_template('inhalte.html', bloecke=bloecke, nachricht=nachricht, fehler=fehler)


@admin_bp.route('/admin/inhalte/delete/<int:block_id>', methods=['POST'])
@login_required
def inhalte_delete(block_id):
    block = ContentBlock.query.get_or_404(block_id)
    db.session.delete(block)
    db.session.commit()
    protokollieren('inhalt_geloescht', f'Block #{block_id}')
    return redirect(url_for('admin.inhalte_admin'))
