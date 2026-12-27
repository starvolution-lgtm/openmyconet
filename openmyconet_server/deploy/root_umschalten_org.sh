#!/bin/bash
# ---------------------------------------------------------------------------
# root_umschalten_org.sh -- Hauptadresse von www.openmyconet.de auf www.openmyconet.org (als root).
#
#   bash .../root_umschalten_org.sh probe        # aendert nichts: neue Konfiguration in einem zweiten
#                                                # nginx auf 127.0.0.1:18080/18443 pruefen
#   bash .../root_umschalten_org.sh umschalten   # erst nach Freigabe F3; geht bei Fehlern selbst zurueck
#   bash .../root_umschalten_org.sh zurueck      # Rueckweg im 302-Betrieb: .de ist wieder Hauptadresse
#
# NACH der dauerhaften 301 (F4) gilt dieser Rueckweg NICHT mehr (Plan Abschnitt 6.3).
# Erwartet im selben Ordner: nginx_org_haupt.conf  nginx_de_umgezogen.conf  nginx_org_weiterleitung.conf
# Fasst api.openmyconet.de, staging und die Datenbank nie an (nur eine frische DB-Sicherung vorher).
# ---------------------------------------------------------------------------
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Bitte als root ausfuehren (su - root)."; exit 1; }

HIER="$(cd "$(dirname "$0")" && pwd)"
SITE_DE=/etc/nginx/sites-enabled/openmyconet.de
SITE_ORG=/etc/nginx/sites-enabled/openmyconet.org
BAKDIR=/root/nginx-baks
ALT_DE=$BAKDIR/openmyconet.de.vor-umschalten
APP=/home/omn/app
SCHALTER=OMN_HAUPTDOMAIN=openmyconet.org
FEHLER=0

for d in nginx_org_haupt.conf nginx_de_umgezogen.conf nginx_org_weiterleitung.conf; do
    [ -f "$HIER/$d" ] || { echo "ABBRUCH: $HIER/$d fehlt."; exit 1; }
done

als_omn() { runuser -u omn -- env HOME=/home/omn XDG_RUNTIME_DIR=/run/user/"$(id -u omn)" "$@"; }
norm() { sed -e 's/[[:space:]]*#.*$//' -e 's/^[[:space:]]*//' "$1" | grep -v '^$' || true; }
melde() { if [ "$2" = "$3" ]; then echo "  ok      $1"; else echo "  FEHLER  $1: erwartet '$3', bekommen '$2'"; FEHLER=1; fi; }

# hole <ausgabe> <host> <port> <pfad> [curl-optionen]  -- gegen 127.0.0.1, mit echter Zertifikatspruefung
hole() {
    local aus=$1 h=$2 p=$3 pfad=$4 schema=https; shift 4
    if [ "$p" = 80 ] || [ "$p" = 18080 ]; then schema=http; fi
    curl -s -o /dev/null -m 20 --path-as-is --resolve "$h:$p:127.0.0.1" -w "$aus" "$@" "$schema://$h:$p$pfad" || true
}
inhalt() { curl -s -m 20 --resolve "$1:$2:127.0.0.1" "https://$1:$2$3" || true; }
kopf() { curl -s -o /dev/null -D - -m 20 --resolve "$1:$2:127.0.0.1" "https://$1:$2$3" | tr -d '\r' | grep -i "^$4:" | sed 's/^[^:]*: *//' || true; }
canonical() { inhalt "$1" "$2" / | grep -oE 'rel="canonical" href="[^"]+"' | head -1 | sed 's/.*href="//; s/"$//'; }

