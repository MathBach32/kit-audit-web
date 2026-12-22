#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
#
# Test des blocages par l'hébergeur : le site témoin répond 429 « Ralentissez » sur commande
# (KIT_TEMOIN_REFUS, tests/serveur_temoin.py). Vérifie que :
#   1. un blocage qui se lève est rattrapé par la reprise automatique de bin/tout, qui ne refait que
#      la page manquante ;
#   2. une page bloquée est sautée, pas mesurée, et laissée « incomplète », sans arrêter l'exploration ;
#      l'audit ralentit et retient son allure pour le site ; le diagnostic désigne le blocage ;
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
#   7. l'exploration respecte Retry-After : elle suspend tout le temps demandé, sans rafale, et obtient
#      la page refusée ; une adresse « …/* » vaut l'accueil et bin/tout réécrit site.txt ;
#   8. une exploration reprise mais bloquée garde les pages obtenues par l'exploration précédente
#      (analyse, urls_html.txt), même après deux reprises bloquées ; hors reprise, elle fait foi ;
#   9. face à des refus persistants, l'exploration renonce et s'arrête au lieu d'enchaîner les refus ;
#  10. après un tel arrêt, les pages connues jamais demandées comptent parmi les manquantes, et une
#      reprise aussi bloquée laisse le même ensemble de pages manquantes ;
#  11. les pages refusées ne donnent ni constat d'erreur ni constat de maillage (orphelines, profondeur), la
#      synthèse ne juge que les pages obtenues, et un refus qui demande une signature de robot (Web Bot Auth,
#      limiteur de Shopify) a sa propre cause dans le diagnostic ; une page seule refusée (2) suspend aussi le
#      maillage sans fausser la médiane de texte ; un 503 isolé (2b) reste un constat d'erreur, maillage jugé.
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
KIT_TEMOIN_REFUS="$T/refus.txt" KIT_TEMOIN_SIGNATURE="$T/signature" KIT_TEMOIN_JOURNAL="$T/requetes.tsv" python3 "$RACINE/tests/serveur_temoin.py" "$PORT" > "$T/serveur.log" 2>&1 &
SERVEUR=$!
trap 'kill "$SERVEUR" 2> /dev/null' EXIT
for _ in $(seq 50); do curl -sf -o /dev/null "$URL" && break; sleep 0.2; done
export KIT_PAUSES_ACCES="1 1" KIT_PAUSES_MAX=0 KIT_PAUSE_REPRISE=0
export KIT_AUDIT_SIGNATURES="$T/signatures.json"   # aucune : jamais celles enregistrées sur ce poste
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
! grep -q "exploration arrêtée" "$T/b1.log" && ok "page bloquée : une seule page refusée en boucle n'arrête pas l'exploration" \
  || ko "page bloquée : exploration arrêtée pour la seule contact.html ($T/b1.log)"
"$PYTHON" - "$T/b/2026-01-01/seo" <<'PY' || code=1
import csv, json, statistics, sys
r = json.load(open(sys.argv[1] + "/resume.json", encoding="utf-8"))
pages = list(csv.DictReader(open(sys.argv[1] + "/pages.csv", encoding="utf-8")))
sur_contact = [l["code"] for l in csv.DictReader(open(sys.argv[1] + "/problemes.csv", encoding="utf-8")) if l["url"].endswith("/contact.html")]
mediane = int(statistics.median(float(p["mots"]) for p in pages if p["statut"] not in ("0", "429")))
ok = not sur_contact and r.get("maillage_non_evalue") is True and r.get("pages_obtenues") == len(pages) - 1 and r.get("mots_median") == mediane
print(f"{'OK' if ok else 'ÉCHEC':<10} page bloquée : constats sur contact.html {', '.join(sur_contact) or 'absents'}, maillage non évalué "
      f"{r.get('maillage_non_evalue')}, {r.get('pages_obtenues')} pages obtenues sur {len(pages)}, texte médian {r.get('mots_median')} (attendu {mediane})")
sys.exit(0 if ok else 1)
PY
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
"$RACINE/bin/tout" "$URL" --seulement seo,lighthouse --allure normale --sans-reprise --dossier "$T/c/2026-01-01" > "$T/c.log" 2>&1
e="$(etat "$T/c/2026-01-01" lighthouse)"
[ "$e" = "incomplet 2" ] && ok "page en erreur : lighthouse $e" || ko "page en erreur : lighthouse « $e » (attendu incomplet 2)"
[ "$(cut -f1 "$T/c/allure.txt" 2> /dev/null)" = normale ] && [ ! -e "$T/c/2026-01-01/.allure" ] \
  && ok "page en erreur : allure du site inchangée (normale)" || ko "page en erreur : allure ralentie ($(cut -f1 "$T/c/allure.txt" 2> /dev/null))"
