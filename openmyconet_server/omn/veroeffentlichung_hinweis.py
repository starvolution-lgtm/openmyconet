"""veroeffentlichung_hinweis.py -- oeffentlicher Hinweis zu einem Veroeffentlichungsstand (Stufe B4b/EL4b, 12.12.2026).

Der Hinweis ist der einzige Freitext auf „Finanzen & Transparenz“ und koennte den Schutz vor Rueckrechnung umgehen
(„Dank der 250 € von ...“). Deshalb gelten fuer JEDE der fuenf Sprachfassungen, auch fuer von Hand bearbeitete (P7),
dieselben festen Sperren, ohne Ausnahme:
- keine Geldbetraege, keine Waehrungsangaben, keine Prozent- und keine Stundenangaben,
- ueberhaupt keine Zahl ausser Jahr, Datum und Standnummer,
- keine Namen aus Buchhaltung, Sporist-/Hyphist-Eintraegen und Eigenleistung, keine E-Mail-Adresse.
Der deutsche Text wird geprueft, BEVOR er an die Uebersetzungsschnittstelle geht (uebersetzen()).

GRENZEN (P7, auch in der Vorschau angezeigt): Erkannt werden nur Namen, die im System stehen, in aehnlicher
Schreibweise; Umschreibungen („unser Nachbar“), Spitznamen und frei formulierte Mengen („ein paar Hunderter“) erkennt
das System nicht sicher. Die Pruefung ersetzt das eigene Lesen der Vorschau nicht.
"""
import re
import unicodedata

from omn import veroeffentlichung as V
from omn.models import Buchung, ElPerson, Foerderer, Zahlungseingang

MAX_DE, MAX_UEBERSETZUNG = 300, 450
GRENZEN = ('Die automatische Prüfung erkennt nur Namen, die im System stehen, und Zahlen. Umschreibungen, Spitznamen und '
           'frei formulierte Mengen erkennt sie nicht sicher – bitte jede Sprachfassung selbst lesen.')

_MONATE = ('januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember|'
           'january|february|march|may|june|july|october|december|'
           'januari|februari|maart|mei|augustus|'
           'janvier|février|mars|avril|juin|juillet|août|septembre|octobre|novembre|décembre|'
           'enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre')
_JAHR = r'(?:19|20)\d{2}'
_ERLAUBT = re.compile(
    rf'(?<!\d){_JAHR}-\d{{2}}-\d{{2}}(?!\d)'                                   # 2027-06-30
    rf'|(?<!\d)\d{{1,2}}[./-]\d{{1,2}}[./-]{_JAHR}(?!\d)'                       # 30.06.2027
    rf'|(?<!\d)\d{{1,2}}(?:\.|er|st|nd|rd|th)?\s+(?:de\s+)?(?:{_MONATE})(?!\w)'  # 30. Juni / 30 de junio
    rf'|(?<!\w)(?:{_MONATE})\s+\d{{1,2}}(?:st|nd|rd|th)?(?!\d)'                 # June 30
    r'|(?<!\w)(?:stand|version|versie|état|etat|estado|versión|release|statement)\s+\d{1,3}(?!\d)'  # Stand 2
    rf'|(?<![\d.,]){_JAHR}(?![\d%]|[.,]\d)', re.IGNORECASE)
_WAEHRUNG = re.compile(r'[€$£¥]|(?<!\w)(?:eur|euros?|cents?|centimes?|céntimos?|usd|dollars?|dollar|dólares|chf|franken)'
                       r'(?!\w)', re.IGNORECASE)
_ZAHLWORT = (r'\w*(?:hundert|tausend|zig|dreißig|hundred|thousand|twenty|thirty|fifty|honderd|duizend|tig|cent|mille|'
             r'vingt|trente|quarante|cinquante|soixante|cien|cientos|cientas|mil|veinte|treinta|cuarenta|cincuenta)\w*|'
             r'zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf|two|three|four|five|six|seven|eight|nine|ten|'
             r'twee|drie|vijf|zes|zeven|negen|tien|deux|trois|quatre|cinq|sept|huit|neuf|dix|dos|tres|cuatro|cinco|seis|'
             r'siete|ocho|nueve|diez')
