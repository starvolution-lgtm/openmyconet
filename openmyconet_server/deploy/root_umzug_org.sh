#!/bin/bash
# ---------------------------------------------------------------------------
# root_umzug_org.sh -- openmyconet.org auf unserem Webserver, Phase 2b (als root).
#
#   bash .../root_umzug_org.sh probe        # aendert nichts: Zertifikat + Konfiguration in einem
#                                           # zweiten nginx auf 127.0.0.1:18080/18443 pruefen
#   bash .../root_umzug_org.sh einrichten   # erst nach Freigabe F2: .org -> www.openmyconet.de (302)
#   bash .../root_umzug_org.sh zertifikat   # nach der DNS-Umstellung: Zertifikat mit Selbsterneuerung
#   bash .../root_umzug_org.sh zurueck      # .org wieder aus nginx nehmen (DNS vorher im KAS zurueck!)
#
# Erwartet im selben Ordner: nginx_org_weiterleitung.conf
# Fasst die Dateien von openmyconet.de, api und staging nie an.
# ---------------------------------------------------------------------------
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Bitte als root ausfuehren (su - root)."; exit 1; }

HIER="$(cd "$(dirname "$0")" && pwd)"
QUELLE="$HIER/nginx_org_weiterleitung.conf"
ZIEL=/etc/nginx/sites-enabled/openmyconet.org
BAKDIR=/root/nginx-baks
CERT=/etc/letsencrypt/live/openmyconet.org
NAMEN="openmyconet.org www.openmyconet.org api.openmyconet.org"
SERVER_IP=77.42.64.162
FEHLER=0

melde() { if [ "$2" = "$3" ]; then echo "  ok      $1"; else echo "  FEHLER  $1: erwartet '$3', bekommen '$2'"; FEHLER=1; fi; }

zertifikat_pruefen() {
    echo "Zertifikat:"
    [ -f "$CERT/fullchain.pem" ] || { echo "  FEHLER  $CERT/fullchain.pem fehlt"; exit 1; }
    openssl x509 -in "$CERT/fullchain.pem" -noout -enddate | sed 's/^/  /'
    openssl x509 -in "$CERT/fullchain.pem" -noout -checkend 1209600 >/dev/null \
        && echo "  ok      noch mindestens 14 Tage gueltig" || { echo "  FEHLER  laeuft in 14 Tagen ab"; FEHLER=1; }
    melde "Schluessel passt" "$(openssl pkey -in "$CERT/privkey.pem" -pubout 2>/dev/null | sha256sum)" \
                             "$(openssl x509 -in "$CERT/fullchain.pem" -noout -pubkey | sha256sum)"
}

# hole <ausgabe> <host> <port> <pfad>  -- immer gegen 127.0.0.1, mit echter Zertifikatspruefung
hole() {
    local schema=https; [ "$3" = 80 ] || [ "$3" = 18080 ] && schema=http
    curl -s -o /dev/null -m 10 --path-as-is --resolve "$2:$3:127.0.0.1" -w "$1" "$schema://$2:$3$4" || true
}

antworten_pruefen() {   # <http-port> <https-port>
    local n p
    echo "Antworten (http $1, https $2):"
    for n in $NAMEN; do
        for p in "$1" "$2"; do
            melde "$n:$p Unterseite" "$(hole '%{http_code} %{redirect_url}' "$n" "$p" '/medien?lang=fr')" \
                  "302 https://www.openmyconet.de/medien?lang=fr"
            for pfad in /admin /admin/ /ADMIN/news //admin /%61dmin /x/../admin /mcc /login /login/2fa /logout; do
                [ "$(hole '%{http_code}' "$n" "$p" "$pfad")" = 404 ] \
                    || { echo "  FEHLER  $n:$p$pfad ist nicht gesperrt"; FEHLER=1; }
            done
        done
    done
    echo "  geprueft: 10 Admin-Schreibweisen je Adresse"
    melde "Mitglieder-Login ist nicht gesperrt" "$(hole '%{http_code}' www.openmyconet.org "$2" /dashboard/login)" 302
    melde "nicht zwischenspeichern" "$(curl -s -o /dev/null -D - -m 10 --resolve "www.openmyconet.org:$2:127.0.0.1" \
          "https://www.openmyconet.org:$2/" | tr -d '\r' | grep -i '^cache-control:' | tr 'A-Z' 'a-z')" "cache-control: no-store"
}

bestand_pruefen() {
    echo "Bestehende Adressen:"
    melde "www.openmyconet.de" "$(hole '%{http_code}' www.openmyconet.de 443 /)" 200
    melde "openmyconet.de" "$(hole '%{http_code}' openmyconet.de 443 /)" 301
    melde "api.openmyconet.de" "$(hole '%{http_code}' api.openmyconet.de 443 /)" 200
    melde "Admin ohne Zertifikat gesperrt" "$(hole '%{http_code}' api.openmyconet.de 443 /admin)" 403
    melde "staging mit Passwort" "$(hole '%{http_code}' staging.openmyconet.de 443 /)" 401
}

