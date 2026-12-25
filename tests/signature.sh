#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
#
# Test de la signature de robot (lib/signature.py, bin/signature), sans navigateur : le site témoin refuse
# tout sauf l'accueil (429, comme le limiteur de robots de Shopify), à moins que la requête porte la bonne
# signature. Vérifie que :
#   1. bin/signature garde la signature d'un message reçu, droits 600, sans en afficher les valeurs ;
#   2. l'audit obtient alors toutes les pages : en-têtes, exploration, inventaire et liens sont signés ;
#   3. aucune valeur de la signature n'apparaît dans les résultats, les journaux ou les commandes de lychee et de curl ;
#   4. une signature refusée par le site arrête vite l'exploration et a sa propre cause dans le diagnostic ;
#   5. une signature expirée, ou enregistrée pour un autre nom d'hôte, n'est pas envoyée, et l'audit le dit ;
#   6. l'essai d'accès qui précède une mesure par le navigateur n'est pas signé, sauf demande (KIT_ACCES_SIGNE).
# Les valeurs, inventées, sont fabriquées à l'exécution. Les scénarios tournent en même temps, chacun avec son site
# témoin et son fichier de signatures : une minute environ.
#
# Usage : tests/signature.sh [--garder]     Code de retour : 0 si conforme.
set -uo pipefail
RACINE="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
PYTHON="$RACINE/.venv/bin/python"; [ -x "$PYTHON" ] || PYTHON=python3
GARDER=0; [ "${1:-}" = --garder ] && GARDER=1
[ -z "${TMPDIR:-}" ] || [ "${#TMPDIR}" -le 60 ] || export TMPDIR=/tmp   # même garde que lib/commun.sh
export PYTHONPATH="$RACINE/lib"
T="$(mktemp -d "${TMPDIR:-/tmp}/kit-signature.XXXXXX")"
echo "essais dans $T"
ok() { echo "OK         $*"; }
ko() { echo "ÉCHEC      $*"; }
resume() { "$PYTHON" -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get(sys.argv[2], ""))' "$A/seo/resume.json" "$1" 2> /dev/null; }

# preparer NOM : site témoin et signature propres au scénario. Définit D (dossier), A (audit), URL et HOTE ; la
# signature attendue par le site (D/attendue) est celle du message (D/message.txt), écrit comme par un client.
preparer() {
  D="$T/$1"; A="$D/audit/2026-01-01"; mkdir -p "$D"
  local port; port="$("$PYTHON" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
  HOTE="127.0.0.1:$port"; URL="http://$HOTE/"
  export KIT_AUDIT_SIGNATURES="$D/config/signatures.json"
  printf '/ 0\n/robots.txt 0\n/sitemap.xml 0\n*\n' > "$D/refus.txt"   # tout est refusé, sauf ces trois adresses
  "$PYTHON" - "$D" <<'PY'
import base64, os, sys, time
from pathlib import Path
d, valeur = Path(sys.argv[1]), f"sig1=:{base64.b64encode(os.urandom(64)).decode()}:"
nonce, debut = base64.b64encode(os.urandom(48)).decode(), int(time.time()) - 60
(d / "attendue").write_text(valeur, encoding="utf-8")
(d / "secrets.txt").write_text(f"{valeur}\n{nonce}\n", encoding="utf-8")
(d / "message.txt").write_text(f'''Bonjour,

Voici ce que la boutique affiche.

Signature :
{valeur}

Signature-Input :
sig1=("@authority" "signature-agent");keyid="cle-inventee";nonce="{nonce}";tag="web-bot-auth";created={debut};expires={debut + 30 * 86400}

Signature-Agent :
"https://plateforme.example"

Bonne journée,
''', encoding="utf-8")
PY
  KIT_TEMOIN_REFUS="$D/refus.txt" KIT_TEMOIN_SIGNATURE="$D/attendue" KIT_TEMOIN_JOURNAL="$D/requetes.tsv" KIT_TEMOIN_SIGNEES="$D/signees.tsv" \
    python3 "$RACINE/tests/serveur_temoin.py" "$port" > "$D/serveur.log" 2>&1 &
  SERVEUR=$!
  trap 'kill "$SERVEUR" 2> /dev/null' EXIT
  for _ in $(seq 50); do curl -sf -o /dev/null "$URL" && break; sleep 0.2; done
  "$RACINE/bin/signature" "$URL" - < "$D/message.txt" > "$D/enregistrer.log" 2>&1 || ko "bin/signature : $(tail -n 1 "$D/enregistrer.log")"
  : > "$D/signees.tsv"
}
auditer() { "$RACINE/bin/tout" "$URL" --seulement "$1" --allure normale --sans-reprise --dossier "$A" > "$D/tout.log" 2>&1; }

