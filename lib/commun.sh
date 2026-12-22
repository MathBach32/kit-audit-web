#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
#
# Fonctions communes aux commandes de bin/ : arguments, dossier de résultats, listes de pages, secrets.
# S'utilise par : . "$(dirname "$(readlink -f "$0")")/../lib/commun.sh"
#
# Variables d'environnement reconnues :
#   KIT_AUDIT_RESULTATS  racine des résultats (défaut : <kit>/resultats)
#   KIT_AUDIT_DOSSIER    dossier d'audit imposé (sinon <résultats>/<domaine>/<AAAA-MM-JJ>)
#   KIT_AUDIT_SECRETS    fichier des secrets (défaut : ~/.config/audit-kit/secrets.env)
#   KIT_AUDIT_SIGNATURES fichier des signatures de robot (défaut : ~/.config/audit-kit/signatures.json), voir bin/signature
#   CHROME_PATH          navigateur imposé (défaut : Google Chrome ou Chromium détecté par lib/kit.py)
#   KIT_NAVIGATEUR_LIBRE 1 : CHROME_PATH accepté sans contrôle de version (Brave, Microsoft Edge…)
#   NVM_DIR              dossier de nvm où chercher Node s'il manque au PATH (défaut : ~/.nvm)
#   KIT_PAUSES_ACCES     pauses en secondes quand le site refuse l'accès (défaut : « 60 120 240 480 »)
#   KIT_ALLURE           allure imposée : normale, prudente ou lente (défaut : celle retenue pour le site,
#                        sinon KIT_ALLURE_DEFAUT, sinon normale ; voir lib/kit.py, ALLURES)
#   KIT_ALLURE_DEFAUT    allure des sites sans allure retenue (bin/interface --allure la règle)

set -uo pipefail

KIT_RACINE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
export KIT_RACINE
export PATH="$KIT_RACINE/node_modules/.bin:$KIT_RACINE/.venv/bin:$HOME/.local/bin:$PATH"
export PUPPETEER_SKIP_DOWNLOAD=1
# Chrome crée un socket Unix dans TMPDIR : au-delà d'environ 60 caractères, le chemin dépasse la
# limite du système (108) et Chrome s'arrête aussitôt (SIGABRT). On se rabat alors sur /tmp.
[ -z "${TMPDIR:-}" ] || [ "${#TMPDIR}" -le 60 ] || export TMPDIR=/tmp
export KIT_UA="${KIT_UA:-Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/154.0 Safari/537.36 kit-audit-web}"
export PYTHONPATH="$KIT_RACINE/lib${PYTHONPATH:+:$PYTHONPATH}"
PYTHON="$KIT_RACINE/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON=python3
# Navigateur : CHROME_PATH s'il est défini et accepté (chemin absolu), sinon Google Chrome ou Chromium
# détecté. KIT_NAVIGATEUR vide si aucun : CHROME_PATH garde alors sa valeur d'origine, que le message
# d'erreur cite, et exiger_navigateur arrête les commandes qui ont besoin d'un navigateur.
KIT_NAVIGATEUR="$("$PYTHON" -m kit navigateur 2> /dev/null)"
if [ -n "$KIT_NAVIGATEUR" ]; then export CHROME_PATH="$KIT_NAVIGATEUR" PUPPETEER_EXECUTABLE_PATH="${PUPPETEER_EXECUTABLE_PATH:-$KIT_NAVIGATEUR}"; fi
# Node : celui du PATH s'il est assez récent, sinon une version installée par nvm (lib/kit.py), que le
# PATH n'a pas hors d'un terminal (menu des applications, cron…). Son dossier passe alors juste après
# node_modules/.bin, qui garde la priorité sur les outils installés globalement à côté de Node.
# KIT_NODE vide si aucun : exiger_node arrête les commandes qui en ont besoin.
KIT_NODE="$("$PYTHON" -m kit node 2> /dev/null)"
[ -z "$KIT_NODE" ] || [ "$(command -v node)" = "$KIT_NODE" ] \
  || PATH="$KIT_RACINE/node_modules/.bin:${KIT_NODE%/*}:${PATH#"$KIT_RACINE/node_modules/.bin:"}"

declare -A OPTS=()

