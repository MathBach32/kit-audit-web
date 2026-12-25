# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Bilan d'un audit : état de chaque outil et ce qui lui manque.

  python3 -m bilan ecrire DOSSIER       → DOSSIER/bilan.json ; état ajouté à chaque outil de manifeste.json
  python3 -m bilan a-reprendre DOSSIER  → outils incomplets ou en échec, un par ligne, dans l'ordre de l'audit

Le code de retour d'un outil ne suffit pas : Unlighthouse finit en code 0 en ayant écarté des pages
refusées par le serveur. Chaque outil est donc jugé sur ses résultats :
  « reussi »    rien ne manque ;
  « incomplet » des résultats, mais des pages ou des mesures manquent (liste dans « manquants ») ;
  « echec »     aucun résultat exploitable, ou code de retour en erreur.
Les outils jamais lancés dans ce dossier n'apparaissent pas.
"""
import csv
import json
import re
import sys
from pathlib import Path

from kit import lire_liste, slug

ORDRE = ["entetes", "seo", "inventaire", "liens", "accessibilite", "lighthouse", "psi", "unlighthouse", "captures"]
REFUS = {"0", "", "429", "503"}   # statuts d'une page refusée ou sans réponse lors de l'exploration


def lire_json(chemin):
    try:
        return json.loads(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def liste(chemin):
    return lire_liste(chemin) if Path(chemin).is_file() else []


def code_page(statut):
    statut = str(statut or "").split(".")[0]
    return f"code {statut}" if statut not in ("", "0") else "sans réponse"


def par_page(d, dossier, formats, extension):
    """Mesures attendues (pages.txt × formats) absentes : [« URL (format) »], nombre attendu, présence d'une mesure."""
    from resume_lighthouse import invalide
    pages = liste(d / dossier / "pages.txt")
    attendues = [(u, f) for u in pages for f in formats]

    def faite(u, f):
        chemin = d / dossier / f"{slug(u)}_{f}.{extension}"
        if not chemin.is_file() or chemin.stat().st_size == 0:
            return False
        return extension != "json" or not invalide(chemin)   # rapport d'erreur : à refaire
    manquants = [f"{u} ({f})" for u, f in attendues if not faite(u, f)]
    return manquants, len(attendues), len(manquants) < len(attendues)


def examiner(d, outil):
    """(manquants, total attendu ou None, présence de résultats exploitables) d'un outil."""
    o = d / outil
    if outil == "entetes":
        r = lire_json(o / "resume.json") or {}
        raison = r.get("accueil_non_obtenu", "")
        # « code 404 », sans explication : la réponse du site lui-même, qu'une reprise ne changerait pas
        return [f"{r['url']} ({raison})"] if raison and not re.fullmatch(r"code [34]\d\d", raison) else [], None, bool(r)
    if outil == "seo":
        try:
            with open(o / "pages.csv", newline="", encoding="utf-8") as f:
                pages = list(csv.DictReader(f))
        except OSError:
            pages = []
        refusees = [f"{p['url']} ({code_page(p.get('statut'))})" for p in pages if str(p.get("statut", "")).split(".")[0] in REFUS]
        # exploration arrêtée par des refus persistants : pages connues jamais demandées (seo_advertools)
        jamais = liste(o / "non_demandees.txt")
        refusees += [f"{u} (jamais demandée : exploration arrêtée)" for u in jamais]
        return refusees, (len(pages) + len(jamais)) or None, bool(liste(d / "urls_html.txt"))
    if outil == "inventaire":
        pages = lire_json(o / "pages_html.json") or {}
        return ([f"{u} ({code_page(i.get('statut'))})" for u, i in pages.items() if str(i.get("statut")) in REFUS],
                len(pages) or None, bool(pages))
    if outil == "liens":
        from liens_resume import a_reverifier
        pages = liste(o / "pages.txt")
        site = (d / "site.txt").read_text(encoding="utf-8").strip() if (d / "site.txt").is_file() else ""
        return ([f"{p} ({raison})" for p, raison in a_reverifier(o, site).items()], len(pages) or None,
                bool(lire_json(o / "lychee.json")))
    if outil == "accessibilite":
        from a11y_resume import manquantes
        r = lire_json(o / "pa11y.json") or {}
        testees = [p for p, res in (r.get("results") or {}).items() if not any("code" not in i for i in res)]
        return (manquantes(o) if (o / "pages.txt").is_file() else [], len(liste(o / "pages.txt")) or None,
                bool(testees or r.get("redirigees")))
    if outil in ("lighthouse", "psi"):
        return par_page(d, outil, ["mobile", "desktop"], "json")
    if outil == "captures":
        return par_page(d, outil, ["ordinateur", "mobile"], "png")
    if outil == "unlighthouse":
        from unlighthouse_resume import mesuree
        r = lire_json(o / "resume.json") or {}
        routes = (lire_json(o / "rapport/ci-result.json") or {}).get("routes") or []
        return liste(o / "non_mesurees.txt"), r.get("pages_demandees") or r.get("pages"), any(mesuree(p) for p in routes)
    return [], None, o.is_dir()


UNITES = {"lighthouse": "mesure", "psi": "mesure", "captures": "capture"}


def decrire(outil, etat, code, manquants, total):
    unite = UNITES.get(outil, "page")
    if etat == "reussi":
        return "complet"
    if manquants:
        n, s = len(manquants), "s" if len(manquants) > 1 else ""
        return f"{n} {unite}{s}{f' sur {total}' if total else ''} manquante{s}"
    return f"aucun résultat exploitable (code {code})" if code not in (None, 0) else "aucun résultat exploitable"


def bilan(dossier):
    d = Path(dossier)
    codes = {o["outil"]: o.get("code") for o in (lire_json(d / "manifeste.json") or {}).get("outils", [])
             if isinstance(o, dict) and "outil" in o}
    outils = {}
    for outil in ORDRE:
        if outil not in codes and not (d / outil).is_dir():
            continue
        code = codes.get(outil)
        manquants, total, resultats = examiner(d, outil)
        if not resultats:
            etat = "echec"
        elif manquants:
            etat = "incomplet"
        elif code not in (None, 0):
            etat = "echec"
        else:
            etat = "reussi"
        outils[outil] = {"etat": etat, "code": code, "total": total, "manquants": manquants,
                         "resume": decrire(outil, etat, code, manquants, total)}
    return {"outils": outils, "a_reprendre": [o for o, b in outils.items() if b["etat"] != "reussi"]}


def ecrire(dossier):
    d = Path(dossier)
    b = bilan(d)
    (d / "bilan.json").write_text(json.dumps(b, ensure_ascii=False, indent=1), encoding="utf-8")
    m = lire_json(d / "manifeste.json")
    if m:
        for o in m.get("outils", []):
            if isinstance(o, dict) and o.get("outil") in b["outils"]:
                e = b["outils"][o["outil"]]
                o.update(etat=e["etat"], manquants=len(e["manquants"]))
        (d / "manifeste.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    for outil, e in b["outils"].items():
        if e["etat"] != "reussi":
            print(f"bilan : {outil} {'incomplet' if e['etat'] == 'incomplet' else 'en échec'} ({e['resume']})")
    if not b["a_reprendre"]:
        print("bilan : tous les outils lancés sont complets")
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "ecrire":
        sys.exit(ecrire(sys.argv[2]))
    if len(sys.argv) == 3 and sys.argv[1] == "a-reprendre":
        print("\n".join(bilan(sys.argv[2])["a_reprendre"]))
        sys.exit(0)
    print(__doc__, file=sys.stderr)
    sys.exit(2)
