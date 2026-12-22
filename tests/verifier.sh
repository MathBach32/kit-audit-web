#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
#
# Vérification de bout en bout : sert le site témoin (tests/site-temoin) sur un port libre, lance
# un audit complet sans PageSpeed Insights (qui exige une clé), puis compare les résultats aux
# défauts attendus (tests/attendus.py). L'audit tourne comme depuis le menu des applications, où nvm
# n'est pas chargé : un node hors service masque celui du poste, que les commandes doivent retrouver
# par un nvm factice. Vérifie aussi la recherche de Node (tests/node.sh), l'entrée du menu et le mode
# lanceur de l'interface (tests/lanceur.sh), les blocages, la reprise et le diagnostic (tests/reprise.sh),
# et la signature de robot (tests/signature.sh). À lancer après chaque mise à jour des dépendances ou du kit.
#
# Usage : tests/verifier.sh [--garder] [--audit-seul]
#   --garder      conserve le dossier d'audit (sinon supprimé si tout est conforme)
#   --audit-seul  sans les quatre autres scripts de tests, que l'on peut alors lancer à part, en même temps
#
# Le navigateur est celui du kit (CHROME_PATH, sinon détection). Code de retour : 0 si conforme.
set -uo pipefail
RACINE="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
PYTHON="$RACINE/.venv/bin/python"; [ -x "$PYTHON" ] || PYTHON=python3
GARDER=0; AUDIT_SEUL=0
for option in "$@"; do
  case "$option" in
    --garder) GARDER=1 ;;
    --audit-seul) AUDIT_SEUL=1 ;;
    *) echo "option inconnue : $option (tests/verifier.sh [--garder] [--audit-seul])" >&2; exit 2 ;;
  esac
done
[ -z "${TMPDIR:-}" ] || [ "${#TMPDIR}" -le 60 ] || export TMPDIR=/tmp   # même garde que lib/commun.sh (socket de Chrome)
PORT="$("$PYTHON" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
TRAVAIL="$(mktemp -d "${TMPDIR:-/tmp}/kit-verif.XXXXXX")"
export KIT_AUDIT_SIGNATURES="$TRAVAIL/signatures.json"   # jamais les signatures de robot enregistrées sur ce poste
KIT_TEMOIN_JOURNAL="$TRAVAIL/requetes.tsv" python3 "$RACINE/tests/serveur_temoin.py" "$PORT" > "$TRAVAIL/serveur.log" 2>&1 &
SERVEUR=$!
trap 'kill "$SERVEUR" 2> /dev/null' EXIT
for _ in $(seq 50); do curl -sf -o /dev/null "http://127.0.0.1:$PORT/" && break; sleep 0.2; done
echo "site témoin : http://127.0.0.1:$PORT/ ; audit dans $TRAVAIL/audit"
# Lancement comme depuis le menu : node hors service en tête du PATH, vrai Node dans un nvm factice.
# Sans reprise automatique : le site témoin ne refuse rien, un outil incomplet y est une anomalie à
# voir, pas à rattraper en silence.
NODE_REEL="$(PYTHONPATH="$RACINE/lib" "$PYTHON" -m kit node)" || { echo "audit non lancé (dossier : $TRAVAIL)"; exit 1; }
NODE_REEL="$(readlink -f "$NODE_REEL")"
NVM_FACTICE="$TRAVAIL/nvm/versions/node/$("$NODE_REEL" --version)/bin"
mkdir -p "$TRAVAIL/sans-node" "$NVM_FACTICE" && ln -s "$NODE_REEL" "$NVM_FACTICE/node"
printf '#!/bin/sh\necho "node hors service (tests/verifier.sh : lancement comme depuis le menu)" >&2\nexit 127\n' > "$TRAVAIL/sans-node/node"
chmod +x "$TRAVAIL/sans-node/node"
PATH="$TRAVAIL/sans-node:$PATH" NVM_DIR="$TRAVAIL/nvm" \
  "$RACINE/bin/tout" "http://127.0.0.1:$PORT/" --sans psi --allure normale --sans-reprise --dossier "$TRAVAIL/audit" > "$TRAVAIL/tout.log" 2>&1
