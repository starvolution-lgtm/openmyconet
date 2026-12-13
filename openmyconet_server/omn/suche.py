"""
suche.py -- Suche im fachlichen Austausch und in den Themenraeumen (13.12.2026).

Reine Textlogik + Abfragen; die BERECHTIGUNG liegt beim Aufrufer:
austausch_suchen() durchsucht ausschliesslich die uebergebenen Austausche (Nutzerseite:
kollaboration.austausch_bereiche_von, Admin: alle), die Themenraum-Suche steht in
omn/themen.py und nimmt nur sichtbare Inhalte.

Verglichen wird in Python statt per SQL-LIKE: SQLite und PostgreSQL behandeln Gross-/
Kleinschreibung bei Umlauten verschieden. 'Bodenfuehler' findet 'Bodenfühler' und umgekehrt.
Alle Suchwoerter muessen vorkommen (UND), auch als Wortteil.
"""
import unicodedata

from markupsafe import Markup
from sqlalchemy.orm import selectinload
from werkzeug.utils import secure_filename

from omn import schlagworte
from omn.models import Aufgabe, Kommentar

FRAGE_MAX = 100
WOERTER_MAX = 8


class _Faltung(dict):
    """Zeichentabelle fuer str.translate: klein, ohne Akzente, ä/ö/ü/ß -> ae/oe/ue/ss."""
    _FEST = {'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'ß': 'ss'}

    def __missing__(self, code):
        zeichen = chr(code).lower()
        wert = self._FEST.get(zeichen)
        if wert is None:
            wert = ''.join(c for c in unicodedata.normalize('NFKD', zeichen) if not unicodedata.combining(c))
        self[code] = wert
        return wert


_TABELLE = _Faltung()


def _nfc(text):
    return unicodedata.normalize('NFC', text or '')


def falten(text):
    return _nfc(text).translate(_TABELLE)


def frage_lesen(args):
    return ' '.join((args.get('q') or '').split())[:FRAGE_MAX]


def woerter(frage):
    """Suchwoerter im Original (fuer Dateinamen und Hervorhebung)."""
    return [w for w in _nfc(frage).split() if falten(w)][:WOERTER_MAX]


def _im_dateinamen(wort, name):
    # secure_filename hat beim Hochladen Umlaute auf den Grundbuchstaben gekuerzt (Fühler -> Fuhler)
    kurz = secure_filename(wort).lower()
    return falten(wort) in falten(name) or (bool(kurz) and kurz in name.lower())


def passt(worte, texte, dateinamen=(), umfeld=''):
    """True, wenn jedes Wort in texte/dateinamen oder im umfeld (z. B. Titel der Diskussion)
    vorkommt -- und mindestens eines im Eintrag selbst."""
    eigen = '\n'.join(falten(x) for x in texte)
    aussen = falten(umfeld)
    selbst = False
    for w in worte:
        if falten(w) in eigen or any(_im_dateinamen(w, n) for n in dateinamen):
            selbst = True
        elif falten(w) not in aussen:
            return False
    return selbst


def enthaelt(worte, text):
    """True, wenn mindestens ein Suchwort im Text steht."""
    gefaltet = falten(text)
    return any(falten(w) in gefaltet for w in worte)


def _fundstellen(text, worte):
    """[(von, bis)] der Treffer in `text` (NFC), zusammengefasst und sortiert."""
    gefaltet, herkunft = [], []
    for i, zeichen in enumerate(text):
        f = zeichen.translate(_TABELLE)
        gefaltet.append(f)
        herkunft.extend([i] * len(f))
    gefaltet = ''.join(gefaltet)
    stellen = []
    for w in {falten(x) for x in worte}:
        pos = gefaltet.find(w)
        while pos != -1:
            stellen.append((herkunft[pos], herkunft[pos + len(w) - 1] + 1))
            pos = gefaltet.find(w, pos + len(w))
    ergebnis = []
    for von, bis in sorted(stellen):
        if ergebnis and von <= ergebnis[-1][1]:
            ergebnis[-1] = (ergebnis[-1][0], max(bis, ergebnis[-1][1]))
        else:
            ergebnis.append((von, bis))
    return ergebnis


def _mit_marken(text, stellen):
    teile, pos = [], 0
    for von, bis in stellen:
        teile += [Markup.escape(text[pos:von]), Markup('<mark>{}</mark>').format(text[von:bis])]
        pos = bis
    teile.append(Markup.escape(text[pos:]))
    return Markup('').join(teile)


def markieren(text, worte):
    """Ganzer Text, alles escaped, Treffer in <mark>."""
    text = _nfc(text)
    return _mit_marken(text, _fundstellen(text, worte))


def auszug(text, worte, laenge=260):
    """Ausschnitt um den ersten Treffer (ohne Treffer: Anfang), Treffer in <mark>."""
    text = ' '.join(_nfc(text).split())
    stellen = _fundstellen(text, worte)
    von = max(0, stellen[0][0] - laenge // 3) if stellen and len(text) > laenge else 0
    if von:
        von = text.find(' ', von, stellen[0][0]) + 1 or von      # am Wortanfang beginnen
    bis = min(len(text), von + laenge)
    if bis < len(text):
        bis = max(text.rfind(' ', von, bis), stellen[0][1] if stellen else 0) if ' ' in text[von:bis] else bis
    teil = text[von:bis]
    return (Markup('… ') if von else Markup('')) + _mit_marken(teil, _fundstellen(teil, worte)) + (
        Markup(' …') if bis < len(text) else Markup(''))


def austausch_suchen(bereiche, frage, auswahl):
    """Treffer in GENAU den uebergebenen (bereits berechtigten) Austauschen:
    [{'a', 'titel_treffer', 'aufgaben', 'kommentare'}], leere Bereiche entfallen.
    auswahl = schlagworte.filter_lesen(...). Aufgaben tragen keine Zuordnung und erscheinen nur
    ohne Projekt-/Themen-Filter und nur, wenn sie in dem Austausch eingeschaltet sind."""
    worte = woerter(frage)
    if not bereiche or not (worte or auswahl):
        return []
    ids = [a.id for a in bereiche]
    q = (Kommentar.query.filter(Kommentar.austausch_id.in_(ids))
         .options(selectinload(Kommentar.anhaenge), selectinload(Kommentar.schlagworte)))
    q = schlagworte.eingrenzen(q, Kommentar, auswahl)
    kommentare = {}
    for k in q.order_by(Kommentar.erstellt_am.desc(), Kommentar.id.desc()):
        kommentare.setdefault(k.austausch_id, []).append(k)
    aufgaben = {}
    if worte and not auswahl:
        for x in Aufgabe.query.filter(Aufgabe.austausch_id.in_(ids)).order_by(Aufgabe.erstellt_am.desc()):
            aufgaben.setdefault(x.austausch_id, []).append(x)

    ergebnis = []
    for a in bereiche:
        k_treffer = [k for k in kommentare.get(a.id, []) if not worte or passt(
            worte, [k.text], [d.originalname or d.dateiname for d in k.anhaenge], umfeld=a.titel)]
        a_treffer = [x for x in aufgaben.get(a.id, []) if a.aufgaben_aktiv
                     and passt(worte, [x.titel, x.beschreibung], umfeld=a.titel)]
        titel = bool(worte) and not auswahl and passt(worte, [a.titel, a.themenueberblick])
        if k_treffer or a_treffer or titel:
            ergebnis.append({'a': a, 'titel_treffer': titel, 'aufgaben': a_treffer, 'kommentare': k_treffer})
    return ergebnis


def anzahl(ergebnis):
    return sum(len(x['kommentare']) + len(x['aufgaben']) + bool(x['titel_treffer']) for x in ergebnis)
