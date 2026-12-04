# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Résume le rapport jsonExpanded d'Unlighthouse.

  python3 -m unlighthouse_resume DOSSIER
    DOSSIER/rapport/ci-result.json → resume.csv (une ligne par page) et resume.json (moyennes)
    DOSSIER/pages.txt (pages demandées) → non_mesurees.txt : pages qu'Unlighthouse a écartées
    (erreur, page refusée par le serveur ou remplacée par un écran interstitiel)
  python3 -m unlighthouse_resume manquantes DOSSIER
    pages de pages.txt absentes de rapport/ci-result.json, une par ligne
  python3 -m unlighthouse_resume fusionner DOSSIER COMPLEMENT.json
    ajoute à DOSSIER/rapport/ci-result.json les pages mesurées par une reprise (bin/unlighthouse
    --reprendre) et recalcule les moyennes ; le rapport consultable n'est pas modifié
"""
import csv
import json
import sys
import urllib.parse
from pathlib import Path

from kit import lire_liste


def note(c):
    return round(c["score"] * 100) if c and c.get("score") is not None else ""


def valeur(m, diviseur=1, chiffres=2):
    return round(m["numericValue"] / diviseur, chiffres) if m and m.get("numericValue") is not None else ""


def fusionner(dossier, complement):
    principal_ = Path(dossier) / "rapport/ci-result.json"
    r = json.loads(principal_.read_text(encoding="utf-8"))
    nouvelles = [p for p in json.loads(Path(complement).read_text(encoding="utf-8")).get("routes") or [] if mesuree(p)]
    chemins = {cle(p["path"]) for p in nouvelles}
    r["routes"] = [p for p in r.get("routes") or [] if cle(p["path"]) not in chemins] + nouvelles
    resume = r.setdefault("summary", {})
    # catégories et métriques : celles du résumé, plus celles qui n'apparaissent que dans les nouvelles pages
    for cle_cat in {*resume.setdefault("categories", {}), *(c for p in nouvelles for c in p.get("categories") or {})}:
        notes = [n for p in r["routes"] if (n := ((p.get("categories") or {}).get(cle_cat) or {}).get("score")) is not None]
        moyenne = round(sum(notes) / len(notes), 2) if notes else None
        resume["categories"].setdefault(cle_cat, {}).update(scores=notes, averageScore=moyenne, score=moyenne)
    for cle_m in {*resume.setdefault("metrics", {}), *(m for p in nouvelles for m in p.get("metrics") or {})}:
        valeurs = [v for p in r["routes"] if (v := ((p.get("metrics") or {}).get(cle_m) or {}).get("numericValue")) is not None]
        resume["metrics"].setdefault(cle_m, {}).update(numericValues=valeurs,
                                                       averageNumericValue=sum(valeurs) / len(valeurs) if valeurs else None)
    notes = [p["score"] for p in r["routes"] if p.get("score") is not None]
    resume["score"] = round(sum(notes) / len(notes), 2) if notes else None
    principal_.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    print(f"{len(nouvelles)} page(s) ajoutée(s) au relevé d'Unlighthouse")
    return 0


def chemin(url):
    p = urllib.parse.urlsplit(url)
    return (p.path or "/") + ("?" + p.query if p.query else "")


def cle(chemin_):
    """Chemin comparable, quelle que soit l'écriture d'Unlighthouse : décodé, sans barre finale."""
    c = urllib.parse.unquote(chemin_ or "/")
    return c.rstrip("/") or "/"


def mesuree(route):
    """Page réellement mesurée : au moins une note de catégorie."""
    return any((c or {}).get("score") is not None for c in (route.get("categories") or {}).values())


def manquantes(dossier):
    """Pages demandées (pages.txt) absentes de rapport/ci-result.json."""
    d = Path(dossier)
    demandees = lire_liste(d / "pages.txt") if (d / "pages.txt").exists() else []
    try:
        mesurees = {cle(p["path"]) for p in json.loads((d / "rapport/ci-result.json").read_text(encoding="utf-8"))["routes"]
                    if mesuree(p)}
    except (OSError, ValueError, KeyError):
        return demandees
    return [u for u in demandees if cle(chemin(u)) not in mesurees]


def principal(dossier):
    d = Path(dossier)
    r = json.loads((d / "rapport/ci-result.json").read_text(encoding="utf-8"))
    with open(d / "resume.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["chemin", "global", "perf", "acces", "bonnes_pratiques", "referencement", "lcp_s", "cls", "tbt_ms"])
        for p in r["routes"]:
            c, m = p.get("categories") or {}, p.get("metrics") or {}
            w.writerow([p["path"], note(p), note(c.get("performance")), note(c.get("accessibility")),
                        note(c.get("best-practices")), note(c.get("seo")),
                        valeur(m.get("largest-contentful-paint"), 1000), valeur(m.get("cumulative-layout-shift"), 1, 3),
                        valeur(m.get("total-blocking-time"), 1, 0)])
    mesurees = {cle(p["path"]) for p in r["routes"] if mesuree(p)}
    demandees = lire_liste(d / "pages.txt") if (d / "pages.txt").exists() else []
    # une seule page demandée : Unlighthouse a exploré le site lui-même, rien à comparer
    non_mesurees = [u for u in demandees if cle(chemin(u)) not in mesurees] if len(demandees) > 1 else []
    (d / "non_mesurees.txt").write_text("".join(u + "\n" for u in non_mesurees), encoding="utf-8")
    categories = r["summary"]["categories"]
    lcp = r["summary"]["metrics"].get("largest-contentful-paint", {}).get("averageNumericValue")
    resume = {
        "pages": len(r["routes"]), "pages_demandees": len(demandees) if len(demandees) > 1 else None,
        "non_mesurees": len(non_mesurees),
        "moyennes": {k: round(v["averageScore"] * 100) for k, v in categories.items() if v.get("averageScore") is not None},
        "lcp_moyen_s": round(lcp / 1000, 2) if lcp is not None else None,
    }
    (d / "resume.json").write_text(json.dumps(resume, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{resume['pages']} page(s) mesurée(s)" + (f" sur {len(demandees)}" if resume["pages_demandees"] else "")
          + f" ; moyennes : {resume['moyennes']} ; LCP moyen : {resume['lcp_moyen_s']} s")
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "manquantes":
        print("".join(u + "\n" for u in manquantes(sys.argv[2])), end="")
        sys.exit(0)
    if len(sys.argv) == 4 and sys.argv[1] == "fusionner":
        sys.exit(fusionner(sys.argv[2], sys.argv[3]))
    sys.exit(principal(sys.argv[1] if len(sys.argv) > 1 else "."))