ergebnis() { echo; if [ "$FEHLER" = 0 ]; then echo "ERGEBNIS: alles in Ordnung ($1)"; else echo "ERGEBNIS: FEHLER ($1)"; exit 1; fi; }

case "${1:-}" in
probe)
    [ -f "$QUELLE" ] || { echo "ABBRUCH: $QUELLE fehlt."; exit 1; }
    zertifikat_pruefen
    T="$(mktemp -d /tmp/omn-org-probe.XXXXXX)"; chmod 755 "$T"
    beenden() { [ -f "$T/pid" ] && kill "$(cat "$T/pid")" 2>/dev/null; sleep 1; rm -rf "$T"; }
    trap beenden EXIT
    sed -e 's/listen 80;/listen 127.0.0.1:18080;/' -e 's/listen 443 ssl;/listen 127.0.0.1:18443 ssl;/' "$QUELLE" > "$T/site.conf"
    cat > "$T/nginx.conf" <<K
user www-data;
worker_processes 1;
pid $T/pid;
error_log $T/error.log;
events { worker_connections 64; }
http { access_log off; include $T/site.conf; }
K
    nginx -t -q -c "$T/nginx.conf"
    nginx -c "$T/nginx.conf"
    sleep 1
    antworten_pruefen 18080 18443
    bestand_pruefen
    ergebnis "Probe, am laufenden Webserver wurde nichts geaendert"
    ;;
einrichten)
    [ -f "$QUELLE" ] || { echo "ABBRUCH: $QUELLE fehlt."; exit 1; }
    zertifikat_pruefen; [ "$FEHLER" = 0 ] || ergebnis "nichts geaendert"
    nginx -t -q || { echo "ABBRUCH: nginx-Konfiguration ist schon vorher fehlerhaft."; exit 1; }
    mkdir -p "$BAKDIR"; STAMP=$(date +%Y%m%d-%H%M%S)
    tar czf "$BAKDIR/nginx-vor-org-$STAMP.tar.gz" -C /etc nginx
    echo "Sicherung: $BAKDIR/nginx-vor-org-$STAMP.tar.gz"
    [ -f "$ZIEL" ] && cp "$ZIEL" "$BAKDIR/openmyconet.org.bak-$STAMP"
    zuruecknehmen() {
        echo "FEHLER -- nehme die Aenderung zurueck."
        if [ -f "$BAKDIR/openmyconet.org.bak-$STAMP" ]; then cp "$BAKDIR/openmyconet.org.bak-$STAMP" "$ZIEL"; else rm -f "$ZIEL"; fi
        nginx -t -q && systemctl reload nginx
        exit 1
    }
    install -m 644 "$QUELLE" "$ZIEL"
    nginx -t -q || zuruecknehmen
    systemctl reload nginx || zuruecknehmen
    sleep 2
    antworten_pruefen 80 443
    bestand_pruefen
    [ "$FEHLER" = 0 ] || zuruecknehmen
    ergebnis "eingerichtet, wirkt fuer Besucher erst mit der DNS-Umstellung"
    ;;
zertifikat)
    [ -f "$ZIEL" ] || { echo "ABBRUCH: erst 'einrichten'."; exit 1; }
    for n in $NAMEN; do
        ip="$(getent ahostsv4 "$n" | awk '{print $1; exit}')"
        [ "$ip" = "$SERVER_IP" ] || { echo "ABBRUCH: $n zeigt auf ${ip:-nichts}, nicht auf $SERVER_IP. Spaeter noch einmal."; exit 1; }
    done
    WAHL=(--webroot -w /var/www/html --cert-name openmyconet.org --renew-with-new-domains
          -d openmyconet.org -d www.openmyconet.org -d api.openmyconet.org --non-interactive)
    certbot certonly --dry-run "${WAHL[@]}"
    certbot certonly --force-renewal --deploy-hook "systemctl reload nginx" "${WAHL[@]}"
    echo "Probe der automatischen Erneuerung aller Zertifikate:"
    certbot renew --dry-run
    zertifikat_pruefen
    antworten_pruefen 80 443
    bestand_pruefen
    ergebnis "Zertifikat erneuert sich ab jetzt selbst"
    ;;
zurueck)
    for n in $NAMEN; do
        ip="$(getent ahostsv4 "$n" | awk '{print $1; exit}')"
        [ "$ip" != "$SERVER_IP" ] || { echo "ABBRUCH: $n zeigt noch auf diesen Server. Erst DNS im KAS zuruecksetzen."; exit 1; }
    done
    [ -f "$ZIEL" ] || { echo "Nichts zu tun: $ZIEL gibt es nicht."; exit 0; }
    mkdir -p "$BAKDIR"; mv "$ZIEL" "$BAKDIR/openmyconet.org.entfernt-$(date +%Y%m%d-%H%M%S)"
    nginx -t -q && systemctl reload nginx
    bestand_pruefen
    ergebnis ".org ist aus dem Webserver entfernt"
    ;;
*)
    echo "Aufruf: bash $0 probe | einrichten | zertifikat | zurueck"; exit 1 ;;
esac