umgezogen_pruefen() {   # <http-port> <https-port> <erwarteter Canonical>
    local h=$1 s=$2 n p pfad ORG=www.openmyconet.org DE=www.openmyconet.de
    echo ".org liefert die Website:"
    for pfad in / /startseite /medien.html /datenschutz.html /dashboard/login /sitemap.xml /robots.txt /sw.js /landing/landing.css; do
        melde "$ORG$pfad" "$(hole '%{http_code}' $ORG "$s" $pfad)" 200
    done
    melde "API unter .org" "$(hole '%{http_code}' $ORG "$s" /api/v1/status)" 200
    melde "Canonical" "$(canonical $ORG "$s")" "$3"
    melde "openmyconet.org -> www" "$(hole '%{http_code} %{redirect_url}' openmyconet.org "$s" '/themen?lang=fr')" "302 https://$ORG/themen?lang=fr"
    melde "http -> https" "$(hole '%{http_code} %{redirect_url}' $ORG "$h" '/themen?lang=fr')" "302 https://$ORG/themen?lang=fr"
    for n in openmyconet.org $ORG api.openmyconet.org; do for p in "$h" "$s"; do
        for pfad in /admin /admin/ /ADMIN/news //admin /%61dmin /x/../admin /admin/a.css /mcc /mcc/a.js /login /login/2fa /logout; do
            [ "$(hole '%{http_code}' "$n" "$p" "$pfad")" = 404 ] || { echo "  FEHLER  $n:$p$pfad ist nicht gesperrt"; FEHLER=1; }
        done
    done; done
    echo "  geprueft: 12 Admin-Schreibweisen je .org-Adresse"

    echo ".de leitet weiter, mit Ausnahmen:"
    for n in openmyconet.de $DE; do
        melde "$n Unterseite" "$(hole '%{http_code} %{redirect_url}' "$n" "$s" '/news/x?lang=es&a=1')" "302 https://$ORG/news/x?lang=es&a=1"
        melde "$n nicht zwischenspeichern" "$(kopf "$n" "$s" / cache-control)" no-store
    done
    melde "HEAD leitet auch weiter" "$(hole '%{http_code}' $DE "$s" / -I)" 302
    melde "API bleibt auf .de" "$(hole '%{http_code}' $DE "$s" /api/v1/status)" 200
    for pfad in /admin /mcc /login /logout; do
        case "$(hole '%{http_code} %{redirect_url}' $DE "$s" $pfad)" in
            *openmyconet.org*) echo "  FEHLER  $DE$pfad leitet auf .org"; FEHLER=1 ;;
        esac
    done
    echo "  geprueft: Admin-Pfade auf .de gehen nicht nach .org"
    # leeres POST auf eine Adresse, die es nicht gibt: darf keine Weiterleitung ausloesen und speichert nichts
    melde "abgesendetes Formular bleibt auf .de" "$(hole '%{http_code}' $DE "$s" /gibt-es-nicht -X POST -d '')" 405
    if inhalt $DE "$s" /sw.js | grep -q 'registration.unregister'; then echo "  ok      Offline-Speicher von .de raeumt sich auf"
    else echo "  FEHLER  /sw.js auf .de ist nicht die Aufraeum-Version"; FEHLER=1; fi
}

bestand_pruefen() {
    echo "Unveraendert:"
    melde "api.openmyconet.de API" "$(hole '%{http_code}' api.openmyconet.de 443 /api/v1/status)" 200
    melde "Admin ohne Zertifikat gesperrt" "$(hole '%{http_code}' api.openmyconet.de 443 /admin)" 403
    melde "Admin-Login" "$(hole '%{http_code}' api.openmyconet.de 443 /login)" 200
    melde "staging mit Passwort" "$(hole '%{http_code}' staging.openmyconet.de 443 /)" 401
}

de_direkt_pruefen() {
    echo ".de ist Hauptadresse:"
    melde "www.openmyconet.de" "$(hole '%{http_code}' www.openmyconet.de 443 /)" 200
    melde "Canonical" "$(canonical www.openmyconet.de 443)" "https://www.openmyconet.de/"
    melde "openmyconet.de -> www" "$(hole '%{http_code} %{redirect_url}' openmyconet.de 443 /)" "301 https://www.openmyconet.de/"
}

app_neu_starten() {
    als_omn systemctl --user restart omn
    for _ in $(seq 1 30); do
        [ "$(curl -s -o /dev/null -m 5 -w '%{http_code}' -H 'Host: api.openmyconet.de' -H 'X-Forwarded-Proto: https' http://127.0.0.1:5000/api/v1/status)" = 200 ] && return 0
        sleep 1
    done
    echo "  FEHLER  App antwortet nach dem Neustart nicht"; FEHLER=1
}

schalter_an()  { als_omn sed -i '/^OMN_HAUPTDOMAIN=/d' $APP/.env; als_omn sh -c "echo $SCHALTER >> $APP/.env"; app_neu_starten; }
schalter_aus() { als_omn sed -i '/^OMN_HAUPTDOMAIN=/d' $APP/.env; app_neu_starten; }

zurueck() {   # Reihenfolge wie im Plan 6.2: erst .de frei, dann App, zuletzt .org -> .de
    trap - ERR; set +e
    echo; echo "Rueckweg: .de wird wieder Hauptadresse."
    FEHLER=0
    cp "$ALT_DE" "$SITE_DE"; nginx -t -q && systemctl reload nginx || FEHLER=1
    schalter_aus
    sleep 2
    de_direkt_pruefen
    install -m 644 "$HIER/nginx_org_weiterleitung.conf" "$SITE_ORG"; nginx -t -q && systemctl reload nginx || FEHLER=1
    sleep 2
    melde "www.openmyconet.org -> .de" "$(hole '%{http_code} %{redirect_url}' www.openmyconet.org 443 /)" "302 https://www.openmyconet.de/"
    bestand_pruefen
}

ergebnis() { echo; if [ "$FEHLER" = 0 ]; then echo "ERGEBNIS: alles in Ordnung ($1)"; else echo "ERGEBNIS: FEHLER ($1)"; exit 1; fi; }