# Signature valable (1, 2, 3, 6)
valable() {
  preparer valable
  grep -q "enregistrée pour $HOTE, valable jusqu'au" "$D/enregistrer.log" && [ "$(stat -c %a "$KIT_AUDIT_SIGNATURES")" = 600 ] \
    && ok "bin/signature : message entier accepté, fichier en droits 600" || ko "bin/signature : $D/enregistrer.log"
  ! grep -qFf "$D/secrets.txt" "$D/enregistrer.log" && ok "bin/signature : aucune valeur affichée" || ko "bin/signature : valeur affichée"
  # faux lychee et faux curl : notent leur ligne de commande et leur environnement, puis lancent le vrai
  mkdir "$D/faux"
  local c; for c in lychee curl; do
    cat > "$D/faux/$c" <<FIN
#!/usr/bin/env bash
{ printf '%s\n' "\$@"; env; } >> "$D/$c-recu.txt"
exec "$(PATH="$HOME/.local/bin:$PATH" command -v "$c")" "\$@"
FIN
  done
  chmod +x "$D/faux/"*
  PATH="$D/faux:$PATH" KIT_LYCHEE="$D/faux/lychee" auditer entetes,seo,inventaire,liens
  grep -q "signature de robot jointe aux requêtes vers $HOTE (valable jusqu'au" "$D/tout.log" && ok "audit signé : annoncé au journal" \
    || ko "audit signé : non annoncé ($D/tout.log)"
  local bilan; bilan="$("$PYTHON" -c 'import json, sys; o = json.load(open(sys.argv[1]))["outils"]; print(*[o[n]["etat"] for n in ("entetes", "seo", "inventaire", "liens")])' "$A/bilan.json" 2> /dev/null)"
  [ "$bilan" = "reussi reussi reussi reussi" ] && [ "$(resume signature_robots_envoyee)" = True ] && [ -z "$(resume signature_robots_demandee)" ] \
    && ok "audit signé : $(resume pages_html) pages obtenues ; entetes, seo, inventaire et liens complets" || ko "audit signé : « $bilan » ($D/tout.log)"
  "$PYTHON" - "$D/signees.tsv" <<'PY'
import sys
lignes = [l.rstrip("\n").split("\t") for l in open(sys.argv[1], encoding="utf-8")]
autres = sorted({l[2] for l in lignes if l[3] != "valable"})
ok = len(lignes) > 60 and not autres
print(f"{'OK' if ok else 'ÉCHEC':<10} audit signé : {len(lignes)} requêtes, dont sans signature valable : {', '.join(autres[:5]) or 'aucune'}")
PY
  local trouve; trouve="$(grep -rlFf "$D/secrets.txt" "$D/audit" "$D/tout.log" "$D/lychee-recu.txt" "$D/curl-recu.txt" | head -n 5)"
  [ -z "$trouve" ] && grep -q "^/dev/fd/" "$D/lychee-recu.txt" && grep -qx "${URL}.env" "$D/curl-recu.txt" \
    && ok "aucune valeur de la signature dans les résultats, les journaux ni les commandes de lychee et de curl" \
    || ko "valeur de la signature retrouvée (${trouve:-aucun fichier}), configuration de lychee non passée par un tube, ou curl non observé"
  local non oui
  non="$("$PYTHON" -m kit acces "${URL}contact.html" | head -n 1)"; oui="$(KIT_ACCES_SIGNE=1 "$PYTHON" -m kit acces "${URL}contact.html")"
  [ "$non" = "code 429 : trop de requêtes" ] && [ "$oui" = ok ] && ok "essai d'accès : non signé, sauf pour bin/liens" || ko "essai d'accès : « $non », signé « $oui »"
  "$RACINE/bin/signature" --supprimer "$URL" > "$D/supprimer.log" 2>&1 && [ "$("$RACINE/bin/signature" --liste)" = "aucune signature de robot enregistrée" ] \
    && ok "bin/signature --supprimer et --liste" || ko "bin/signature --supprimer ($D/supprimer.log)"
}

