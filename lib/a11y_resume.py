# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Prépare la configuration de pa11y-ci et résume ses résultats (moteur axe).

  python3 -m a11y_resume config PAGES.txt SORTIE.json   → configuration (défauts de config/pa11y.json + pages)
  python3 -m a11y_resume echecs DOSSIER                 → pages non testées (erreur d'exécution) de pa11y.json
  python3 -m a11y_resume manquantes DOSSIER             → pages de pages.txt absentes de pa11y.json ou non testées
  python3 -m a11y_resume fusionner DOSSIER [LOT.json…] [--pages PAGES.txt]
                                                        → verse dans pa11y.json (créé s'il manque) les résultats
                                                          des lots, qui remplacent ceux des mêmes pages
                                                          (défaut : pa11y-relance.json) ; --pages : pages
                                                          demandées au lot, pour reconnaître les redirections
  python3 -m a11y_resume resume DOSSIER                 → problemes.csv, regles.csv, resume.json
"""
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from kit import lire_liste, navigateur

RACINE = Path(__file__).resolve().parents[1]
IMPACTS = ["critical", "serious", "moderate", "minor", "", "info"]
IMPACTS_FR = {"critical": "critique", "serious": "grave", "moderate": "modéré", "minor": "mineur", "": "non précisé",
              "info": "à vérifier"}
# Règles qui signalent une limite du test plutôt qu'un défaut : frame-tested = contenu d'une iframe
# (vidéo, publicité, formulaire externe) que axe n'a pas pu analyser ; à vérifier à la main.
# De même, les cas qu'axe n'a pas pu trancher (needsFurtherReview : texte sur une image, éléments
# superposés, flèche décorative) : pa11y les remonte comme des erreurs, ce ne sont pas des défauts
# constatés. lib/pa11y-runner-kit.js y range aussi le contraste d'un texte encore presque transparent
# (masque : il n'apparaît sans doute qu'au défilement).
REGLES_INFORMATIVES = {"frame-tested"}


def configuration(pages, sortie):
    conf = json.loads((RACINE / "config/pa11y.json").read_text(encoding="utf-8"))
    chrome = navigateur()  # sinon Puppeteer lit PUPPETEER_EXECUTABLE_PATH
    if chrome:
        conf["defaults"]["chromeLaunchConfig"]["executablePath"] = chrome
    conf["urls"] = lire_liste(pages)
    Path(sortie).write_text(json.dumps(conf, ensure_ascii=False, indent=1), encoding="utf-8")


def pages_en_echec(dossier):
    r = json.loads((Path(dossier) / "pa11y.json").read_text(encoding="utf-8"))
    return [page for page, res in (r.get("results") or {}).items() if any("code" not in i for i in res)]


def fusionner(dossier, *lots, pages=None):
    """pa11y-ci range les résultats d'une page testée sous l'adresse où le navigateur a fini (pageUrl),
    et ceux d'une page en erreur sous l'adresse demandée. Une page demandée au lot (pages) qui n'y
    figure pas a donc été testée, mais redirigée (HTTP, balise meta refresh, script) : elle est
    notée dans « redirigees » pour ne pas rester à tester indéfiniment."""
    d = Path(dossier)
    try:
        r = json.loads((d / "pa11y.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        r = {}
    resultats = r.setdefault("results", {})
    redirigees = set(r.get("redirigees") or [])
    for lot in lots or [d / "pa11y-relance.json"]:
        donnees = json.loads(Path(lot).read_text(encoding="utf-8"))
        du_lot = donnees.get("results") or {}
        resultats.update(du_lot)
        redirigees -= set(du_lot)
        demandees = lire_liste(pages) if pages else []
        # pa11y-ci compte toutes les pages demandées (total) : sinon le lot est incomplet, rien n'est présumé
        if du_lot and demandees and donnees.get("total") == len(demandees):
            for p in demandees:
                if p not in du_lot:
                    redirigees.add(p)
                    if p in resultats and all("code" not in i for i in resultats[p]):
                        del resultats[p]   # ancienne erreur d'exécution de cette page, testée depuis
    r["redirigees"] = sorted(redirigees)
    r.update(total=len(resultats), passes=sum(1 for v in resultats.values() if not v),
             errors=sum(len(v) for v in resultats.values()))
    (d / "pa11y.json").write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")


def manquantes(dossier):
    """Pages demandées (pages.txt) qui restent à tester : absentes de pa11y.json (et non redirigées)
    ou en échec."""
    d = Path(dossier)
    demandees = lire_liste(d / "pages.txt") if (d / "pages.txt").exists() else []
    try:
        r = json.loads((d / "pa11y.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return demandees
    resultats, redirigees = r.get("results") or {}, set(r.get("redirigees") or [])   # voir fusionner
    echecs = set(pages_en_echec(d))
    return [p for p in demandees if (p not in resultats and p not in redirigees) or p in echecs]


def resume(dossier):
    d = Path(dossier)
    r = json.loads((d / "pa11y.json").read_text(encoding="utf-8"))
    problemes, echecs = [], []
    for page, resultats in (r.get("results") or {}).items():
        for i in resultats:
            if "code" not in i:  # erreur d'exécution (délai, page inaccessible)
                echecs.append({"page": page, "message": i.get("message", str(i))})
                continue
            extra = i.get("runnerExtras") or {}
            a_trancher = i["code"] in REGLES_INFORMATIVES or extra.get("needsFurtherReview")
            impact = "info" if a_trancher else (extra.get("impact") or "")
            problemes.append({"page": page, "regle": i["code"], "impact": impact,
                              "description": extra.get("help") or extra.get("description") or i.get("message", ""),
                              "selecteur": i.get("selector", ""), "extrait": (i.get("context") or "")[:300],
                              "aide": extra.get("helpUrl", "")})
    champs = ["page", "regle", "impact", "description", "selecteur", "extrait", "aide"]
    with open(d / "problemes.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=champs)
        w.writeheader()
        w.writerows(problemes)

    regles = defaultdict(lambda: {"pages": set(), "occurrences": 0})
    for p in problemes:  # une ligne par règle et par gravité : défauts constatés et cas à vérifier à part
        g = regles[(p["regle"], p["impact"])]
        g.update(impact=p["impact"], description=p["description"], aide=p["aide"])
        g["pages"].add(p["page"])
        g["occurrences"] += 1
    tri = sorted(regles.items(), key=lambda kv: (IMPACTS.index(kv[1]["impact"]) if kv[1]["impact"] in IMPACTS else 9, -len(kv[1]["pages"])))
    with open(d / "regles.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["regle", "impact", "pages", "occurrences", "description", "aide"])
        for (code, _), g in tri:
            w.writerow([code, IMPACTS_FR.get(g["impact"], g["impact"]), len(g["pages"]), g["occurrences"], g["description"], g["aide"]])

    pages = set((r.get("results") or {}).keys())
    synthese = {
        "pages_testees": len(pages), "pages_en_echec": len({e["page"] for e in echecs}),
        # un point « à vérifier » n'est pas un défaut constaté
        "pages_sans_probleme": len(pages - {p["page"] for p in problemes if p["impact"] != "info"} - {e["page"] for e in echecs}),
        "problemes": len(problemes), "regles": len({code for code, _ in regles}),
        "par_impact": {IMPACTS_FR[k]: sum(1 for p in problemes if p["impact"] == k) for k in IMPACTS},
        "textes_masques": sum(bool((i.get("runnerExtras") or {}).get("masque")) for l in (r.get("results") or {}).values() for i in l),
        "echecs": echecs,
    }
    (d / "resume.json").write_text(json.dumps(synthese, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{synthese['pages_testees']} page(s), {synthese['problemes']} problème(s) sur {synthese['regles']} règle(s) ; "
          f"par gravité : {synthese['par_impact']} ; {synthese['pages_en_echec']} page(s) non testée(s)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "config":
        configuration(sys.argv[2], sys.argv[3])
    elif len(sys.argv) >= 3 and sys.argv[1] == "echecs":
        for page in pages_en_echec(sys.argv[2]):
            print(page)
    elif len(sys.argv) >= 3 and sys.argv[1] == "manquantes":
        for page in manquantes(sys.argv[2]):
            print(page)
    elif len(sys.argv) >= 3 and sys.argv[1] == "fusionner":
        args = sys.argv[3:]
        pages = None
        if "--pages" in args:
            i = args.index("--pages")
            pages, args = args[i + 1], args[:i] + args[i + 2:]
        fusionner(sys.argv[2], *args, pages=pages)
    elif len(sys.argv) >= 3 and sys.argv[1] == "resume":
        sys.exit(resume(sys.argv[2]))
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