journal() { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*" >&2; }
echec() { journal "ERREUR : $*"; exit 1; }

# Affiche le bloc de commentaires d'en-tête du script appelant (mode d'emploi), sans les
# mentions de droit d'auteur et de licence.
aide() { awk 'NR == 1 { next } !/^#/ { exit } /^# (SPDX-|Sous licence EUPL)/ { next } { sub(/^# ?/, ""); if (!vu && $0 == "") next; vu = 1; print }' "$0"; }

# lire_arguments "$@" : remplit URL_ARG et le tableau OPTS.
# Le script appelant déclare avant l'appel OPTIONS (options suivies d'une valeur)
# et DRAPEAUX (options sans valeur). --dossier est commun à toutes les commandes.
lire_arguments() {
  URL_ARG=""
  while [ $# -gt 0 ]; do
    case "$1" in
      -h|--help) aide; exit 0 ;;
      --*=*) _option "${1%%=*}" "${1#*=}"; shift ;;
      --*)
        if [[ " ${DRAPEAUX:-} " == *" $1 "* ]]; then OPTS[$1]=1; shift
        else [ $# -ge 2 ] || echec "valeur manquante pour $1"; _option "$1" "$2"; shift 2; fi ;;
      *) [ -z "$URL_ARG" ] || echec "argument inattendu : $1"; URL_ARG="$1"; shift ;;
    esac
  done
  [ -n "$URL_ARG" ] || { aide >&2; exit 2; }
  [ -n "${OPTS[--dossier]:-}" ] && export KIT_AUDIT_DOSSIER="$(readlink -m "${OPTS[--dossier]}")"
  [ -n "${OPTS[--pages]:-}" ] && { OPTS[--pages]="$(readlink -f "${OPTS[--pages]}")"; [ -s "${OPTS[--pages]}" ] || echec "liste de pages vide ou absente"; }
  return 0
}
_option() {
  [[ " --dossier ${OPTIONS:-} " == *" $1 "* ]] || echec "option inconnue : $1 (voir --help)"
  OPTS[$1]="$2"
}

# definir_dossier : définit SITE_URL, SITE_DOMAINE et DOSSIER_AUDIT à partir de URL_ARG.
definir_dossier() {
  SITE_URL="$("$PYTHON" -m kit url "$URL_ARG")" || echec "URL invalide : $URL_ARG"
  SITE_DOMAINE="$("$PYTHON" -m kit domaine "$SITE_URL")"
  DOSSIER_AUDIT="${KIT_AUDIT_DOSSIER:-${KIT_AUDIT_RESULTATS:-$KIT_RACINE/resultats}/$SITE_DOMAINE/$(date +%F)}"
  mkdir -p "$DOSSIER_AUDIT"
  export SITE_URL SITE_DOMAINE DOSSIER_AUDIT
}

# verrouiller_dossier : un seul bin/tout ou bin/synthese à la fois par dossier d'audit (ligne de
# commande ou interface graphique). Verrou flock sur <dossier>/.verrou, tenu par le descripteur 9
# jusqu'à la fin du script ; bin/tout le ferme pour les commandes qu'il lance (9>&-), et
# KIT_AUDIT_VERROU dit à bin/synthese que son parent le tient déjà.
verrouiller_dossier() {
  [ "${KIT_AUDIT_VERROU:-}" = "$DOSSIER_AUDIT" ] && return 0
  command -v flock > /dev/null || { journal "attention : flock introuvable, dossier d'audit non verrouillé"; return 0; }
  exec 9> "$DOSSIER_AUDIT/.verrou"
  flock -w 3 9 || echec "un audit est déjà en cours dans $DOSSIER_AUDIT : attendre sa fin"
  export KIT_AUDIT_VERROU="$DOSSIER_AUDIT"
}