# Signature refusée (4) : le site en attend une autre. Deux attentes au lieu de six, puis arrêt
refusee() {
  preparer refusee
  echo "sig1=:une-autre-valeur:" > "$D/attendue"
  auditer seo
  local attentes refus; attentes="$(grep -c "exploration suspendue" "$A/seo/scrapy.log")"; refus="$(grep -c "429$" "$D/requetes.tsv")"
  [ "$attentes" -eq 2 ] && [ "$refus" -le 16 ] && [ "$(resume exploration_arretee)" = True ] \
    && ok "signature refusée : exploration arrêtée après 2 attentes et $refus refus" || ko "signature refusée : $attentes attente(s), $refus refus ($D/tout.log)"
  grep -q "malgré la signature de robot envoyée" "$D/tout.log" && [ "$(resume signature_robots_refusee)" = True ] \
    && grep -q "^| seo | incomplet | .* | Signature de robot envoyée, mais refusée" "$A/diagnostic.md" \
    && ok "signature refusée : dite au journal, cause propre dans le diagnostic" || ko "signature refusée : journal ou diagnostic ($D/tout.log)"
  "$PYTHON" - "$A" <<'PY'
import html, sys
from pathlib import Path
from synthese import Synthese
s = Synthese(Path(sys.argv[1]))
s.referencement()
ok = "a refusé celle que l'audit lui a présentée" in html.unescape(str([contenu for _, contenu in s.sections])).replace("\\'", "'")
print(f"{'OK' if ok else 'ÉCHEC':<10} signature refusée : dite dans la synthèse")
PY
}

# Signature expirée, ou enregistrée pour un autre nom du même site (5) : ni envoyée, ni passée sous silence
pas_envoyee() {   # pas_envoyee NOM HOTE EXPIRE MOTIF
  "$PYTHON" - "$KIT_AUDIT_SIGNATURES" "$2" "$3" <<'PY'
import json, re, sys
f, hote, expire = sys.argv[1:4]
s = next(iter(json.load(open(f)).values()))
s["Signature-Input"] = re.sub(r"expires=\d+", f"expires={expire}", s["Signature-Input"])
json.dump({hote: s}, open(f, "w"))
PY
  KIT_SEO_REFUS_MAX=1 auditer seo
  [ -s "$D/signees.tsv" ] && ! grep -qv "aucune$" "$D/signees.tsv" && ok "signature $1 : pas envoyée" || ko "signature $1 : envoyée ($D/signees.tsv)"
  [ "$(grep -c "$4" "$D/tout.log")" -ge 2 ] && grep -q "$4" "$A/diagnostic.md" && grep -q "^| seo | incomplet | .* | Limiteur de robots du site" "$A/diagnostic.md" \
    && ok "signature $1 : raison au journal et dans le diagnostic" || ko "signature $1 : raison absente ($D/tout.log)"
}
expiree() { preparer expiree; pas_envoyee "expirée" "$HOTE" "$(($(date +%s) - 3600))" "la signature de robot de $HOTE a expiré le"; }
autre_nom() { preparer autre_nom; pas_envoyee "d'un autre nom d'hôte" "www.$HOTE" "$(($(date +%s) + 864000))" "vaut pour www.$HOTE, pas pour $HOTE"; }

SCENARIOS="valable refusee expiree autre_nom"
for s in $SCENARIOS; do ("$s") > "$T/$s.sortie" 2>&1 & done
wait
code=0
for s in $SCENARIOS; do
  cat "$T/$s.sortie"
  grep -q "^OK" "$T/$s.sortie" && ! grep -qv "^OK" "$T/$s.sortie" || code=1   # toute autre ligne est une anomalie
done
if [ "$code" -eq 0 ] && [ "$GARDER" = 0 ]; then rm -rf "$T"; else echo "essais conservés : $T"; fi
exit "$code"