echo "bin/tout (comme depuis le menu) : code $? (journal : $TRAVAIL/tout.log)"
# Relance partielle (comme « relancer un outil » dans l'interface) : le manifeste garde les autres outils
"$RACINE/bin/tout" "http://127.0.0.1:$PORT/" --seulement liens --allure normale --sans-reprise --dossier "$TRAVAIL/audit" > "$TRAVAIL/relance.log" 2>&1
echo "bin/tout --seulement liens : code $? (journal : $TRAVAIL/relance.log)"
PYTHONPATH="$RACINE/lib" "$PYTHON" "$RACINE/tests/attendus.py" "$TRAVAIL/audit" "$TRAVAIL/requetes.tsv"
code=$?
# Fonctions du kit une à une, sans site témoin ni navigateur
PYTHONPATH="$RACINE/lib" "$PYTHON" "$RACINE/tests/unites.py" || code=1
# Sonde d'accès (attendre_acces, lib/commun.sh) : un 429 est un refus, une page normale ne l'est pas
refus="$(PYTHONPATH="$RACINE/lib" "$PYTHON" -m kit acces "http://127.0.0.1:$PORT/surcharge.xml")" && code=1
[ "$refus" = "code 429 : trop de requêtes" ] || { echo "ÉCHEC      sonde d'accès : « $refus » pour un 429"; code=1; }
PYTHONPATH="$RACINE/lib" "$PYTHON" -m kit acces "http://127.0.0.1:$PORT/" > /dev/null || { echo "ÉCHEC      sonde d'accès : accueil refusé"; code=1; }
# Reprise d'une exploration faite par une version antérieure du kit : l'adresse « /* » prise à la lettre
# (PR #28) n'est pas reprise ; une ligne coupée par une interruption est écartée seule
PYTHONPATH="$RACINE/lib" "$PYTHON" - "$TRAVAIL/precedent" <<'PY' || code=1
import json, sys
from pathlib import Path
from seo_advertools import lire_precedent
d = Path(sys.argv[1]); d.mkdir(parents=True, exist_ok=True)
lignes = [{"url": "https://ex.fr/*", "status": 404}, {"url": "https://ex.fr/a", "status": 200}]
(d / "crawl.jsonl").write_text("".join(json.dumps(l) + "\n" for l in lignes) + '{"url": "https://ex.fr/b", "sta', encoding="utf-8")
urls = sorted(lire_precedent(d)[0]["url"])
ok = urls == ["https://ex.fr/a"]
print(f"{'OK' if ok else 'ÉCHEC':<10} reprise : adresse « /* » et ligne coupée écartées ({', '.join(urls)})")
sys.exit(0 if ok else 1)
PY
# Synthèse, voyant du référencement : audit antérieur sans pages_obtenues (calcul d'alors), aucune page
# obtenue (gris), trop peu de pages obtenues pour un « bon état » (orange, évaluation partielle)
PYTHONPATH="$RACINE/lib" "$PYTHON" - "$TRAVAIL/voyants" <<'PY' || code=1
import json, sys
from pathlib import Path
from synthese import Synthese
base = {"pages_html": 10, "pages_explorees": 10, "pages_sitemap_seules": 0, "pages_indexables": 10, "codes": {"200": 10},
        "redirections": 0, "sitemap": 10, "mots_median": 300, "profondeur_max": 2, "problemes": {},
        "pages_par_gravite": {"haute": 0, "moyenne": 0, "basse": 0}}
def voyant(nom, **r):
    d = Path(sys.argv[1]) / nom / "seo"
    d.mkdir(parents=True)
    (d / "resume.json").write_text(json.dumps({**base, **r}), encoding="utf-8")
    s = Synthese(d.parent)
    s.referencement()
    return s.voyants[-1][1], s.voyants[-1][3]
ancien, zero = voyant("ancien"), voyant("zero", codes={"429": 10}, pages_obtenues=0, maillage_non_evalue=True)
partiel = voyant("partiel", codes={"200": 2, "429": 8}, pages_obtenues=2, pages_non_demandees=5, maillage_non_evalue=True)
ok = ancien[0] == "vert" and zero[0] == "gris" and partiel[0] == "orange" and "2 pages analysées sur 15 connues" in partiel[1]
print(f"{'OK' if ok else 'ÉCHEC':<10} synthèse, voyant du référencement : ancien {ancien[0]}, aucune page {zero[0]}, partiel {partiel[0]} ({partiel[1]})")
sys.exit(0 if ok else 1)
PY
if [ "$AUDIT_SEUL" = 0 ]; then
  for suite in reprise signature node lanceur; do "$RACINE/tests/$suite.sh" || code=1; done
fi
if [ "$code" -eq 0 ] && [ "$GARDER" = 0 ]; then rm -rf "$TRAVAIL"; else echo "résultats conservés : $TRAVAIL"; fi
exit "$code"