grep -q "Pages en erreur alors que le reste du site répond" "$T/c/2026-01-01/diagnostic.md" 2> /dev/null \
  && ! grep -q "| lighthouse | .*Blocage par le pare-feu" "$T/c/2026-01-01/diagnostic.md" \
  && ok "page en erreur : diagnostic propre à la page, pas un blocage" || ko "page en erreur : cause mal désignée ($T/c/2026-01-01/diagnostic.md)"
grep -q "/contact.html,erreur-5xx," "$T/c/2026-01-01/seo/problemes.csv" 2> /dev/null \
  && ! grep -q '"maillage_non_evalue"' "$T/c/2026-01-01/seo/resume.json" && grep -q "/orpheline.html,orpheline," "$T/c/2026-01-01/seo/problemes.csv" \
  && ok "page en erreur : 503 isolé gardé en constat d'erreur, maillage jugé (orphelines)" || ko "page en erreur : constat 503 absent ou maillage suspendu ($T/c.log)"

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

# 7. Retry-After : cgu.html refusée cinq fois (429, Retry-After 1 s ; page
#    dont le compteur de refus du serveur témoin n'a pas servi plus haut). L'exploration suspend tout le
#    temps demandé puis redemande la page, sans rafale et sans attendre la reprise de bin/tout. L'adresse
#    « …/* » vaut l'accueil, et bin/tout réécrit le site.txt laissé par un lancement arrêté.
echo "/cgu.html 5" > "$T/refus.txt"
E="$T/e/2026-01-01"; mkdir -p "$E"; echo "${URL}*" > "$E/site.txt"; touch -d "2026-01-01 08:00" "$E/site.txt"
debut="$(date +%s.%N)"
"$RACINE/bin/tout" "${URL}*" --seulement seo --allure normale --sans-reprise --dossier "$E" > "$T/e1.log" 2>&1
c=$?
e="$(etat "$E" seo)"
[ "$c" -eq 0 ] && [ "$e" = "reussi 0" ] && ok "Retry-After : page refusée cinq fois obtenue par l'exploration elle-même" \
  || ko "Retry-After : code $c, seo « $e » (voir $T/e1.log)"
grep -q "le serveur a demandé d'attendre (Retry-After) : exploration suspendue" "$T/e1.log" && ok "Retry-After : attentes annoncées dans le journal" \
  || ko "Retry-After : attentes absentes du journal ($T/e1.log)"
PYTHONPATH="$RACINE/lib" "$PYTHON" - "$T/requetes.tsv" "$debut" <<'PY' || code=1
import sys
toutes = [l.rstrip("\n").split("\t") for l in open(sys.argv[1])]
toutes = [(float(h), m, chemin, c) for h, m, chemin, c in toutes if float(h) >= float(sys.argv[2])]
r = [(h, c) for h, m, chemin, c in toutes if chemin == "/cgu.html" and m == "GET"]
codes = [c for _, c in r]
ecarts = [b[0] - a[0] for a, b in zip(r, r[1:])]
ok = codes == ["429"] * 5 + ["200"] and min(ecarts, default=0) >= 0.9
print(f"{'OK' if ok else 'ÉCHEC':<10} Retry-After : cgu.html demandée {len(codes)} fois ({' '.join(codes)}), "
      f"écart minimal {min(ecarts, default=0):.2f} s (attendu : 5 refus puis la page, 1 s au moins entre deux)")
# toute l'exploration attend, files du téléchargeur comprises : aucune autre requête dans la seconde qui suit
# un refus (journal du serveur à la réponse ; lente.html, servie en 2 s, a pu partir avant le refus)
pendant = [f"{chemin} (+{h - t:.2f} s)" for t, c in r if c == "429" for h, m, chemin, _ in toutes
           if t + 0.25 < h < t + 0.9 and chemin != "/lente.html"]
print(f"{'OK' if not pendant else 'ÉCHEC':<10} Retry-After : aucune requête pendant les attentes"
      + (f" ; parties quand même : {', '.join(pendant[:5])}" if pendant else ""))
