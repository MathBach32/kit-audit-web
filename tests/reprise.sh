#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
#
# Test des blocages par l'hébergeur : le site témoin répond 429 « Ralentissez » sur commande
# (KIT_TEMOIN_REFUS, tests/serveur_temoin.py). Vérifie que :
#   1. un blocage qui se lève est rattrapé par la reprise automatique de bin/tout, qui ne refait que
#      la page manquante ;
#   2. une page bloquée est sautée, pas mesurée, et laissée « incomplète » ; l'audit ralentit et
#      retient son allure pour le site ; le diagnostic désigne le blocage ;
#   2b. une page seule en erreur (503) alors que le site répond est sautée sans ralentir l'audit, et le
#      diagnostic l'attribue à la page, pas au pare-feu ;
#   3. un site entièrement bloqué fait échouer les outils sans mesurer de page d'erreur ;
#   4. bin/tout --reprendre, une fois le blocage levé, ne refait que ce qui manque (pages nouvellement
#      trouvées par l'exploration comprises) et rend un audit complet, sans diagnostic ;
#   5. l'allure prudente espace bien les requêtes de l'exploration ;
#   6. des liens internes refusés en nombre (503 du pare-feu) laissent les liens incomplets, et la
#      reprise revérifie les pages concernées sans relire ces refus dans le cache de lychee ; une page
#      du sitemap supprimée (404) n'est pas prise pour une page refusée, et une page saine dont le
#      relevé a échoué reste à reprendre.
# Pauses écourtées (KIT_PAUSES_ACCES, KIT_PAUSES_MAX, KIT_PAUSE_REPRISE) : quelques minutes en tout.
#
# Usage : tests/reprise.sh [--garder]     Code de retour : 0 si conforme.
set -uo pipefail
RACINE="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
PYTHON="$RACINE/.venv/bin/python"; [ -x "$PYTHON" ] || PYTHON=python3
GARDER=0; [ "${1:-}" = --garder ] && GARDER=1
[ -z "${TMPDIR:-}" ] || [ "${#TMPDIR}" -le 60 ] || export TMPDIR=/tmp   # même garde que lib/commun.sh (socket de Chrome)
PORT="$("$PYTHON" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
T="$(mktemp -d "${TMPDIR:-/tmp}/kit-reprise.XXXXXX")"
URL="http://127.0.0.1:$PORT/"
: > "$T/refus.txt"
KIT_TEMOIN_REFUS="$T/refus.txt" KIT_TEMOIN_JOURNAL="$T/requetes.tsv" python3 "$RACINE/tests/serveur_temoin.py" "$PORT" > "$T/serveur.log" 2>&1 &
SERVEUR=$!
trap 'kill "$SERVEUR" 2> /dev/null' EXIT
for _ in $(seq 50); do curl -sf -o /dev/null "$URL" && break; sleep 0.2; done
export KIT_PAUSES_ACCES="1 1" KIT_PAUSES_MAX=0 KIT_PAUSE_REPRISE=0
code=0
ok() { echo "OK         $*"; }
ko() { echo "ÉCHEC      $*"; code=1; }
etat() { PYTHONPATH="$RACINE/lib" "$PYTHON" -c 'import json, sys
b = json.load(open(sys.argv[1] + "/bilan.json"))["outils"].get(sys.argv[2], {})
print(b.get("etat", "absent"), len(b.get("manquants", [])))' "$1" "$2"; }
echo "site témoin : $URL ; essais dans $T"

# 1. Blocage qui se lève : contact.html refusée trois fois, puis servie
echo "/contact.html 3" > "$T/refus.txt"
"$RACINE/bin/tout" "$URL" --seulement captures --allure normale --dossier "$T/a" > "$T/a.log" 2>&1
c=$?
[ "$c" -eq 0 ] && [ "$(etat "$T/a" captures)" = "reussi 0" ] && ok "blocage passager : captures complètes après la reprise automatique" \
  || ko "blocage passager : code $c, captures « $(etat "$T/a" captures) » (voir $T/a.log)"
grep -q "reprise automatique de ce qui manque (captures)" "$T/a.log" && ok "reprise automatique annoncée" || ko "reprise automatique absente ($T/a.log)"
[ "$(grep -c "OK  .* (déjà faite)" "$T/a.log")" -ge 4 ] && ok "reprise automatique : captures déjà faites gardées" || ko "reprise automatique : captures refaites ($T/a.log)"
[ ! -e "$T/a/diagnostic.md" ] && ok "pas de diagnostic pour un audit complet" || ko "diagnostic.md présent alors que l'audit est complet"

# 2. Page bloquée durablement : sautée, incomplète, diagnostic « blocage », allure ralentie et retenue
echo "/contact.html" > "$T/refus.txt"
"$RACINE/bin/tout" "$URL" --seulement seo,lighthouse,captures --allure normale --max 50 --sans-reprise --dossier "$T/b/2026-01-01" > "$T/b1.log" 2>&1
c=$?
[ "$c" -eq 1 ] && ok "page bloquée : bin/tout finit en code 1" || ko "page bloquée : code $c au lieu de 1"
for outil in seo lighthouse captures; do
  e="$(etat "$T/b/2026-01-01" "$outil")"
  case "$outil:$e" in seo:"incomplet 1"|lighthouse:"incomplet 2"|captures:"incomplet 2") ok "page bloquée : $outil $e" ;;
    *) ko "page bloquée : $outil « $e » (attendu incomplet, la seule page contact.html)" ;; esac