_STUNDEN = r'(?:h|std|stunden?|minuten?|hours?|minutes?|uur|uren|minuut|minuten|heures?|horas?|minutos?)'
_STUNDEN_WORT = re.compile(rf'(?<!\w)(?:{_ZAHLWORT})\s+(?:\w+\s+)?(?:{_STUNDEN})(?!\w)', re.IGNORECASE)
_JAHR_MENGE = re.compile(rf'\d\s*(?:{_STUNDEN}|%|prozent|percent|procent|pour\s+cent|por\s+ciento)(?!\w)', re.IGNORECASE)
_UMLAUTE = str.maketrans({'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'ß': 'ss'})


def _woerter(text):
    t = (text or '').casefold().translate(_UMLAUTE)
    t = ''.join(c for c in unicodedata.normalize('NFKD', t) if not unicodedata.combining(c))
    return re.findall(r'[a-z0-9]+', t)


def _kern(name):
    """Namensteile ohne Rechtsform am Ende; wie V.name_normal, aber als Wortliste."""
    w = _woerter(name)
    while len(w) > 1 and (w[-1] in V._RECHTSFORMEN or (len(w) > 2 and ''.join(w[-2:]) in V._RECHTSFORMEN)):
        w = w[:-2] if len(w) > 2 and ''.join(w[-2:]) in V._RECHTSFORMEN else w[:-1]
    return w, len(w) < len(_woerter(name))


def bekannte_namen(rt):
    """[(anzeige, wortliste)] aller Namen aus Buchhaltung, Eintraegen und Eigenleistung. Bei Personennamen (ohne
    Rechtsform, mehrteilig) zaehlt auch der Nachname allein. Der Rechtstraeger selbst ist kein Dritter."""
    roh = [n for (n,) in Buchung.query.filter_by(rechtstraeger_id=rt.id).with_entities(Buchung.gegenpartei).distinct()]
    roh += [n for (n,) in Zahlungseingang.query.with_entities(Zahlungseingang.zahler).distinct()]
    for firma, person in Foerderer.query.with_entities(Foerderer.firma, Foerderer.ansprechpartner):
        roh += [firma, person]
    roh += [n for (n,) in ElPerson.query.filter_by(rechtstraeger_id=rt.id, art='extern').with_entities(ElPerson.name)]
    eigen = {''.join(_kern(rt.name)[0])} | {
        ''.join(_kern(n)[0]) for (n,) in ElPerson.query.filter_by(rechtstraeger_id=rt.id, art='intern')
        .with_entities(ElPerson.name)} | {'openmyconet'}
    erg = {}
    for name in roh:
        kern, rechtsform = _kern(name)
        if not kern or len(''.join(kern)) < 3 or ''.join(kern) in eigen:
            continue
        erg[tuple(kern)] = name
        if len(kern) > 1 and not rechtsform and len(kern[-1]) >= 4:
            erg.setdefault((kern[-1],), name)
    return sorted(((n, list(k)) for k, n in erg.items()), key=lambda x: (-len(x[1]), x[1]))


def _enthaelt(woerter, teil):
    # zusammengeschrieben vergleichen: „Alpha-Werk“ = „Alpha Werk“ = „Alphawerk“; nur an Wortgrenzen
    ziel = ''.join(teil)
    for i in range(len(woerter)):
        stueck = ''
        for w in woerter[i:]:
            stueck += w
            if stueck == ziel or (len(ziel) >= 4 and stueck == ziel + 's'):          # Genitiv „Müllers“
                return True
            if len(stueck) > len(ziel):
                break
    return False


def text_maengel(text, sprache, namen):
    """Alle Gruende, warum diese Sprachfassung nicht veroeffentlicht werden darf. []= in Ordnung."""
    s = sprache.upper()
    text = text.strip()
    maengel = []
    grenze = MAX_DE if sprache == 'de' else MAX_UEBERSETZUNG
    if len(text) > grenze:
        maengel.append(f'Hinweis {s}: höchstens {grenze} Zeichen.')
    if any(unicodedata.category(c) in ('Cf', 'Cc') and c not in '\n\r\t' for c in text):
        maengel.append(f'Hinweis {s}: unsichtbare Steuerzeichen sind nicht erlaubt.')
    norm = unicodedata.normalize('NFKC', text)
    if _WAEHRUNG.search(norm):
        maengel.append(f'Hinweis {s}: keine Geldbeträge oder Währungsangaben.')
    if _STUNDEN_WORT.search(norm) or _JAHR_MENGE.search(norm):
        maengel.append(f'Hinweis {s}: keine Stunden- oder Prozentangaben.')
    if any(c.isnumeric() for c in _ERLAUBT.sub(' ', norm)):
        maengel.append(f'Hinweis {s}: Zahlen nur als Jahr, Datum oder Standnummer.')
    if '@' in norm:
        maengel.append(f'Hinweis {s}: keine E-Mail-Adressen.')
    woerter = _woerter(norm)
    for name, teil in namen:
        if _enthaelt(woerter, teil):
            maengel.append(f'Hinweis {s}: enthält einen Namen aus Buchhaltung, Einträgen oder Eigenleistung („{name}“).')
    return maengel


def bereinigt(texte):
    """{sprache: text} nur mit nicht leeren Fassungen, Leerraum vereinheitlicht. None = kein Hinweis."""
    erg = {s: ' '.join((texte or {}).get(s, '').split()) for s in V.SPRACHEN if (texte or {}).get(s, '').strip()}
    return erg or None


def pruefen(rt, texte):
    """Alle Maengel ueber alle fuenf Sprachfassungen (P7). Kein Hinweis = in Ordnung, ein Hinweis nur vollstaendig."""
    texte = bereinigt(texte)
    if texte is None:
        return []
    fehlt = [s for s in V.SPRACHEN if s not in texte]
    maengel = [f'Öffentlicher Hinweis: Fassung in {", ".join(fehlt)} fehlt.'] if fehlt else []
    namen = bekannte_namen(rt)
    for s in V.SPRACHEN:
        if s in texte:
            maengel += text_maengel(texte[s], s, namen)
    return maengel


def uebersetzen(rt, text_de):
    """Uebersetzungsvorschlaege {sprache: text}. Der deutsche Text wird VORHER geprueft (P7): erst danach darf er das
    System verlassen. Wirft VeroeffentlichungFehler."""
    from omn import uebersetzung
    text_de = ' '.join((text_de or '').split())
    if not text_de:
        raise V.VeroeffentlichungFehler('Bitte zuerst den deutschen Hinweis eintragen.')
    maengel = text_maengel(text_de, 'de', bekannte_namen(rt))
    if maengel:
        raise V.VeroeffentlichungFehler('Nicht übersetzt: ' + ' '.join(maengel))
    if not uebersetzung.aktiv():
        raise V.VeroeffentlichungFehler('Die automatische Übersetzung ist abgeschaltet – bitte selbst eintragen.')
    erg = {'de': text_de}
    for s in V.SPRACHEN[1:]:
        try:
            erg[s] = ' '.join(uebersetzung.uebersetze(text_de, 'de', s).split())
        except uebersetzung.UebersetzungFehler as f:
            raise V.VeroeffentlichungFehler(f'Übersetzung nach {s} nicht möglich: {f}') from f
    return erg