sys.exit(0 if ok and not pendant else 1)
PY
[ "$(cat "$E/site.txt")" = "$URL" ] && [ "$(stat -c %Y "$E/site.txt")" = "$(date -d "2026-01-01 08:00" +%s)" ] \
  && ok "adresse « ${URL}* » ramenée à l'accueil, site.txt réécrit à sa date d'origine" \
  || ko "site.txt : « $(cat "$E/site.txt") » du $(date -r "$E/site.txt" +%F) au lieu de $URL du 2026-01-01"
s="$("$PYTHON" -c 'import json, sys; print(json.load(open(sys.argv[1]))["site"])' "$E/seo/resume.json" 2> /dev/null)"
[ "$s" = "$URL" ] && ! grep -q '/\*' "$E/seo/pages.csv" && ok "exploration partie de l'accueil, pas d'une adresse « /* »" \
  || ko "exploration partie de « $s » ($E/seo/pages.csv)"
[ ! -e "$E/seo/non_demandees.txt" ] && [ ! -e "$E/seo/crawl_precedent.jsonl" ] && ok "exploration complète : ni pages jamais demandées ni lignes reprises" \
  || ko "exploration complète : non_demandees.txt ou crawl_precedent.jsonl présent ($E/seo)"

# Pages manquantes de seo selon le bilan, une par ligne (adresse, sans la raison), et leur total attendu
manquantes() { PYTHONPATH="$RACINE/lib" "$PYTHON" -c 'import sys; from bilan import examiner; from pathlib import Path
print("\n".join(sorted(m.rsplit(" (", 1)[0] for m in examiner(Path(sys.argv[1]), "seo")[0])))' "$1"; }
total_seo() { PYTHONPATH="$RACINE/lib" "$PYTHON" -c 'import sys; from bilan import examiner; from pathlib import Path
print(examiner(Path(sys.argv[1]), "seo")[1])' "$1"; }
statut_page() { "$PYTHON" -c 'import csv, sys
print(next((r["statut"] for r in csv.DictReader(open(sys.argv[1], encoding="utf-8")) if r["url"] == sys.argv[2]), "absente"))' "$E/seo/pages.csv" "$URL$1"; }

# 8. Exploration reprise mais bloquée : contact.html, obtenue par l'exploration précédente (7) et refusée cette
#    fois, garde sa ligne d'alors (« obtenue avant » vaut obtenue) : analysée, dans urls_html.txt pour les
#    outils suivants, seo complet. Ces lignes survivent à une deuxième reprise bloquée. Hors reprise,
#    l'exploration fait foi : la page refusée sort de la liste. bin/tout --reprendre reprend alors seo.
echo "/contact.html" > "$T/refus.txt"
export KIT_SEO_REFUS_MAX=2
dans_liste() { grep -qx "${URL}${1:-contact.html}" "$E/urls_html.txt"; }
rm -f "$T/e/allure.txt" "$E/.allure"
KIT_SEO_REPRISE=1 "$RACINE/bin/seo" "$URL" --dossier "$E" > "$T/e2.log" 2>&1
e="$(manquantes "$E" | grep -c .)"; s="$(statut_page contact.html)"
[ "$e" = 0 ] && dans_liste && [ "$s" = 200 ] && grep -q "reprise incomplète : 1 page(s) obtenue(s) par l'exploration précédente" "$T/e2.log" \
  && ok "reprise bloquée : contact.html, refusée cette fois, gardée telle qu'obtenue avant (analyse, urls_html.txt, seo complet)" \
  || ko "reprise bloquée : $e page(s) manquante(s), contact.html en « $s », $(dans_liste && echo dans || echo hors) la liste ($T/e2.log)"
[ -s "$E/seo/crawl_precedent.jsonl" ] && [ ! -e "$E/.seo-precedent" ] && ok "reprise bloquée : lignes gardées recopiées, exploration mise de côté retirée" \
  || ko "reprise bloquée : crawl_precedent.jsonl absent ou .seo-precedent resté ($E)"
rm -f "$T/e/allure.txt" "$E/.allure"
KIT_SEO_REPRISE=1 "$RACINE/bin/seo" "$URL" --dossier "$E" > "$T/e2b.log" 2>&1
s="$(statut_page contact.html)"
[ "$s" = 200 ] && dans_liste && ok "deux reprises bloquées de suite : contact.html toujours gardée" \
  || ko "deux reprises bloquées de suite : contact.html en « $s » ($T/e2b.log)"
rm -f "$T/e/allure.txt" "$E/.allure"
"$RACINE/bin/seo" "$URL" --dossier "$E" > "$T/e4.log" 2>&1
dans_liste && ko "liste gardée : contact.html encore là hors reprise" || ok "liste gardée : hors reprise, la page refusée sort de la liste"
# seo incomplet (contact.html refusée) : bin/tout --reprendre le reprend ; cgu.html, obtenue à l'instant puis
# refusée à son tour, garde sa ligne (la reprise passe bien KIT_SEO_REPRISE), contact.html est retrouvée
echo "/cgu.html" > "$T/refus.txt"
rm -f "$T/e/allure.txt" "$E/.allure"
"$RACINE/bin/tout" "$URL" --reprendre --dossier "$E" > "$T/e3.log" 2>&1
grep -q "=== seo" "$T/e3.log" && dans_liste && dans_liste cgu.html && [ "$(statut_page cgu.html)" = 200 ] \
  && ok "bin/tout --reprendre : exploration reprise, page refusée cette fois gardée, page retrouvée ajoutée" \
  || ko "bin/tout --reprendre : seo non repris ou pages perdues ($T/e3.log)"

# 9. Refus persistants sur tout le site sauf l'accueil (KIT_SEO_REFUS_MAX=2) : l'exploration renonce et
#    s'arrête aussitôt. Ni le reste de la file ni la passe sitemap (orpheline.html, que seul le sitemap
#    déclare) ne partent au rythme normal ; à la reprise, les pages déjà connues restent dans la liste.
printf '/ 0\n/robots.txt 0\n/sitemap.xml 0\n*\n' > "$T/refus.txt"
rm -f "$T/e/allure.txt" "$E/.allure"
debut="$(date +%s.%N)"
KIT_SEO_REPRISE=1 "$RACINE/bin/seo" "$URL" --dossier "$E" > "$T/e5.log" 2>&1
grep -q "exploration arrêtée" "$T/e5.log" && ok "refus persistants : exploration arrêtée, annoncée dans le journal" \
  || ko "refus persistants : arrêt absent du journal ($T/e5.log)"
"$PYTHON" - "$T/requetes.tsv" "$debut" <<'PY' || code=1
import sys
toutes = [l.rstrip("\n").split("\t") for l in open(sys.argv[1])]
pages = [(chemin, c) for h, m, chemin, c in toutes if float(h) >= float(sys.argv[2]) and m == "GET"
         and chemin not in ("/", "/robots.txt", "/sitemap.xml")]
refus = sum(c == "429" for _, c in pages)
sitemap = [chemin for chemin, _ in pages if chemin.startswith("/orpheline")]
# au plus cinq tours de requêtes simultanées (4 à l'allure normale) : la première page refusée est laissée
# de côté après deux attentes, puis l'exploration renonce quand une deuxième page est refusée encore après une attente
ok = refus <= 20 and not sitemap
print(f"{'OK' if ok else 'ÉCHEC':<10} refus persistants : {refus} refus en tout (20 au plus), passe sitemap "
      + ("non lancée" if not sitemap else f"lancée quand même ({', '.join(sitemap)})"))
sys.exit(0 if ok else 1)
PY
grep -qx "${URL}cgu.html" "$E/urls_html.txt" && ok "refus persistants : pages déjà connues gardées dans urls_html.txt" \
  || ko "refus persistants : cgu.html sortie de urls_html.txt"

# 10. Même blocage, dossier neuf, hors reprise : seul l'accueil est obtenu. Les pages connues jamais demandées
#     (liens de l'accueil, sitemap : orpheline.html) comptent parmi les manquantes, et dans le total ; ni
#     agents.md (pas une page) ni une page déjà refusée ne sont comptées deux fois. Une reprise aussi
#     bloquée laisse le même ensemble de pages manquantes, l'accueil restant obtenu.
F="$T/f/2026-01-01"
touch "$T/signature"   # refus 429 avec Accept-Signature … web-bot-auth (scénario 11)
"$RACINE/bin/seo" "$URL" --dossier "$F" > "$T/f1.log" 2>&1
avant="$(manquantes "$F")"
pages="$("$PYTHON" -c 'import csv, sys; print(sum(1 for _ in csv.DictReader(open(sys.argv[1], encoding="utf-8"))))' "$F/seo/pages.csv")"
jamais="$(grep -c . "$F/seo/non_demandees.txt" 2> /dev/null)"
grep -qx "${URL}orpheline.html" <<< "$avant" && grep -q "orpheline.html (jamais demandée" <<< "$(PYTHONPATH="$RACINE/lib" "$PYTHON" -c 'import sys; from bilan import examiner; from pathlib import Path
print("\n".join(examiner(Path(sys.argv[1]), "seo")[0]))' "$F")" \
  && ok "arrêt : orpheline.html, que seul le sitemap déclare, comptée « jamais demandée »" \
  || ko "arrêt : orpheline.html absente des pages manquantes ($T/f1.log)"
[ "${jamais:-0}" -gt 0 ] && [ "$(total_seo "$F")" = "$((pages + jamais))" ] && [ "$(grep -c . <<< "$avant")" = "$(sort -u <<< "$avant" | grep -c .)" ] \
  && ! grep -q "agents.md" <<< "$avant" && grep -q "$jamais page(s) connue(s) jamais demandée(s)" "$T/f1.log" \
  && ok "arrêt : $jamais page(s) jamais demandée(s) comptées une fois, total de $((pages + jamais)) pages, annoncées au journal" \
  || ko "arrêt : $jamais jamais demandée(s), total $(total_seo "$F") pour $pages ligne(s) de pages.csv ($T/f1.log)"

# 11. Les pages refusées ne sont ni des pages en erreur ni des orphelines ; la synthèse juge les seules pages
#     obtenues ; la signature de robot demandée désigne le limiteur de la plateforme, pas le pare-feu.
"$PYTHON" - "$F/seo" <<'PY' || code=1
import csv, json, sys
r = json.load(open(sys.argv[1] + "/resume.json", encoding="utf-8"))
codes = {l["code"] for l in csv.DictReader(open(sys.argv[1] + "/problemes.csv", encoding="utf-8"))}
faux = codes & {"erreur-4xx", "erreur-5xx", "sitemap-erreur", "orpheline", "profonde"}
ok = not faux and r.get("pages_obtenues") == 1 and r.get("maillage_non_evalue") is True and r.get("signature_robots_demandee") is True
print(f"{'OK' if ok else 'ÉCHEC':<10} pages refusées : constats d'erreur ou de maillage {', '.join(sorted(faux)) or 'absents'}, "
      f"{r.get('pages_obtenues')} page obtenue sur {r.get('pages_html')}, maillage non évalué {r.get('maillage_non_evalue')}, "
      f"signature demandée {r.get('signature_robots_demandee')}")
sys.exit(0 if ok else 1)
PY
grep -q "signature de robot" "$T/f1.log" && ok "signature de robot demandée : annoncée au journal" || ko "signature de robot non annoncée ($T/f1.log)"
PYTHONPATH="$RACINE/lib" "$PYTHON" -m diagnostic ecrire "$F" > "$T/f-diag.log" 2>&1
grep -q "^| seo | incomplet | .* | Limiteur de robots du site" "$F/diagnostic.md" 2> /dev/null \
  && ok "diagnostic : limiteur de robots désigné avant le pare-feu" || ko "diagnostic : cause du limiteur absente ($F/diagnostic.md)"
"$RACINE/bin/synthese" "$URL" --dossier "$F" > "$T/f-synthese.log" 2>&1
grep -q "n'ont pas été obtenues" "$F/synthese/synthese.html" 2> /dev/null && grep -q "signature (Web Bot Auth)" "$F/synthese/synthese.html" \
  && ! grep -q "Page en erreur" "$F/synthese/synthese.html" && grep -q "page(s) sur [0-9]* non obtenues" "$F/synthese/synthese.html" \
  && ok "synthèse : pages refusées signalées à part, aucune « page en erreur »" || ko "synthèse : pages refusées mal présentées ($T/f-synthese.log)"
rm -f "$T/f/allure.txt" "$F/.allure"
KIT_SEO_REPRISE=1 "$RACINE/bin/seo" "$URL" --dossier "$F" > "$T/f2.log" 2>&1
apres="$(manquantes "$F")"
[ -n "$avant" ] && [ "$avant" = "$apres" ] && ! grep -qx "$URL" <<< "$apres" \
  && ok "reprise aussi bloquée : même ensemble de $(grep -c . <<< "$apres") pages manquantes, l'accueil toujours obtenu" \
  || ko "reprise aussi bloquée : pages manquantes changées ($(diff <(echo "$avant") <(echo "$apres") | grep -c '^[<>]') écart(s), $T/f2.log)"
rm -f "$T/refus.txt" "$T/signature"
unset KIT_SEO_REFUS_MAX

if [ "$code" -eq 0 ] && [ "$GARDER" = 0 ]; then rm -rf "$T"; else echo "essais conservés : $T"; fi
exit "$code"
