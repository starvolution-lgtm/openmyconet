"""mappen_baum.py -- Mappen-Wurzel: gesalzener Hash-Baum (Merkle-Baum), Verfahren 1 (Stufe EL3c1, 07.12.2026).

NUR PYTHON-STANDARDBIBLIOTHEK, KEIN APP-IMPORT: Das Pruefprogramm der Nachweismappe (EL3c2, `pruefen.py`) enthaelt
genau diese Funktionen. Aenderungen hier = neues Verfahren (VERFAHREN + 1), nie stillschweigend; alle bisherigen
Wurzeln muessen mit Verfahren 1 reproduzierbar bleiben (Auflage P5).

Verfahren 1 (verbindlich, so auch in der Pruefanleitung):
- Kanonische Serialisierung: JSON mit sortierten Schluesseln, Trenner ',' und ':' ohne Leerzeichen, Nicht-ASCII-
  Zeichen unveraendert als UTF-8 (ensure_ascii=False), keine Unicode-Normalisierung. Nur Zeichenketten, ganze
  Zahlen, Wahrheitswerte, null, Listen und Objekte -- keine Kommazahlen.
- Blattinhalt: {"v": 1, "art": <Art>, "schluessel": <fachlicher Schluessel>, "inhalt": {...}}.
- Blatt  = SHA-256( 0x00 ‖ Salz (32 Byte) ‖ UTF-8(kanonisch(Blattinhalt)) ).
- Knoten = SHA-256( 0x01 ‖ links (32 Byte) ‖ rechts (32 Byte) ).
- Baum ueber die Blaetter in Positionsreihenfolge 0, 1, 2, ... nach RFC 6962 Abschnitt 2.1 (Certificate
  Transparency): n = 0 -> SHA-256 der leeren Bytefolge; n = 1 -> das Blatt selbst; n > 1 -> k = groesste Zweierpotenz
  kleiner n, Wurzel = Knoten(Baum(0..k-1), Baum(k..n-1)). Ungerade Blattzahlen: KEIN Verdoppeln eines Blatts -- der
  rechte Teilbaum ist einfach kleiner.
- Nachweis (Pfad) fuer Blatt m in einem Baum mit n Blaettern nach RFC 6962 2.1.1, Pruefung nach RFC 9162 2.1.3.2.
- Alle Werte als Kleinbuchstaben-Hex (64 Zeichen).
"""
import hashlib
import json

VERFAHREN = 1


def kanonisch(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def blatt_bytes(art, schluessel, inhalt):
    return kanonisch({'v': VERFAHREN, 'art': art, 'schluessel': schluessel, 'inhalt': inhalt}).encode('utf-8')


def blatt(salz_hex, art, schluessel, inhalt):
    """Blatt-Pruefsumme (hex). salz_hex = 64 Hex-Zeichen (32 Byte)."""
    salz = bytes.fromhex(salz_hex)
    if len(salz) != 32:
        raise ValueError('Salz muss 32 Byte lang sein.')
    return hashlib.sha256(b'\x00' + salz + blatt_bytes(art, schluessel, inhalt)).hexdigest()


def knoten(links_hex, rechts_hex):
    return hashlib.sha256(b'\x01' + bytes.fromhex(links_hex) + bytes.fromhex(rechts_hex)).hexdigest()


def _k(n):
    """Groesste Zweierpotenz echt kleiner n (n >= 2)."""
    k = 1
    while k * 2 < n:
        k *= 2
    return k


def wurzel(blaetter, memo=None):
    """Wurzel (hex) ueber die Liste der Blatt-Pruefsummen (hex) in Positionsreihenfolge. memo (dict, optional) merkt
    sich volle Teilbaeume (Groesse = Zweierpotenz) -- nur fuer Praefixe DERSELBEN Blattliste wiederverwenden (viele
    Anker: jeder Anker ist ein Praefix)."""
    n = len(blaetter)
    if n == 0:
        return hashlib.sha256(b'').hexdigest()
    return _wurzel(blaetter, 0, n, memo)


def _wurzel(b, von, bis, memo=None):
    n = bis - von
    if n == 1:
        return b[von]
    voll = memo is not None and n & (n - 1) == 0
    if voll and (von, bis) in memo:
        return memo[(von, bis)]
    k = _k(n)
    r = knoten(_wurzel(b, von, von + k, memo), _wurzel(b, von + k, bis, memo))
    if voll:
        memo[(von, bis)] = r
    return r


def pfad(blaetter, m):
    """Geschwister-Knoten (hex) von Blatt m bis zur Wurzel, unten zuerst (RFC 6962 PATH(m, D[n]))."""
    n = len(blaetter)
    if not 0 <= m < n:
        raise ValueError('Position ausserhalb des Baums.')
    von, bis = 0, n
    stapel = []
    while bis - von > 1:
        k = _k(bis - von)
        if m < von + k:
            stapel.append(_wurzel(blaetter, von + k, bis))
            bis = von + k
        else:
            stapel.append(_wurzel(blaetter, von, von + k))
            von = von + k
    return list(reversed(stapel))


def wurzel_aus_pfad(blatt_hex, m, n, pfad_hex):
    """Wurzel, die sich aus Blatt m (von n) und seinem Pfad ergibt (RFC 9162 2.1.3.2); None, wenn der Pfad nicht zur
    Baumgroesse passt."""
    if not 0 <= m < n:
        return None
    fn, sn, r = m, n - 1, blatt_hex
    for p in pfad_hex:
        if sn == 0:
            return None
        if fn % 2 == 1 or fn == sn:
            r = knoten(p, r)
            if fn % 2 == 0:
                while fn % 2 == 0 and fn != 0:
                    fn >>= 1
                    sn >>= 1
        else:
            r = knoten(r, p)
        fn >>= 1
        sn >>= 1
    return r if sn == 0 else None


def pfad_pruefen(blatt_hex, m, n, pfad_hex, wurzel_hex):
    return wurzel_aus_pfad(blatt_hex, m, n, pfad_hex) == wurzel_hex