done
grep -q "ERR contact.html mobile : page refusée" "$T/b1.log" && [ ! -e "$T/b/2026-01-01/lighthouse/contact.html_mobile.json" ] \
  && ok "page bloquée : aucune mesure Lighthouse de la page de refus" || ko "page bloquée : mesure Lighthouse de contact.html présente"
grep -q "Blocage par le pare-feu" "$T/b/2026-01-01/diagnostic.md" 2> /dev/null && grep -q -- "--reprendre --dossier" "$T/b/2026-01-01/diagnostic.md" \
  && grep -q "nouvelle session Claude Code" "$T/b/2026-01-01/diagnostic.md" && ok "diagnostic : blocage désigné, commande de reprise et demande pour Claude Code" \
  || ko "diagnostic incomplet ou absent ($T/b/2026-01-01/diagnostic.md)"
grep -qx "lente\|prudente" <(cut -f1 "$T/b/allure.txt" 2> /dev/null) && ok "allure ralentie retenue pour le site ($(cut -f1 "$T/b/allure.txt"))" \
  || ko "allure du site non retenue ($T/b/allure.txt)"
grep -q "Relevés incomplets" "$T/b/2026-01-01/synthese/synthese.html" 2> /dev/null && ok "synthèse : relevés incomplets signalés" \
  || ko "synthèse : relevés incomplets non signalés"

# 2b. Page seule en maintenance (503) alors que l'accueil répond : sautée, sans ralentir le site
echo "/contact.html - 503" > "$T/refus.txt"
"$RACINE/bin/tout" "$URL" --seulement lighthouse --allure normale --sans-reprise --dossier "$T/c/2026-01-01" > "$T/c.log" 2>&1
e="$(etat "$T/c/2026-01-01" lighthouse)"
[ "$e" = "incomplet 2" ] && ok "page en erreur : lighthouse $e" || ko "page en erreur : lighthouse « $e » (attendu incomplet 2)"
[ "$(cut -f1 "$T/c/allure.txt" 2> /dev/null)" = normale ] && [ ! -e "$T/c/2026-01-01/.allure" ] \
  && ok "page en erreur : allure du site inchangée (normale)" || ko "page en erreur : allure ralentie ($(cut -f1 "$T/c/allure.txt" 2> /dev/null))"
grep -q "Pages en erreur alors que le reste du site répond" "$T/c/2026-01-01/diagnostic.md" 2> /dev/null \
  && ! grep -q "| lighthouse | .*Blocage par le pare-feu" "$T/c/2026-01-01/diagnostic.md" \
  && ok "page en erreur : diagnostic propre à la page, pas un blocage" || ko "page en erreur : cause mal désignée ($T/c/2026-01-01/diagnostic.md)"

# 3. Site entièrement bloqué : accessibilité et Unlighthouse en échec, sans mesure d'une page de refus
echo "*" > "$T/refus.txt"
"$RACINE/bin/tout" "$URL" --seulement accessibilite,unlighthouse --sans-reprise --dossier "$T/b/2026-01-01" > "$T/b2.log" 2>&1
for outil in accessibilite unlighthouse; do
  e="$(etat "$T/b/2026-01-01" "$outil")"
  [ "${e%% *}" = echec ] && ok "site bloqué : $outil en échec" || ko "site bloqué : $outil « $e » au lieu d'échec"
done

# 4. Reprise une fois le blocage levé : seulement ce qui manque, à l'allure prudente
: > "$T/refus.txt"
rm -f "$T/b/allure.txt" "$T/b/2026-01-01/.allure"    # pour mesurer le débit de l'allure prudente
debut="$(date +%s.%N)"
"$RACINE/bin/tout" "$URL" --reprendre --allure prudente --dossier "$T/b/2026-01-01" > "$T/b3.log" 2>&1
c=$?
[ "$c" -eq 0 ] && ok "reprise : bin/tout --reprendre finit en code 0" || ko "reprise : code $c (voir $T/b3.log)"
for outil in seo lighthouse captures accessibilite unlighthouse; do
  e="$(etat "$T/b/2026-01-01" "$outil")"
  [ "$e" = "reussi 0" ] && ok "reprise : $outil complet" || ko "reprise : $outil « $e »"
done
n="$(sed -n '/=== lighthouse/,/=== captures/p' "$T/b3.log" | grep -c '\] OK  ')"
[ "$n" -eq 2 ] && ok "reprise : Lighthouse n'a refait que les 2 mesures manquantes" || ko "reprise : Lighthouse a fait $n mesure(s) au lieu de 2"
grep -q "contact.html" "$T/b/2026-01-01/accessibilite/pages.txt" && ok "reprise : page retrouvée par l'exploration ajoutée à l'accessibilité" \
  || ko "reprise : contact.html absente des pages de l'accessibilité"
