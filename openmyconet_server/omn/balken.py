"""balken.py -- Wert des Unterstuetzungsbalkens (Stufe B4c, 12.12.2026). Nur im Admin sichtbar.

Quelle 'hand' (Startwert): Spende.aktueller_betrag. Quelle 'veroeffentlichung': genau die bereits gepruefte und
freigegebene Zahl „Freiwillige Zuwendungen“ aus dem neuesten Finanz-Stand des eingestellten Kalenderjahres -- nie
live aus der Buchhaltung, nie aus anderen Zeilen errechnet. Laesst sie sich nicht verwenden, gibt es KEINEN Wert
(mit Grund), nie eine Null und nie den Wert eines aelteren Stands.

P10: Die oeffentliche Schnittstelle /api/v1/spenden ist unabhaengig von der Quelle stumm (omn/public.py).
P11: Ob der Stand taugt, entscheiden die Kategorie-Versionen, mit denen SEINE Buchungen festgeschrieben wurden
(Position kette_bis). Versionen werden nur angehaengt, Buchungen sind unveraenderbar -- spaetere Aenderungen an
Kategorien wirken deshalb auf bestehende Staende nicht.
"""
import json
from dataclasses import dataclass
from datetime import date

from omn import buchhaltung as B
from omn import einstellungen as E
from omn import transparenz as TR
from omn import veroeffentlichung as V
from omn import veroeffentlichung_fin as VF
from omn.models import Rechtstraeger

FINART = 'zuwendung'
ZEILE = f'einnahmen:{FINART}'
QUELLEN = (('hand', 'von Hand'), ('veroeffentlichung', 'aus der letzten Veröffentlichung'))
# Interne Merker in der Tabelle `einstellung` (nicht auf der Einstellungsseite, gepflegt unter /admin/spenden)
S_QUELLE, S_JAHR = '_balken_quelle', '_balken_jahr'


@dataclass(frozen=True)
class Wert:
    euro: int | None         # volle Euro wie veroeffentlicht; None = kein Wert
    grund: str = ''          # warum es keinen Wert gibt
    stand: object = None


def quelle():
    return E.wert(S_QUELLE) or 'hand'


def jahr():
    return E.wert(S_JAHR) or B.heute().year


def aus_veroeffentlichung(kalenderjahr):
    rt = Rechtstraeger.query.order_by(Rechtstraeger.id).first()
    staende = V.staende('fin', rt, kalenderjahr) if rt else []
    if not staende:
        return Wert(None, f'Für {kalenderjahr} gibt es keinen Veröffentlichungsstand der Finanzen.')
    stand = staende[-1]
    if TR.zustand('fin', stand)[0] != TR.GUELTIG:
        return Wert(None, 'Der neueste Stand wurde zurückgezogen. Ein älterer Stand rückt nicht nach.', stand)
    zeilen = json.loads(stand.oeffentlich)['zeilen']
    if ZEILE not in zeilen:
        return Wert(None, 'Der Stand weist freiwillige Zuwendungen nicht als eigene Zeile aus (keine vorhanden, '
                          'ausgeblendet oder unter „Weitere“ zusammengefasst).', stand)
    if not _zuordnung_passt(rt, stand):
        return Wert(None, 'Das Merkmal „zählt für den Unterstützungsbalken“ passt bei den Buchungen dieses Stands nicht '
                          'genau zur Zeile „Freiwillige Zuwendungen“. Eine Teilsumme wäre eine neue, ungeprüfte Zahl.',
                    stand)
    return Wert(zeilen[ZEILE], '', stand)


def _zuordnung_passt(rt, stand):
    """P11: alle Zuwendungen des Stands tragen eine Version MIT Merkmal, alle uebrigen Einnahmen eine OHNE."""
    pos = json.loads(stand.positionen)
    roh, _ = VF.rohzeilen(rt, stand.jahr, date.fromisoformat(pos['stichtag']), pos['kette_bis'])
    cache = B._cache(rt)
    for zeile, bausteine in roh.items():
        if not zeile.startswith('E|'):
            continue
        for v in bausteine:
            version = VF._version(cache[int(v[1:])], cache)
            if bool(version and version.balken) != (zeile == f'E|{FINART}'):
                return False
    return True