vorpruefung() {
    [ -f "$SITE_ORG" ] || { echo "ABBRUCH: $SITE_ORG fehlt (erst root_umzug_org.sh einrichten)."; exit 1; }
    grep -v '#umzug' "$HIER/nginx_de_umgezogen.conf" > "$1"
    if ! diff <(norm "$1") <(norm "$SITE_DE") >/dev/null; then
        echo "ABBRUCH: $SITE_DE sieht anders aus als erwartet:"; diff <(norm "$1") <(norm "$SITE_DE") || true; exit 1
    fi
    if grep -q '^OMN_HAUPTDOMAIN=' $APP/.env; then echo "ABBRUCH: OMN_HAUPTDOMAIN steht schon in der .env."; exit 1; fi
    nginx -t -q || { echo "ABBRUCH: nginx-Konfiguration ist schon vorher fehlerhaft."; exit 1; }
    echo "Vorpruefung ok."
}

T="$(mktemp -d /tmp/omn-org-probe.XXXXXX)"; chmod 755 "$T"
aufraeumen() { [ -f "$T/pid" ] && { kill "$(cat "$T/pid")" 2>/dev/null; sleep 1; }; rm -rf "$T"; }
trap aufraeumen EXIT

case "${1:-}" in
probe)
    vorpruefung "$T/alt.conf"
    for d in nginx_org_haupt.conf nginx_de_umgezogen.conf; do
        sed -e 's/listen 80;/listen 127.0.0.1:18080;/' -e 's/listen 443 ssl;/listen 127.0.0.1:18443 ssl;/' "$HIER/$d" > "$T/$d"
    done
    cat > "$T/nginx.conf" <<K
user www-data;
worker_processes 1;
pid $T/pid;
error_log $T/error.log;
events { worker_connections 64; }
http {
    include /etc/nginx/mime.types;
    default_type application/octet-stream;
    access_log off;
    include /etc/nginx/conf.d/omn_limits.conf;
    include $T/nginx_org_haupt.conf;
    include $T/nginx_de_umgezogen.conf;
}
K
    nginx -t -q -c "$T/nginx.conf"
    nginx -c "$T/nginx.conf"
    sleep 1
    # die App steht noch auf .de, darum hier noch der alte Canonical
    umgezogen_pruefen 18080 18443 "https://www.openmyconet.de/"
    bestand_pruefen
    de_direkt_pruefen
    ergebnis "Probe, an der laufenden Website wurde nichts geaendert"
    ;;
umschalten)
    vorpruefung "$T/alt.conf"
    for n in openmyconet.org www.openmyconet.org; do
        ip="$(getent ahostsv4 "$n" | awk '{print $1; exit}')"
        [ "$ip" = 77.42.64.162 ] || { echo "ABBRUCH: $n zeigt auf ${ip:-nichts}."; exit 1; }
    done
    echo "Datenbank sichern ..."
    als_omn sh -c "cd $APP && bash deploy/backup_db.sh" || { echo "ABBRUCH: DB-Sicherung fehlgeschlagen, nichts geaendert."; exit 1; }
    mkdir -p "$BAKDIR"; STAMP=$(date +%Y%m%d-%H%M%S)
    tar czf "$BAKDIR/nginx-vor-umschalten-$STAMP.tar.gz" -C /etc nginx
    cp "$SITE_DE" "$ALT_DE"
    echo "Sicherung: $BAKDIR/nginx-vor-umschalten-$STAMP.tar.gz"
    abbruch() { echo "FEHLER beim Umschalten."; zurueck; echo; echo "ERGEBNIS: FEHLER (nicht umgeschaltet, .de ist weiter Hauptadresse)"; exit 1; }
    trap abbruch ERR
    install -m 644 "$HIER/nginx_org_haupt.conf" "$SITE_ORG"
    nginx -t -q
    systemctl reload nginx
    schalter_an
    [ "$FEHLER" = 0 ] || abbruch
    install -m 644 "$HIER/nginx_de_umgezogen.conf" "$SITE_DE"
    nginx -t -q
    systemctl reload nginx
    trap - ERR
    sleep 2
    umgezogen_pruefen 80 443 "https://www.openmyconet.org/"
    bestand_pruefen
    [ "$FEHLER" = 0 ] || abbruch
    ergebnis "Hauptadresse ist jetzt www.openmyconet.org, Weiterleitung noch vorlaeufig"
    ;;
zurueck)
    [ -f "$ALT_DE" ] || { echo "ABBRUCH: $ALT_DE fehlt, es wurde noch nicht umgeschaltet."; exit 1; }
    if grep -qE 'return 301 https://www\.openmyconet\.org' "$SITE_DE"; then
        echo "ABBRUCH: .de leitet schon dauerhaft (301) weiter, dieser Rueckweg gilt nicht mehr."; exit 1
    fi
    zurueck
    ergebnis ".de ist wieder Hauptadresse"
    ;;
*)
    echo "Aufruf: bash $0 probe | umschalten | zurueck"; exit 1 ;;
esac