# preparer_sortie OUTIL : definir_dossier, puis SORTIE=<dossier d'audit>/OUTIL (vidé s'il existait),
# et l'allure de l'audit (charger_allure). Avec --reprendre (REPRISE=1), SORTIE est gardé tel quel :
# l'outil ne refait que ce qui manque.
preparer_sortie() {
  local outil="$1"
  [[ -n "$outil" && "$outil" != */* ]] || echec "nom d'outil invalide"
  definir_dossier
  SORTIE="$DOSSIER_AUDIT/$outil"
  REPRISE=""
  if [ -n "${OPTS[--reprendre]:-}" ] && [ -d "$SORTIE" ]; then
    REPRISE=1
  else
    [ -d "$SORTIE" ] && rm -rf -- "${SORTIE:?}"
  fi
  mkdir -p "$SORTIE"
  # début de cette exécution : le diagnostic ne lit que les refus et journaux postérieurs
  date +%FT%T > "$SORTIE/.debut"
  [ -n "$REPRISE" ] && [ -f "$SORTIE/journal.txt" ] && echo "=== reprise $(cat "$SORTIE/.debut")" >> "$SORTIE/journal.txt"
  [ -s "$DOSSIER_AUDIT/site.txt" ] || echo "$SITE_URL" > "$DOSSIER_AUDIT/site.txt"
  if [ -z "$REPRISE" ] && [ -f "$DOSSIER_AUDIT/refus.tsv" ]; then   # refus consignés par une exécution précédente de l'outil
    awk -F'\t' -v o="$outil" '$2 != o' "$DOSSIER_AUDIT/refus.tsv" > "$DOSSIER_AUDIT/refus.tsv.tmp"
    mv -f "$DOSSIER_AUDIT/refus.tsv.tmp" "$DOSSIER_AUDIT/refus.tsv"
  fi
  export SITE_URL SITE_DOMAINE DOSSIER_AUDIT SORTIE
  charger_allure
  journal "$outil : $SITE_URL → $SORTIE${REPRISE:+ (reprise : seulement ce qui manque)} ; allure $ALLURE"
}

# charger_allure : ALLURE (normale, prudente ou lente) et ses réglages KIT_ALLURE_* (lib/kit.py, ALLURES),
# relus après chaque ralentissement.
charger_allure() {
  local ligne
  ALLURE=""
  while IFS= read -r ligne; do
    if [ -z "$ALLURE" ]; then ALLURE="$ligne"; else export "${ligne%%=*}=${ligne#*=}"; fi
  done < <("$PYTHON" -m kit allure "$DOSSIER_AUDIT")
  [ -n "$ALLURE" ] || { ALLURE=normale; journal "attention : allure illisible, allure normale"; }
  export ALLURE
}

# pause_page : pause de l'allure entre deux pages mesurées par le navigateur (aucune avant la première).
pause_page() {
  if [ -n "${_PAGE_VUE:-}" ] && [ "${KIT_ALLURE_PAUSE_PAGE:-0}" != 0 ]; then sleep "$KIT_ALLURE_PAUSE_PAGE"; fi
  _PAGE_VUE=1
}

# pages_restantes LISTE : lignes utiles de LISTE (sans commentaires ni lignes vides, ni ce qu'un fichier Windows y ajoute).
# « $a\ » termine la dernière quand l'éditeur ne l'a pas fait : sans lui, « while read » la perdrait.
pages_restantes() { sed -e $'1s/^\xef\xbb\xbf//' -e 's/^[[:space:]]*//; s/[[:space:]]*$//; /^#/d; /^$/d' -e '$a\' "$1"; }

# garder_pages : retire de $SORTIE/pages.txt les adresses qui ne sont pas des pages HTML (agents.md de Shopify : la reprise
# le redemanderait sans fin) ou qui agissent dès qu'on les ouvre (/cart/add…, ou adresse que l'exploration a vue y mener),
# retenues par une version antérieure du kit ou données par --pages. S'il n'en reste aucune, l'accueil ; si le filtre
# échoue, la liste est laissée telle quelle.
garder_pages() {
  local pages ecartees
  pages="$("$PYTHON" -m kit pages "$SORTIE/pages.txt")" || return 0
  ecartees="$(pages_restantes "$SORTIE/pages.txt" | grep -vxFf <(printf '%s\n' "$pages") | paste -sd ' ')"
  printf '%s\n' "${pages:-$SITE_URL}" > "$SORTIE/pages.txt.tmp" && mv -f "$SORTIE/pages.txt.tmp" "$SORTIE/pages.txt"
  [ -z "$ecartees" ] || journal "écartée(s), car ce ne sont pas des pages HTML ou elles agissent dès qu'on les ouvre : $ecartees"
}

# urls_sitemap : chemin du fichier (mis en cache dans le dossier d'audit) des pages du sitemap.
urls_sitemap() {
  local f="$DOSSIER_AUDIT/urls_sitemap.txt"
  [ -s "$f" ] || "$PYTHON" -m sitemap pages "$SITE_URL" > "$f" 2>/dev/null || true
  echo "$f"
}

# pages_a_auditer : écrit $SORTIE/pages.txt et renvoie son chemin. Par ordre de préférence :
# --pages, pages HTML trouvées par bin/seo (liens et sitemap, l'accueil d'abord), la liste
# urls_html_advertools.txt des dossiers produits par une version antérieure du kit, le sitemap,
# sinon l'accueil. --max N limite le nombre de pages (les moins profondes d'abord). En reprise, la
# liste de l'exécution précédente de l'outil est gardée ; elle n'est complétée que des pages que
# l'exploration SEO, reprise dans la même exécution de bin/tout, vient de trouver
# ($DOSSIER_AUDIT/.pages-apparues), dans la limite de --max ; elles sont notées dans
# $SORTIE/pages-nouvelles.txt. Le reste de la source (pages écartées par --max) n'est jamais ajouté.
pages_a_auditer() {
  local f source=""
  for f in "${OPTS[--pages]:-}" "$DOSSIER_AUDIT/urls_html.txt" "$DOSSIER_AUDIT/urls_html_advertools.txt" "$(urls_sitemap)"; do
    if [ -n "$f" ] && [ -s "$f" ]; then source="$f"; break; fi
  done
  if [ -n "${REPRISE:-}" ] && [ -s "$SORTIE/pages.txt" ]; then
    garder_pages
    : > "$SORTIE/pages-nouvelles.txt"
    if [ -s "$DOSSIER_AUDIT/.pages-apparues" ]; then
      local place=$(( ${OPTS[--max]:-100000} - $(wc -l < "$SORTIE/pages.txt") ))
      [ "$place" -gt 0 ] && "$PYTHON" -m kit pages "$DOSSIER_AUDIT/.pages-apparues" | grep -vxFf "$SORTIE/pages.txt" | head -n "$place" > "$SORTIE/pages-nouvelles.txt"
      cat "$SORTIE/pages-nouvelles.txt" >> "$SORTIE/pages.txt"
      [ -s "$SORTIE/pages-nouvelles.txt" ] && journal "$(wc -l < "$SORTIE/pages-nouvelles.txt") page(s) trouvée(s) par l'exploration reprise, ajoutée(s)"
    fi
    echo "$SORTIE/pages.txt"
    return 0
  fi
  if [ -n "$source" ]; then pages_restantes "$source"; else echo "$SITE_URL"; fi > "$SORTIE/pages.txt"
  garder_pages
  # --max après le tri : une adresse écartée ne prend pas la place d'une page
  head -n "${OPTS[--max]:-100000}" "$SORTIE/pages.txt" > "$SORTIE/pages.txt.tmp" && mv -f "$SORTIE/pages.txt.tmp" "$SORTIE/pages.txt"
  journal "$(wc -l < "$SORTIE/pages.txt") page(s) à auditer (source : ${source:-accueil seule})"
  echo "$SORTIE/pages.txt"
}

# pages_types [N] : écrit $SORTIE/pages.txt avec N pages représentatives (défaut 6) et renvoie son chemin
# (en reprise, la liste de l'exécution précédente de l'outil).
pages_types() {
  if [ -n "${REPRISE:-}" ] && [ -s "$SORTIE/pages.txt" ]; then
    garder_pages
    echo "$SORTIE/pages.txt"; return 0
  fi
  if [ -n "${OPTS[--pages]:-}" ]; then
    pages_restantes "${OPTS[--pages]}" > "$SORTIE/pages.txt"
  else
    local liste; liste="$(urls_sitemap)"
    if [ -s "$liste" ]; then
      "$PYTHON" -m sitemap types "$SITE_URL" "${1:-6}" "$liste" > "$SORTIE/pages.txt"
    else
      echo "$SITE_URL" > "$SORTIE/pages.txt"
    fi
  fi
  garder_pages
  echo "$SORTIE/pages.txt"
}

slug() { "$PYTHON" -m kit slug "$1"; }

# attendre_acces [URL] : avant une mesure par le navigateur, vérifie que le site (ou la page URL)
# répond normalement. Certains hébergeurs bloquent un temps l'adresse du poste après de nombreuses
# requêtes (code 429 ou 503, ou connexion TLS refusée) : le navigateur n'affiche alors qu'une page
# d'erreur, et les mesures sont fausses ou absentes. On attend donc que le blocage cesse (pauses de
# KIT_PAUSES_ACCES, allongées si le serveur demande davantage par Retry-After), et l'audit passe à
# l'allure suivante, retenue aussi pour les prochains audits du site (kit ralentir). Chaque refus est
# consigné dans <dossier>/refus.tsv (date, outil, raison, « levé », « persistant » ou « page »,
# adresse), lu par la synthèse et le diagnostic. Code 1 si le refus persiste : l'appelant saute alors
# la mesure, qui restera « à reprendre » (bin/tout --reprendre) ; la commande ne réattend plus ensuite.
# Si seule la page URL refuse alors que l'accueil répond, l'erreur est propre à la page (maintenance,
# page trop lente, limitation par adresse) : une seule pause, sans ralentir l'audit sauf pour un 429
# (le serveur demande de ralentir), puis la page est sautée (« page ») sans renoncer aux suivantes.
# La requête d'essai ne porte pas la signature de robot (lib/signature.py), que le navigateur n'envoie pas non
# plus, sauf si KIT_ACCES_SIGNE=1 (bin/liens : lychee, lui, la joint).
attendre_acces() {
  local cible="${1:-$SITE_URL}" sortie raison attente pause pauses page_seule=""
  if [ -n "${_ACCES_PERDU:-}" ]; then "$PYTHON" -m kit acces "$cible" > /dev/null && return 0; return 1; fi
  sortie="$("$PYTHON" -m kit acces "$cible")" && return 0
  raison="${sortie%%$'\n'*}"; attente="$(sed -n 's/^attendre //p' <<< "$sortie")"
  [ "$cible" != "$SITE_URL" ] && "$PYTHON" -m kit acces "$SITE_URL" > /dev/null && page_seule=1
  if [ -z "$page_seule" ] || [[ "$raison" == *429* ]]; then
    journal "allure ralentie : $("$PYTHON" -m kit ralentir "$DOSSIER_AUDIT" "$raison") (retenue pour les prochains audits du site)"
    charger_allure
  fi
  pauses="${KIT_PAUSES_ACCES:-60 120 240 480}"
  if [ -n "$page_seule" ]; then
    pauses="${pauses%% *}"
    journal "la page $cible répond « $raison » alors que l'accueil répond normalement : erreur propre à la page, nouvel essai dans $pauses s"
    sleep "$pauses"
    if "$PYTHON" -m kit acces "$cible" > /dev/null; then
      printf '%s\t%s\t%s\tlevé\t%s\n' "$(date +%FT%T)" "$(basename "$SORTIE")" "$raison" "$cible" >> "$DOSSIER_AUDIT/refus.tsv"
      return 0
    fi
    printf '%s\t%s\t%s\tpage\t%s\n' "$(date +%FT%T)" "$(basename "$SORTIE")" "$raison" "$cible" >> "$DOSSIER_AUDIT/refus.tsv"
    journal "attention : la page $cible refuse toujours ($raison) : page sautée, à reprendre plus tard (bin/tout --reprendre)"
    return 1
  fi
  for pause in $pauses; do
    [ -n "$attente" ] && [ "$attente" -gt "$pause" ] && pause="$attente"
    journal "le site refuse l'accès ($raison${1:+, $cible}) : blocage probable par l'hébergeur, nouvel essai dans $pause s"
    sleep "$pause"
    if sortie="$("$PYTHON" -m kit acces "$cible")"; then
      printf '%s\t%s\t%s\tlevé\t%s\n' "$(date +%FT%T)" "$(basename "$SORTIE")" "$raison" "$cible" >> "$DOSSIER_AUDIT/refus.tsv"
      journal "accès rétabli : reprise des mesures"
      return 0
    fi
    attente="$(sed -n 's/^attendre //p' <<< "$sortie")"
  done
  printf '%s\t%s\t%s\tpersistant\t%s\n' "$(date +%FT%T)" "$(basename "$SORTIE")" "$raison" "$cible" >> "$DOSSIER_AUDIT/refus.tsv"
  journal "attention : le site refuse toujours l'accès ($raison) ; mesures suivantes sautées, à reprendre plus tard (bin/tout --reprendre)"
  _ACCES_PERDU=1
  return 1
}

# charger_cle_psi : lit PSI_API_KEY dans le fichier des secrets (sans l'exécuter ni l'exporter).
charger_cle_psi() {
  [ -n "${PSI_API_KEY:-}" ] && return 0
  local f="${KIT_AUDIT_SECRETS:-$HOME/.config/audit-kit/secrets.env}"
  [ -r "$f" ] || return 1
  [ "$(stat -c %a "$f")" = 600 ] || journal "attention : $f devrait avoir les droits 600 (chmod 600)"
  PSI_API_KEY="$(sed -n 's/^[[:space:]]*\(export[[:space:]]\{1,\}\)\{0,1\}PSI_API_KEY=//p' "$f" | tail -n 1 | tr -d "\"'[:space:]")"
  [ -n "$PSI_API_KEY" ]
}

# exiger COMMANDE [conseil] : arrête le script si la commande est introuvable.
exiger() { command -v "$1" > /dev/null || echec "$1 introuvable. ${2:-Lancer ./installer.sh}"; }
# exiger_navigateur : arrête le script si aucun navigateur (Google Chrome ou Chromium) n'est utilisable.
exiger_navigateur() { [ -n "$KIT_NAVIGATEUR" ] || echec "$("$PYTHON" -m kit navigateur 2>&1 > /dev/null)"; }
# exiger_node : arrête le script si Node est introuvable, avec un message qui le dit ; sans lui, chaque
# outil de package.json échouerait sur « /usr/bin/env: node » (code 127).
exiger_node() { [ -n "$KIT_NODE" ] || echec "$("$PYTHON" -m kit node 2>&1 > /dev/null)"; }