[ ! -e "$T/b/2026-01-01/diagnostic.md" ] && ok "reprise : diagnostic retiré, l'audit est complet" || ko "reprise : diagnostic.md encore présent"
m="$("$PYTHON" -c 'import json, sys; print(json.load(open(sys.argv[1]))["options"]["max"])' "$T/b/2026-01-01/manifeste.json" 2> /dev/null)"
[ "$m" = 50 ] && ok "reprise : --max de l'audit d'origine gardé (50)" || ko "reprise : --max perdu (« $m » au lieu de 50)"
grep -q "Relevés incomplets" "$T/b/2026-01-01/synthese/synthese.html" && ko "synthèse : relevés incomplets encore signalés après la reprise" \
  || ok "synthèse : plus de relevés incomplets après la reprise"

# 5. Débit : à l'allure prudente (délai de 1 s), l'exploration de la reprise espace ses requêtes
grep -Eq "'DOWNLOAD_DELAY': '?1(\.0)?'?[,}]" "$T/b/2026-01-01/seo/scrapy.log" && ok "débit : Scrapy réglé sur l'allure prudente" \
  || ko "débit : délai de l'allure prudente absent des réglages de Scrapy"
PYTHONPATH="$RACINE/lib" "$PYTHON" - "$T/requetes.tsv" "$debut" <<'PY' || code=1
import statistics, sys
heures = sorted(h for l in open(sys.argv[1]) if (h := float(l.split("\t")[0])) >= float(sys.argv[2]))[:20]
ecarts = [b - a for a, b in zip(heures, heures[1:])]
median = statistics.median(ecarts) if ecarts else 0
print(f"{'OK' if median >= 0.4 else 'ÉCHEC':<10} débit : écart médian de {median:.2f} s entre les {len(heures)} premières requêtes de la reprise")
sys.exit(0 if median >= 0.4 else 1)
PY

# 6. Liens : trois ressources internes refusées (503), puis reprise une fois le refus levé
printf '/logo.svg - 503\n/document.pdf - 503\n/defi.xml - 503\n' > "$T/refus.txt"
# faux lychee : relevé interrompu pour contact.html vérifiée seule, page pourtant saine (panne, délai)
cat > "$T/faux-lychee" <<FIN
#!/usr/bin/env bash
for a in "\$@"; do case "\$a" in */contact.html) echo "panne simulée" >&2; exit 1 ;; esac; done
exec "$(command -v lychee)" "\$@"
FIN
chmod +x "$T/faux-lychee"
KIT_LYCHEE="$T/faux-lychee" "$RACINE/bin/tout" "$URL" --seulement liens --allure normale --sans-reprise --dossier "$T/d/2026-01-01" > "$T/d1.log" 2>&1
e="$(etat "$T/d/2026-01-01" liens)"
[ "${e%% *}" = incomplet ] && ok "liens refusés : liens $e (pages à revérifier)" || ko "liens refusés : liens « $e » au lieu d'incomplet"
grep -q "supprimee.html" "$T/d/2026-01-01/liens/pages_non_verifiees.txt" 2> /dev/null \
  && ko "liens refusés : page 404 du sitemap prise pour une page refusée" || ok "liens refusés : page 404 du sitemap non reprise"
grep -qx "${URL}contact.html" "$T/d/2026-01-01/liens/pages_non_verifiees.txt" 2> /dev/null \
  && ok "liens refusés : page saine au relevé interrompu gardée à reprendre" \
  || ko "liens refusés : page saine au relevé interrompu absente de pages_non_verifiees.txt"
: > "$T/refus.txt"
"$RACINE/bin/tout" "$URL" --reprendre --dossier "$T/d/2026-01-01" > "$T/d2.log" 2>&1
c=$?
e="$(etat "$T/d/2026-01-01" liens)"
[ "$c" -eq 0 ] && [ "$e" = "reussi 0" ] && ok "liens refusés : reprise complète" || ko "liens refusés : reprise en code $c, liens « $e » (voir $T/d2.log)"
# refus levé : la reprise ne doit plus voir aucun 503 (un 503 relu dans le cache de lychee en serait un)
r="$(sed -n '/^=== reprise/,$p' "$T/d/2026-01-01/liens/journal.txt")"
grep -q "^=== page" <<< "$r" && ! grep -q "^\[503\]" <<< "$r" && ok "liens refusés : pages revérifiées à la reprise, aucun 503 relu" \
  || ko "liens refusés : reprise sans revérification ou 503 encore vus ($T/d/2026-01-01/liens/journal.txt)"
! grep -q "logo.svg.*503\|document.pdf.*503" "$T/d/2026-01-01/liens/a_verifier.csv" && ok "liens refusés : anciens refus remplacés par la revérification" \
  || ko "liens refusés : anciens 503 encore dans a_verifier.csv"

if [ "$code" -eq 0 ] && [ "$GARDER" = 0 ]; then rm -rf "$T"; else echo "essais conservés : $T"; fi
exit "$code"
