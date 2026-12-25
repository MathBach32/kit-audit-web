# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Contrôles des fonctions du kit une à une, sans site témoin ni navigateur, sur le poste seul (une trentaine de secondes).

  python3 tests/unites.py [MOTIF]     (MOTIF : ne lance que les contrôles dont le nom le contient)

Chaque fonction controle_* renvoie la liste de ses erreurs, vide si tout est conforme. Lancé aussi par
tests/verifier.sh. Code de retour : 0 si conforme.
"""
import base64
import contextlib
import csv
import hashlib
import http.server
import io
import itertools
import json
import logging
import os
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import types
import unittest.mock
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "lib"))
os.environ["PATH"] = f"{RACINE}/.venv/bin:{Path.home()}/.local/bin:{os.environ['PATH']}"
os.environ["PYTHONPATH"] = str(RACINE / "lib")   # pour Scrapy et les programmes lancés par les contrôles

import a11y_resume  # noqa: E402
import bilan  # noqa: E402
import diagnostic  # noqa: E402
import entetes_releve  # noqa: E402
import entetes_resume  # noqa: E402
import inventaire  # noqa: E402
import kit  # noqa: E402
import liens_resume  # noqa: E402
import seo_advertools  # noqa: E402
import signature  # noqa: E402
import synthese  # noqa: E402
from kit import est_page, lire_liste  # noqa: E402

B = "http://127.0.0.1:9"   # jamais demandée ; lychee écarte d'office les domaines .example et .test
AGISSENT = [f"{B}{c}" for c in (
    "/buy/55372874744186:1?ucp/version=2026-08-25", "/cart/55372874744186:1,56982383591802:2", "/cart/123%3A1",
    "/cart/add?id=1", "/cart/add.js", "/fr/cart/add", "/cart/change?line=1&quantity=0", "/cart/clear", "/checkout/cart/add/product/3/",
    "/?add-to-cart=12", "/boutique/?orderby=price&add-to-cart=12", "/panier/?remove_item=ab12&_wpnonce=1", "/?wc-ajax=add_to_cart",
    "/checkout-link/?products=12:1", "/panier?add=1&id_product=3&token=x", "/panier?update=1&op=up&id_product=3", "/panier?id_product=3&delete=1",
    "/?edd_action=add_to_cart&download_id=4", "/account/logout", "/customer/account/logout/", "/mon-compte/customer-logout/",
    "/?mylogout=", "/wp-login.php?action=logout&_wpnonce=1", "/user/logout?token=x", "/index.php?option=com_users&task=user.logout")]
PAGES = [f"{B}{c}" for c in (
    "/", "/cart", "/cart/", "/panier", "/checkout/", "/collections/all?page=2", "/products/buy-1-get-1", "/blogs/infos/cart/additions",
    "/account/login", "/mon-compte/", "/?p=12", "/blog/add-to-cart-ou-acheter/", "/search?q=add", "/a/buy/12", "/pages/logout-info",
    "/infos?update=1", "/liste?add=1&page=2", "/module?id_product=3")]


def gardees_par_lychee(liens, motifs):
    """Liens d'une page que lychee vérifierait, motifs écartés, avec le moteur d'expressions de Rust (--dump : sans les demander)."""
    with tempfile.TemporaryDirectory() as d:
        page = Path(d) / "page.html"
        page.write_text("".join(f'<link rel="alternate" href="{u.replace("&", "&amp;")}">' for u in liens), encoding="utf-8")
        r = subprocess.run(["lychee", "--config", str(RACINE / "config/lychee.toml"), "--dump",
                            *(x for m in motifs for x in ("--exclude", m)), str(page)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise RuntimeError(f"lychee --dump : code {r.returncode}, {r.stderr.strip()[:200]}")
    return {l.split(" ")[0] for l in r.stdout.splitlines()}


def controle_adresses_action():
    """Une adresse qui agit dès qu'on l'ouvre est écartée partout : listes de pages, exploration, lychee, Unlighthouse."""
    erreurs = []
    exclue = seo_advertools.re.compile(seo_advertools.exclusions())
    for u in AGISSENT:
        if est_page(u):
            erreurs.append(f"prise pour une page : {u}")
        if not exclue.search(u):
            erreurs.append(f"non exclue de l'exploration : {u}")
    for u in PAGES:
        if not est_page(u) or exclue.search(u):
            erreurs.append(f"page ordinaire écartée : {u}")
    reseau = "https://www.facebook.com/page"   # écartée par config/lychee.toml, que les --exclude complètent sans la remplacer
    vus = gardees_par_lychee([reseau, *AGISSENT, *PAGES], lire_liste(RACINE / "config/adresses_action.txt"))
    erreurs += [f"non exclue de lychee : {u}" for u in [reseau, *AGISSENT] if u in vus]
    erreurs += [f"page ordinaire écartée de lychee : {u}" for u in PAGES if u not in vus]
    # Unlighthouse ne compare que le chemin et ses paramètres, avec le moteur de JavaScript
    script = ("const c = (await import(process.argv[1])).default.scanner.exclude; const l = JSON.parse(process.argv[2]);"
              "console.log(JSON.stringify(l.filter(u => c.some(m => m.test(u)))))")
    chemins = [u.removeprefix(B) for u in AGISSENT + PAGES]
    r = subprocess.run(["node", "--input-type=module", "-e", script, str(RACINE / "config/unlighthouse.config.mjs"), json.dumps(chemins)],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if r.returncode or json.loads(r.stdout) != chemins[:len(AGISSENT)]:
        erreurs.append(f"Unlighthouse : code {r.returncode}, écartées {r.stdout.strip()} {r.stderr.strip()[:200]}")
    return erreurs


def resumer(dossier, **cartes):
    """liens_resume sur un relevé de lychee fabriqué : (resume.json, liens cassés, à vérifier)."""
    d = Path(dossier)
    (d / "lychee.json").write_text(json.dumps({"total": 9, "unique": 9, "redirects": 0, **cartes}), encoding="utf-8")
    sortie, sys.stdout = sys.stdout, open(os.devnull, "w")
    try:
        liens_resume.principal(d, B + "/")
    finally:
        sys.stdout.close()
        sys.stdout = sortie
    return (json.loads((d / "resume.json").read_text(encoding="utf-8")),
            *([l["lien"] for l in csv.DictReader(open(d / f, encoding="utf-8"))] for f in ("liens_casses.csv", "a_verifier.csv")))


def lien(url, code=None, texte=""):
    return {"url": url, "status": {"text": texte, **({"code": code} if code else {})}}


def controle_resume_sans_adresses_action():
    """Relevé d'une version antérieure, qui ouvrait les adresses d'achat (403, 429) : ni cassées, ni à vérifier, ni
    comptées comme un blocage ; relevé actuel : écartées par lychee, comptées à part. Page dont l'adresse contient une espace,
    que lychee échappe : une seule page."""
    p = B + "/produit"
    refusees = [lien(f"{B}/buy/{n}:1", 429) for n in range(5)]
    with tempfile.TemporaryDirectory() as d:
        r, casses, verifier = resumer(d, error_map={p: [lien(AGISSENT[0], 403), lien(B + "/absente", 404), *refusees]})
        (Path(d) / "pages_non_verifiees.txt").write_text(f"{AGISSENT[3]}\n{B}/mes photos\n", encoding="utf-8")
        a_revoir = [*liens_resume.a_reverifier(d, B + "/")]
        ancien = (casses, verifier, r["adresses_action"], a_revoir) == ([B + "/absente"], [], 0, [B + "/mes photos"])
        r, casses, verifier = resumer(d, excluded_map={p: [lien(AGISSENT[0]), lien("https://www.facebook.com/x")]})
        actuel = (casses, verifier, r["adresses_action"], r["pages_non_verifiees"]) == ([], ["https://www.facebook.com/x"], 1, a_revoir)
        resumer(d, error_map={B + "/page%20deux?b=1&a=2": [lien(f"{B}/{n}", 429) for n in range(9)]})
        avant = [*liens_resume.a_reverifier(d, B + "/")]
        (Path(d) / "pages_reverifiees.txt").write_text(B + "/page deux?b=1&a=2\n", encoding="utf-8")
        apres = [*liens_resume.a_reverifier(d, B + "/")]
        actuel = actuel and (avant, apres) == ([*a_revoir, B + "/page%20deux?b=1&a=2"], a_revoir)
    return ([] if ancien else [f"ancien relevé : {casses}, {verifier}, {a_revoir}"]) + ([] if actuel else [f"relevé actuel : {casses}, {verifier}, {r}, {avant}, {apres}"])


def controle_redirection_vers_une_action():
    """Adresse que l'exploration a vue rediriger, même en deux temps, vers un ajout au panier : écartée de lychee, qui suit les
    redirections, sous toutes les écritures des pages, notées par l'exploration ou, avant elle (version antérieure du kit),
    par l'inventaire ; jamais reprise comme page ; comptée avec les autres. Les adresses voisines sont vérifiées."""
    from w3lib.url import safe_url_string   # écriture que Scrapy donne d'un lien
    panier, commune = B + "/cart/add?id=1", seo_advertools.normaliser
    promo = [B + "/promo", B + "/promo#details", B + "/promo?"]
    ecrites = [B + c for c in ("/offre?z=(1)&b=1,2", "/offre?q=mot%20cle#haut", "/%c3%a9t%c3%a9?q=[a|b]^{c}", "/été 1/", "/offre?x",
                               "/lot[1]{2}`3|4^5?z=[1]{2}`3|4^5\\6'7&a=1", "/lot]1")]
    voisines = [B + c for c in ("/ancienne", "/promo-2027", "/promo?x=1", "/offre?z=(1)&b=1", "/offre", "/lot")]
    erreurs = []
    with tempfile.TemporaryDirectory() as d:
        dossier = _dossier(d, "liens")
        for source in ("", "exploration", "inventaire"):   # sans aucune, les écritures des pages ne sont pas connues
            champs = ["adresse", "vers", "destination_finale"] + ["ecritures"] * (source == "exploration")
            lignes = [*({"adresse": commune(u), "vers": panier, "destination_finale": panier, "ecritures": safe_url_string(u).split("#")[0]} for u in ecrites),
                      {"adresse": B + "/promo", "vers": commune(ecrites[0]), "destination_finale": panier, "ecritures": ""},
                      {"adresse": B + "/ancienne", "vers": B + "/nouvelle", "destination_finale": B + "/nouvelle", "ecritures": B + "/ancienne"}]
            inventaire.ecrire_csv(_dossier(d, "seo") / "redirections.csv", lignes, champs)
            if source == "inventaire":
                inventaire.ecrire_csv(_dossier(d, "inventaire") / "liens.csv", [{"cible": inventaire.absolue(u, B + "/")} for u in ecrites + voisines], ["cible"])
            r = subprocess.run(["python", "-m", "liens_resume", "redirections", str(dossier)], capture_output=True, text=True)
            vus = gardees_par_lychee(promo + voisines + ecrites * bool(source), r.stdout.splitlines())
            if vus != set(voisines):
                erreurs.append(f"écritures de « {source} » : lychee vérifierait {sorted(vus)} ({r.stderr[:200]})")
        # début commun qui s'arrête au milieu d'un signe échappé (%5B, %5D) ; port par défaut, que lychee retire
        for lot, autres in (([B + "/lot?a=[1", B + "/lot?a=]1"], []),
                            (["http://127.0.0.1:80/lot", "https://127.0.0.1:443/lot?b=1&a=1"], ["http://127.0.0.1/lot", "https://127.0.0.1/lot?a=1&b=1"])):
            inventaire.ecrire_csv(Path(d) / "seo/redirections.csv", [{"adresse": commune(u), "vers": panier, "destination_finale": "", "ecritures": safe_url_string(u)} for u in lot],
                                  ["adresse", "vers", "destination_finale", "ecritures"])
            vus = gardees_par_lychee([*lot, B + "/lot"], liens_resume.motifs_redirigees(dossier))
            pages = liens_resume.sans_action([*lot, *autres, B + "/lot"], dossier)
            if vus != {B + "/lot"} or pages != [B + "/lot"]:
                erreurs.append(f"{lot} : lychee vérifierait {sorted(vus)}, pages gardées {pages}")
        inventaire.ecrire_csv(Path(d) / "seo/redirections.csv", lignes, champs)
        exclus = [lien(ecrites[0]), lien(B + "/%C3%A9t%C3%A9%201/"), lien(panier), lien("https://www.facebook.com/x")]
        lu, casses, verifier = resumer(dossier, excluded_map={B + "/": exclus})
        if (lu["adresses_action"], casses, verifier) != (3, [], ["https://www.facebook.com/x"]):
            erreurs.append(f"résumé : {lu['adresses_action']}, {casses}, {verifier}")
        # pages à reprendre : refusées avant que l'exploration les voie rediriger, ou dont les liens ont été refusés
        (dossier / "pages_non_verifiees.txt").write_text(f"{B}/promo\n{ecrites[3]}\n{panier}\n{B}/contact\n", encoding="utf-8")
        resumer(dossier, error_map={p: [lien(f"{B}/{n}", 429) for n in range(9)] for p in (ecrites[4], panier, B + "/ancienne")})
        if [*liens_resume.a_reverifier(dossier, B + "/")] != [B + "/contact", B + "/ancienne"]:
            erreurs.append(f"pages à reprendre : {[*liens_resume.a_reverifier(dossier, B + '/')]}")
    return erreurs


@contextlib.contextmanager
def expression_ajoutee(motif):
    """Fait croire à lib/liens_resume.py que config/adresses_action.txt contient aussi motif."""
    d_origine = liens_resume.adresses_action
    liens_resume.adresses_action = lambda: re.compile(f"{d_origine().pattern}|{motif}")
    try:
        yield
    finally:
        liens_resume.adresses_action = d_origine


def controle_expression_ajoutee_aux_adresses_action():
    """Adresse qui mène au panier : elle n'a plus son propre motif quand une expression ajoutée la désigne, mais seulement si
    celle-ci l'écarte sous toutes les écritures que lychee peut lire (ancre, « ? » final, crochets échappés ou non)."""
    erreurs = []
    for ecrite, variantes, expressions in (
            ("/promo/12", ("", "#avis", "?"), {"/promo/": 0, "/promo/[0-9]+([?#]|$)": 0, "/promo/[0-9]+$": 1, "/promo/[0-9]+(#|$)": 1, "/autre/": 1}),
            ("/ajout?o[id]=1", ("", "#avis"), {"/ajout[?]": 0, r"/ajout[?]o(\[|%5B)id(\]|%5D)=[0-9]+([&#]|$)": 0, "/ajout[?]o%5Bid%5D=": 1, r"/ajout[?]o\[id\]=": 1,
                                                  r"/ajout[?]o(\[|%5B)id(\]|%5D)=[0-9]+$": 1})):
        with tempfile.TemporaryDirectory() as d:
            inventaire.ecrire_csv(_dossier(d, "seo") / "redirections.csv", [{"adresse": seo_advertools.normaliser(B + ecrite), "vers": B + "/cart/add?id=1"}],
                                  ["adresse", "vers", "destination_finale"])
            for expression, attendus in expressions.items():
                with expression_ajoutee(expression):
                    motifs = liens_resume.motifs_redirigees(_dossier(d, "liens"))
                vus = gardees_par_lychee([B + ecrite + v for v in variantes] + [B + "/temoin"], [expression, *motifs])
                if len(motifs) != attendus or vus != {B + "/temoin"}:
                    erreurs.append(f"{expression} : {len(motifs)} motif(s), lychee vérifierait {sorted(vus)}")
    return erreurs


def controle_releve_des_liens_sans_panier():
    """bin/liens de bout en bout, en reprise, sur un serveur local : ni le lien ni la page que l'exploration a vus mener au panier
    ne sont ouverts. Une adresse d'achat par produit : écartées ensemble, dans la limite de ce que lychee accepte ; au-delà,
    arrêt avant d'ouvrir quoi que ce soit."""
    def reponse(chemin, requete):
        if chemin.startswith(("/acheter", "/promo")):
            return 302, {"Location": "/cart/add?id=1"}, b""
        corps = {"/": b'<a href="/ok">a</a> <a href="/acheter?z=1&amp;b=2">b</a>', "/ok": b"ok"}.get(chemin)
        return (200, {"Content-Type": "text/html; charset=utf-8"}, corps) if corps else (404, {}, b"")

    erreurs = []
    with serveur(reponse) as (port, recus), tempfile.TemporaryDirectory() as d:
        racine = f"http://127.0.0.1:{port}"

        def relever(adresses):   # (code de retour, dernier message, chemins demandés)
            recus.clear()
            inventaire.ecrire_csv(_dossier(d, "seo") / "redirections.csv", [
                {"adresse": seo_advertools.normaliser(u), "vers": racine + "/cart/add?id=1", "destination_finale": "", "ecritures": u} for u in adresses],
                ["adresse", "vers", "destination_finale", "ecritures"])
            r = subprocess.run([str(RACINE / "bin/liens"), racine + "/", "--dossier", d, "--reprendre"], stdin=subprocess.DEVNULL, capture_output=True, text=True)
            return r.returncode, r.stderr.strip(), {c for c, _ in recus}

        dossier = _dossier(d, "liens")
        (dossier / "pages.txt").write_text(f"{racine}/\n{racine}/promo\n", encoding="utf-8")
        (dossier / "pages_non_verifiees.txt").write_text(f"{racine}/\n{racine}/promo\n", encoding="utf-8")
        (dossier / "lychee.json").write_text(json.dumps({"total": 0, "unique": 0, "redirects": 0, "error_map": {racine + "/": [lien(racine + "/ok", 429)]}}), encoding="utf-8")
        menent = [racine + "/acheter?z=1&b=2", racine + "/promo"]
        code, dit, demandes = relever(menent)
        if code or "/ok" not in demandes or [c for c in demandes if c.startswith(("/acheter", "/promo", "/cart"))]:
            erreurs.append(f"reprise : code {code}, {sorted(demandes)}, {dit[-300:]}")
        jeton = lambda n: hashlib.sha256(str(n).encode()).hexdigest()
        n = liens_resume.VOLUME_MOTIFS // 160   # deux écritures par adresse, aucune partie commune : le pire cas pour lychee
        produits = [f"{racine}/acheter?n={i}&jeton={jeton(i)}" for i in range(2 * n)]
        (dossier / "pages_non_verifiees.txt").write_text(f"{racine}/\n", encoding="utf-8")
        code, dit, demandes = relever(menent + produits[:n])
        motifs = liens_resume.motifs_redirigees(dossier)
        volume, vus = sum(map(len, motifs)), gardees_par_lychee([racine + "/ok", *produits[:n]], motifs)
        if code or "/ok" not in demandes or not 0.9 * liens_resume.VOLUME_MOTIFS < volume <= liens_resume.VOLUME_MOTIFS or vus != {racine + "/ok"}:
            erreurs.append(f"{n} adresses, {volume} signes : code {code}, {sorted(demandes)}, {len(vus)} gardées, {dit[-300:]}")
        code, dit, demandes = relever(menent + produits)
        if not code or "/ok" in demandes or "config/adresses_action.txt" not in dit or f" {2 * n + 2} adresses " not in dit:
            erreurs.append(f"{2 * n} adresses : code {code}, {sorted(demandes)}, {dit[-300:]}")
        with expression_ajoutee("/acheter[?]"):   # conseil du message suivi
            motifs = liens_resume.motifs_redirigees(dossier)
        if len(motifs) != 1 or "/promo" not in motifs[0]:
            erreurs.append(f"expression ajoutée : encore {len(motifs)} motifs")
    return erreurs


def controle_listes_de_pages():
    """Liste donnée par --pages, gardée d'une version antérieure ou complétée en reprise : ni adresse qui agit, ni adresse que
    l'exploration a vue y mener, ni fichier ; elles ne prennent pas la place d'une page dans --max. Fichier de Windows ou sans
    aucune adresse : lu sans rien perdre ni rien annoncer d'écarté."""
    accueil, action, contact, nouvelle, offre = (B + c for c in ("/", "/cart/add?id=1", "/contact", "/nouvelle", "/offre?b=2&a=1"))
    cas = [   # fonction, reprise, --max, pages données ou gardées, pages trouvées depuis → pages retenues, dont nouvelles, écartées
        ("pages_a_auditer", "", "", [action, accueil, B + "/agents.md", contact], [], [accueil, contact], [], [action, B + "/agents.md"]),
        ("pages_a_auditer", "1", "", [accueil, action], [B + "/?add-to-cart=3", nouvelle], [accueil, nouvelle], [nouvelle], [action]),
        ("pages_a_auditer", "1", "2", [accueil, action], [nouvelle, contact], [accueil, nouvelle], [nouvelle], [action]),
        ("pages_a_auditer", "", "1", [action, contact, accueil], [], [contact], [], [action]),
        ("pages_types", "", "", [accueil, offre, contact], [], [accueil, contact], [], [offre]),
        ("pages_types", "1", "", [contact, action], [], [contact], [], [action]), ("pages_types", "", "", [action], [], [accueil], [], [action]),
        ("pages_a_auditer", "", "", ["\ufeff" + accueil + "\r", "# note\r", "\r", f"  {contact} \r"], [], [accueil, contact], [], []),
        ("pages_types", "", "", ["\ufeff# rien", "  # rien"], [], [accueil], [], []), ("pages_a_auditer", "", "", ["# rien"], [], [accueil], [], [])]
    script = ('. "$1/lib/commun.sh"; SITE_URL="$2"; shift 2; while [ $# -gt 0 ]; do DOSSIER_AUDIT="$1"; SORTIE="$1/outil"; REPRISE="$3"; OPTS=()\n'
              '[ -n "$REPRISE" ] || OPTS[--pages]="$1/liste.txt"; [ -z "$4" ] || OPTS[--max]="$4"\n'
              '$2 > "$1/chemin.txt" 2> "$1/journal.txt"; shift 4; done')
    erreurs = []
    with tempfile.TemporaryDirectory() as d:
        arguments = []
        for n, (fonction, reprise, maxi, liste, apparues, *_) in enumerate(cas):
            _dossier(d, str(n), "outil")
            inventaire.ecrire_csv(_dossier(d, str(n), "seo") / "redirections.csv", [
                {"adresse": seo_advertools.normaliser(offre), "vers": action, "destination_finale": ""}], ["adresse", "vers", "destination_finale"])
            for nom, lignes in (("outil/pages.txt" if reprise else "liste.txt", liste), (".pages-apparues", apparues)):
                (Path(d) / str(n) / nom).write_text("".join(l + "\n" for l in lignes), encoding="utf-8", newline="")
            arguments += [f"{d}/{n}", fonction, reprise, maxi]
        subprocess.run(["bash", "-c", script, "-", str(RACINE), accueil, *arguments], stdin=subprocess.DEVNULL, check=True)
        for n, (fonction, reprise, maxi, _, _, attendues, nouvelles, ecartees) in enumerate(cas):
            lire = lambda nom: (Path(d) / str(n) / nom).read_text(encoding="utf-8").splitlines() if (Path(d) / str(n) / nom).exists() else []
            vues = (lire("outil/pages.txt"), lire("outil/pages-nouvelles.txt"),
                    [u for l in lire("journal.txt") if "écartée(s)" in l for u in l.partition(" : ")[2].split()])
            if vues != (attendues, nouvelles, ecartees) or lire("chemin.txt") != [f"{d}/{n}/outil/pages.txt"]:
                erreurs.append(f"cas {n} ({fonction}, reprise « {reprise} », max « {maxi} ») : {vues}, {lire('journal.txt')}")
        windows = Path(d) / "windows.txt"
        windows.write_text("\ufeffune\r\n  # note\r\n\r\n deux mots \r\n", encoding="utf-8", newline="")
        if lire_liste(windows) != ["une", "deux mots"]:
            erreurs.append(f"fichier de Windows : {lire_liste(windows)}")
        fins = [windows]   # dernière ligne non terminée : lue comme les autres (bin/liens lit ainsi ses exclusions)
        for n, texte in enumerate(("une\ndeux mots", "une\n\n  deux mots  ", "une\ndeux mots\n# fin", "# début\nune\ndeux mots\n  ")):
            fins.append(Path(d) / f"fin{n}.txt")
            fins[-1].write_text(texte, encoding="utf-8")
        r = subprocess.run(["bash", "-c", '. "$1/lib/commun.sh"; shift; for f; do pages_restantes "$f"; done', "-", str(RACINE), *map(str, fins)],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        if r.stdout != "une\ndeux mots\n" * len(fins):
            erreurs.append(f"dernière ligne non terminée : {r.stdout!r}")
    return erreurs


def controle_adresses_inhabituelles():
    """Accent, espace, nom d'hôte accentué : demandés comme par un navigateur. Adresse impossible (code court ou modèle resté dans la
    page) : pas de réponse, sans arrêter le relevé."""
    echappees = {"http://café.example/é t/%C3%A9?q=à b&r=[1]%20#fin é": "http://café.example/%C3%A9%20t/%C3%A9?q=%C3%A0%20b&r=[1]%20#fin%20%C3%A9",
                 "https://x.example": "https://x.example", "https://é.example?q=é": "https://é.example?q=%C3%A9", "/é": "/%C3%A9", "#": "#"}
    lues = {u: kit.echapper(u) for u in echappees}
    erreurs = [] if lues == echappees else [f"échappées : {lues}"]
    impossibles = ["#", "http://[url]/", "http://[url]/a.jpg", "/seule", "", "image.jpg"]
    lues = [(kit.recuperer(u)[0], est_page(u), kit.domaine(u)) for u in impossibles]
    if lues != [(0, False, "")] * len(impossibles):
        erreurs.append(f"impossibles : {lues}")
    with serveur(lambda chemin, requete: (200, {}, chemin.encode())) as (port, _):
        lu = kit.recuperer(f"http://127.0.0.1:{port}/été 1.jpg?q=a b")
    return erreurs + ([] if (lu[0], lu[2]) == (200, b"/%C3%A9t%C3%A9%201.jpg?q=a%20b") else [f"demandée : {lu[:3]}"])


def controle_liens_formulaires_et_robots():
    """Adresse d'envoi d'un formulaire, refus d'un autre site au robot : à vérifier, pas cassés. Restent cassés : une
    vraie 404, un refus du site à ses propres pages, une adresse de formulaire visée aussi par un lien ou ouverte en GET, ou
    dont le serveur ne répond pas, un fichier absent d'un hébergement de fichiers (403 pour tout le monde)."""
    erreurs = []
    p, q = B + "/produit", B + "/autre"
    injoignable, fichier = "https://formulaire.invalid/envoi", "https://seau.s3.eu-west-3.amazonaws.com/notice.pdf"
    en_erreur = [lien(injoignable), lien(fichier, 403), lien("https://faux-amazonaws.com/x", 403), lien(B + "/localization", 404), lien(B + "/contact#formulaire", 404), lien(B + "/recherche", 404), lien(B + "/commande", 405),
                 lien(B + "/envoi/%C3%A9t%C3%A9?b=2&a=1", 404), lien(B + "/compte", 403), lien("http://127.0.0.2/compte", 406), lien("http://127.0.0.2/prive", 401), lien("http://127.0.0.2/perdue", 404)]
    cartes = {"error_map": {p: [{**l, "status": {**l["status"], "text": "Rejected status code: refusé"}} for l in en_erreur],
                            q: [{**l, "status": {**l["status"], "text": "Error (cached)"}} for l in en_erreur]}}
    with tempfile.TemporaryDirectory() as d:
        dossier = Path(d) / "liens"
        dossier.mkdir()
        _, casses, verifier = resumer(dossier, **cartes)   # bin/liens lancé seul : pas d'inventaire, rien de présumé
        if B + "/localization" not in casses or verifier.count("http://127.0.0.2/compte") != 2:
            erreurs.append(f"sans inventaire : cassés {casses}, à vérifier {verifier}")
        inventaire.ecrire_csv(_dossier(d, "inventaire") / "formulaires.csv", [
            {"page": p, "adresse": a, "methode": m} for a, m in ((B + "/localization", "POST"), (B + "/contact", "POST"), (B + "/recherche", "GET"),
                                                                 (B + "/commande", "POST"), (injoignable, "POST"), (B + "/envoi/été?b=2&a=1", "POST"))],
            ["page", "adresse", "methode"])
        inventaire.ecrire_csv(Path(d) / "inventaire/liens.csv", [{"source": q, "cible": B + "/commande"}], ["source", "cible"])
        r, casses, verifier = resumer(dossier, **cartes)
        attendus = {B + "/recherche", B + "/commande", B + "/compte", "http://127.0.0.2/perdue", injoignable, fichier}
        a_verifier = {B + "/localization", B + "/contact#formulaire", B + "/envoi/%C3%A9t%C3%A9?b=2&a=1", "http://127.0.0.2/compte", "http://127.0.0.2/prive", "https://faux-amazonaws.com/x"}
        if set(casses) != attendus or set(verifier) != a_verifier or r["liens_casses"] != 6 or r["a_verifier_navigateur"] != 6:
            erreurs.append(f"cassés {sorted(set(casses))}, à vérifier {sorted(set(verifier))}")
        if r["a_verifier_par_famille"].get(liens_resume.FORMULAIRE) != 3:
            erreurs.append(f"familles : {r['a_verifier_par_famille']}")
        with open(dossier / "liens_casses.csv", encoding="utf-8") as f:
            details = {l["detail"] for l in csv.DictReader(f)}
        if details != {"Rejected status code: refusé"}:
            erreurs.append(f"détails : {details}")
        # synthèse : une ligne par lien, même pour un relevé d'une version antérieure aux détails différents
        texte = (dossier / "liens_casses.csv").read_text(encoding="utf-8").replace("Rejected status code: refusé", "Error", 1)
        (dossier / "liens_casses.csv").write_text(texte, encoding="utf-8")
        s = synthese.Synthese(d)
        s.liens()
        if s.sections[0][1].count("/perdue</a>") != 1:
            erreurs.append(f"synthèse : {s.sections[0][1].count('/perdue</a>')} lignes pour un même lien")
        # contenu écrit dans l'adresse d'un lien (« data: ») : réduit par l'inventaire, illisible dans un relevé antérieur
        geant = "data:application/pdf;base64," + "A" * 200000
        inventaire.ecrire_csv(Path(d) / "inventaire/liens.csv", [{"source": q, "cible": geant}], ["source", "cible"])
        if len(inventaire.absolue(geant, q)) > 100 or liens_resume.colonnes(Path(d) / "inventaire/liens.csv", "cible") != []:
            erreurs.append("lien « data: » géant")
        resumer(dossier, **cartes)
    return erreurs


def controle_formulaires_d_une_page():
    """Adresse et méthode d'envoi de chaque formulaire, boutons qui envoient ailleurs compris ; hors formulaire : GET."""
    a = inventaire.AnalyseurPage()
    a.feed('<form method=post action=/a><button formaction=/b></button><input type=submit formaction=/c formmethod=get></form>'
           '<button formaction=/d></button><form action=/e></form><form method=POST></form>')
    attendu = [("/a", "POST"), ("/b", "POST"), ("/c", "GET"), ("/d", "GET"), ("/e", "GET")]
    return [] if a.formulaires == attendu else [f"relevés : {a.formulaires}"]


@contextlib.contextmanager
def serveur(reponse, tls=None):
    """Serveur local, en https si tls est donné : reponse(chemin, requête) → (code, en-têtes, corps) ; Content-Length ajouté,
    sauf valeur None ou corps envoyé par morceaux (itérable). Rend (port, [(chemin, en-têtes de signature reçus)])."""
    recus = []

    class G(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            recus.append((self.path, sorted(n for n in signature.NOMS if self.headers.get(n))))
            code, entetes, corps = reponse(self.path, self)
            self.send_response(code)
            for n, v in {"Content-Length": str(len(corps)) if isinstance(corps, bytes) else None, **entetes}.items():
                if v is not None:
                    self.send_header(n, v)
            self.end_headers()
            if self.command == "GET":
                with contextlib.suppress(ConnectionError):   # le client a pu cesser de lire
                    for morceau in [corps] if isinstance(corps, bytes) else corps:
                        self.wfile.write(morceau)
        do_HEAD = do_GET

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), G)
    if tls:
        s.socket = tls.wrap_socket(s.socket, server_side=True)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        yield s.server_address[1], recus
    finally:
        s.shutdown()
        s.server_close()


def _dossier(*parties):
    d = Path(*parties)
    d.mkdir(parents=True, exist_ok=True)
    return d


def controle_images_pesees_comme_la_page_les_demande():
    """Poids de la taille et du format envoyés à un navigateur, un fichier compté une fois, avec la page qui le demande
    dans cette taille ; images du seul sitemap à part ; poids inconnu dit, pas compté 0 ; adresses impossibles ignorées."""
    pages = {"/": ["/cdn/shop/files/a.jpg?v=1&width=300", "/cdn/shop/files/a.jpg?height=80", "/cdn/shop/files/sans-poids.png?width=300", "/perdue.png", "data:image/gif;base64,R0lG"],
             "/b": ["/cdn/shop/files/a.jpg?v=1&width=600", "/logo.png", "#", "http://[url]/a.jpg", "about:blank", "/été 1.jpg"]}

    def reponse(chemin, requete):
        fichier, _, parametres = chemin.partition("?")
        if fichier in pages:
            corps = "".join(f'<img src="{s.replace("&", "&amp;")}" srcset="http://[url]/b.jpg 9w" alt="">' for s in pages[fichier])
            return 200, {"Content-Type": "text/html; charset=utf-8"}, (corps + '<a href="http://[url]/">lien</a>').encode()
        if fichier == "/sitemap.xml":
            site = f"http://{requete.headers['Host']}"
            images = "".join(f"<image:image><image:loc>{a}</image:loc></image:image>" for a in (
                *(f"{site}/cdn/shop/files/{f}?v=2" for f in ("a.jpg", "jamais-affichee.jpg", "muette.jpg")), site + "/%C3%A9t%C3%A9%201.jpg", "http://[url]/c.jpg", "/seule.jpg"))
            return 200, {"Content-Type": "application/xml"}, (
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">'
                f"<url><loc>{site}/</loc>{images}</url></urlset>").encode()
        if not fichier.endswith((".jpg", ".png")) or fichier == "/perdue.png":
            return 404, {}, b""
        octets = {"v=1&width=300": 3000, "v=1&width=600": 6000, "width=300": 3000}.get(parametres, 90000)
        if "image/webp" not in requete.headers.get("Accept", ""):
            octets *= 3   # format ancien, pour qui n'annonce pas mieux
        annonce = {"Content-Length": None} if "muette" in fichier else {"Content-Length": "0"} if "sans-poids" in fichier and requete.command == "HEAD" else {}
        return 200, {"Content-Type": "image/webp", **annonce}, b"x" * octets

    with serveur(reponse) as (port, _), tempfile.TemporaryDirectory() as d:
        racine = f"http://127.0.0.1:{port}"
        (Path(d) / "pages.txt").write_text(f"{racine}/\n{racine}/b\n", encoding="utf-8")
        avant, inventaire.contenus_wordpress_com = inventaire.contenus_wordpress_com, lambda site: None   # rien hors du poste
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                inventaire.principal(racine + "/", f"{d}/pages.txt", d)
        finally:
            inventaire.contenus_wordpress_com = avant
        r = json.loads((Path(d) / "resume.json").read_text(encoding="utf-8"))
        with open(Path(d) / "medias.csv", encoding="utf-8") as f:
            medias = {l["url"].removeprefix(racine): (l["octets"], l["premiere_page"].removeprefix(racine)) for l in csv.DictReader(f)}
    attendus = {"/cdn/shop/files/a.jpg?v=1&width=600": ("6000", "/b"), "/cdn/shop/files/sans-poids.png?width=300": ("3000", "/"),
                "/perdue.png": ("", "/"), "/logo.png": ("90000", "/b"), "/cdn/shop/files/jamais-affichee.jpg?v=2": ("90000", "sitemap"),
                "/cdn/shop/files/muette.jpg?v=2": ("", "sitemap"), "/été 1.jpg": ("90000", "/b")}
    erreurs = [] if medias == attendus else [f"medias.csv : {medias}"]
    resume = {c: r.get(c) for c in ("images", "images_mo", "images_non_pesees", "images_sitemap", "images_sitemap_mo", "images_sitemap_non_pesees")}
    if resume != {"images": 5, "images_mo": 0.2, "images_non_pesees": 1, "images_sitemap": 2, "images_sitemap_mo": 0.1, "images_sitemap_non_pesees": 1}:
        erreurs.append(f"résumé : {resume}")
    lourdes = [i["url"].removeprefix(racine) for i in r["images_lourdes"]]
    if lourdes != ["/logo.png", "/été 1.jpg", "/cdn/shop/files/a.jpg?v=1&width=600", "/cdn/shop/files/sans-poids.png?width=300"]:
        erreurs.append(f"plus lourdes : {lourdes}")
    for nombre, *adresses in (
            (1, "https://boutique.example/cdn/shop/files/a.jpg?v=1&width=300&height=200&crop=center", "https://www.boutique.example/cdn/shop/files/a.jpg?v=2"),
            (2, "https://boutique.example/cdn/shop/files/a.jpg?v=1", "https://autre.example/cdn/shop/files/a.jpg?v=1"),
            (1, "https://x.imgix.example/a.jpg?w=300&s=ab12", "https://x.imgix.example/a.jpg?w=600&s=cd34"), (2, "https://x.example/image?s=1", "https://x.example/image?s=2"),
            (2, "https://x.example/_next/image?url=%2Fa.jpg&w=640&q=75", "https://x.example/_next/image?url=%2Fa.jpg&w=1080&q=75", "https://x.example/_next/image?url=%2Fb.jpg&w=640&q=75"),
            (2, "https://x.example/vignette.php?id=1", "https://x.example/vignette.php?id=2"),
            (1, "https://x.example/pêche.jpg", "https://x.example/p%C3%AAche.jpg"), (2, "https://x.example/p%E9che.jpg", "https://x.example/p%EAche.jpg")):
        fichiers = {inventaire.fichier_image(u) for u in adresses}
        if len(fichiers) != nombre:
            erreurs.append(f"{len(fichiers)} fichier(s) au lieu de {nombre} : {adresses}")
    largeurs = [inventaire.largeur_demandee("https://x.example/a.jpg" + q) for q in (
        "?w=640", "?resize=300%2C200&ssl=1", "?fit=1024,683", "?height=80", "?height=80&Width=1200", "?format=750w", "?format=webp", "?v=3", "")]
    if largeurs != [640, 300, 1024, 80, 1200, 750] + [float("inf")] * 3:
        erreurs.append(f"largeurs demandées : {largeurs}")
    return erreurs


def controle_images_d_une_page():
    """Adresse d'une image à chargement différé ou au seul srcset ; image du sitemap proposée à certains écrans, pesée comme la
    page la propose ; les deux adresses d'un même fichier Shopify ; pixels de mesure d'audience, jamais demandés."""
    a, p, erreurs = inventaire.AnalyseurPage(), "https://boutique.example/", []
    a.feed('<img src="data:image/gif;base64,R0" data-src=/differee.jpg><img data-lazy-src=" /paresseuse.jpg "><img srcset="/p.jpg 300w, /g.jpg 900w,\n/m.jpg 600w">'
           '<img src="/a_{width}x.jpg" data-srcset="/1x.jpg 1x,/2x.jpg 2x"><picture><source srcset="/t_300,h_2.avif 300w, data:image/png;base64,AA== 2x">'
           '<img src="/repli.jpg?a=1&amp;lt=2"></picture><img src="data:image/png;base64,AA=="><img><img src="#" data-src=/apres-un-clic.jpg>')
    lues = [i["src"] for i in a.images], a.offertes
    if lues != (["/differee.jpg", "/paresseuse.jpg", "/g.jpg", "/2x.jpg", "/repli.jpg?a=1&lt=2", "data:image/png;base64,AA==", "", "/apres-un-clic.jpg"],
                ["/p.jpg", "/g.jpg", "/m.jpg", "/1x.jpg", "/2x.jpg", "/t_300,h_2.avif"]):
        erreurs.append(f"adresses : {lues}")
    if inventaire.absolue(a.images[4]["src"], p) != p + "repli.jpg?a=1&lt=2":
        erreurs.append("adresse décodée deux fois")
    cdn, site = "https://cdn.shopify.com/s/files/1/0123/4567/8901/files/", p + "cdn/shop/files/"
    pesees = inventaire.images_a_peser([(site + "a.jpg?v=1&width=300", p), ("https://autre.example/cdn/shop/files/c.jpg", p)],
                                       [cdn + f"{n}.jpg?v=2" for n in "abc"], [(site + "b.jpg?width=300", p), (site + "b.jpg?width=900", p + "b"),
                                                                                       (site + "a.jpg?width=600", p), (site + "proposee.jpg", p)], p.rstrip("/"))
    if pesees != {site + "a.jpg?v=1&width=300": p, "https://autre.example/cdn/shop/files/c.jpg": p, site + "b.jpg?width=900": p + "b", cdn + "c.jpg?v=2": "sitemap"}:
        erreurs.append(f"images à peser : {pesees}")
    a = inventaire.AnalyseurPage()
    a.feed('<img src=/x.gif width=1 height=1><img src=/x.gif width=1px height=0><img src=https://stats.example/matomo.php?idsite=1><img src=/cart/add?id=1>'
           '<img src=https://www.facebook.com/tr?id=1><img src=https://stats.g.doubleclick.net/r><img src=//px.ads.linkedin.com/collect/>'
           '<img src=/icone.png width=16 height=1><img src=/logo.php><img src=/trace.png width=1><img src=https://facebook.com/troupe.png>'
           '<img src=/large.jpg width=0 height=0 sizes=100vw><img src=/double.jpg width=0 height=0 srcset="/double.jpg 1x">')   # Next.js
    gardees = [i["src"] for i in a.images if not inventaire.pixel_de_suivi(i, inventaire.absolue(i["src"], p))]
    if gardees != ["/icone.png", "/logo.php", "/trace.png", "https://facebook.com/troupe.png", "/large.jpg", "/double.jpg"]:
        erreurs.append(f"images gardées, hors mesure d'audience : {gardees}")
    noms = [synthese.nom_image("https://x.example" + c) for c in ("/_next/image?w=640&url=%2Fphotos%2Fa.jpg", "/vignette.php?id=12", "/a.jpg?v=1&width=600")]
    if noms != ["/_next/image : /photos/a.jpg", "/vignette.php : 12", "/a.jpg"]:
        erreurs.append(f"noms affichés : {noms}")
    return erreurs


def controle_poids_d_une_image_sans_fin():
    """Image envoyée en flux continu (webcam) ou goutte à goutte : lecture arrêtée, poids inconnu. Serveur qui refuse tout :
    plus de seconde requête par image après trois refus. Page à la place d'une image : pas de poids ; fichier sans type d'image
    (stockage d'Amazon) : pesé. Écart gardé entre deux requêtes."""
    methodes = []

    def goutte():   # huit secondes : une lecture sans limite de durée ferait échouer le contrôle, sans le bloquer
        for _ in range(160):
            time.sleep(0.05)
            yield b"x"

    def reponse(chemin, requete):
        methodes.append((requete.command, chemin))
        if chemin.startswith("/refusee"):
            return 403, {}, b""
        type_ = {"/page.jpg": "text/html", "/objet.jpg": "binary/octet-stream"}.get(chemin, "image/jpeg")
        return 200, {"Content-Type": type_, "Content-Length": None}, itertools.repeat(b"x" * 65536, 640) if chemin == "/webcam.jpg" else goutte() if chemin == "/lente.jpg" else b"x" * 7

    reglages = {"DUREE_MAX": 0.5, "PAUSE": 0.3}
    avant = {n: getattr(inventaire, n) for n in reglages}
    with serveur(reponse) as (port, _):
        try:
            for n, v in reglages.items():
                setattr(inventaire, n, v)
            debut, lus = time.monotonic(), {}
            for nom in ("webcam", "lente", "page", "objet", "petite"):
                lus[nom] = inventaire.peser(f"http://127.0.0.1:{port}/{nom}.jpg")[:2]
            duree = time.monotonic() - debut
            inventaire.PAUSE = 0
            refusees = {inventaire.peser(f"http://127.0.0.1:{port}/refusee{n}.jpg")[:2] for n in range(6)}
        finally:
            for n, v in avant.items():
                setattr(inventaire, n, v)
    erreurs = [] if lus == {"webcam": (200, None), "lente": (200, None), "page": (200, None), "objet": (200, 7), "petite": (200, 7)} else [f"poids : {lus}"]
    if not 5 * 0.3 + 0.5 <= duree < 6:
        erreurs.append(f"cinq images pesées en {duree:.1f} s")
    seconds = sum(m == "GET" and "refusee" in c for m, c in methodes)
    return erreurs + ([] if (refusees, seconds) == ({(403, None)}, 3) else [f"serveur qui refuse : {refusees}, {seconds} GET"])


def controle_synthese_des_images():
    """Tableau des contenus : nouveau résumé (images des pages, du sitemap à part) et résumé d'une version antérieure."""
    base = {"pages_analysees": 2, "generateurs": [], "sans_lang": 0, "sans_og_image": 0, "sans_donnees_structurees": 0, "liens_internes": 1,
            "liens_externes": 0, "liens_ancre_vide": 0, "images": 3, "images_mo": 1.5, "images_lourdes": [{"url": "https://e.example/a.jpg?width=600", "ko": 6}],
            "videos": 0, "videos_indisponibles": 0}
    erreurs = []
    for ajout, voulus, exclus in (
            ({}, ("Images (fichiers originaux)", "3 images, 1,5"), ("Images des pages", "sitemap", "que la page demande")),
            ({"images_non_pesees": 1, "images_sitemap": 2, "images_sitemap_mo": 80.1, "images_sitemap_non_pesees": 5},
             ("Images des pages", "sans compter 1 image(s) au poids inconnu", "2 images, 80,1", "sans compter 5 image(s)", "que la page demande", "non repérés dans le HTML des pages analysées"), ("fichiers originaux",)),
            ({"images_non_pesees": 0, "images_sitemap": 0, "images_sitemap_mo": 0.0}, ("Images des pages",), ("au sitemap", "poids inconnu"))):
        with tempfile.TemporaryDirectory() as d:
            (_dossier(d, "inventaire") / "resume.json").write_text(json.dumps({**base, **ajout}), encoding="utf-8")
            s = synthese.Synthese(d)
            s.contenus()
            texte = s.sections[0][1]
            erreurs += [f"{sorted(ajout)} : « {v} » absent" for v in voulus if v not in texte] + [f"{sorted(ajout)} : « {v} » présent" for v in exclus if v in texte]
    return erreurs


def controle_resume_accessibilite():
    """Un texte masqué au moment du test et un cas qu'axe n'a pas tranché sont « à vérifier » : ni défauts, ni pages à problème."""
    def constat(code, impact="serious", **extra):
        return {"code": code, "message": "", "selector": "p", "context": "<p>", "runnerExtras": {"impact": impact, **extra}}
    p = "https://e.example/"
    resultats = {p: [constat("color-contrast"), constat("color-contrast", needsFurtherReview=True, masque=True)], p + "saine": [],
                 p + "animee": [constat("color-contrast", needsFurtherReview=True, masque=True), constat("frame-tested")], p + "panne": [{"message": "délai dépassé"}]}
    with tempfile.TemporaryDirectory() as d:
        dossier = _dossier(d, "accessibilite")
        (dossier / "pa11y.json").write_text(json.dumps({"results": resultats}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            a11y_resume.resume(dossier)
        r = json.loads((dossier / "resume.json").read_text(encoding="utf-8"))
        s = synthese.Synthese(d)
        s.accessibilite()
        texte = s.sections[0][1]
    lu = {c: r[c] for c in ("pages_testees", "pages_en_echec", "pages_sans_probleme", "textes_masques")} | {c: r["par_impact"][c] for c in ("grave", "à vérifier")}
    attendu = {"pages_testees": 4, "pages_en_echec": 1, "pages_sans_probleme": 2, "textes_masques": 2, "grave": 1, "à vérifier": 3}
    return ([] if lu == attendu else [f"résumé : {lu}"]) + [f"synthèse : « {v} » absent" for v in (
        "1 problèmes relevés et 3 points à vérifier ; 2 pages sans problème détecté, 1 pages non testées", "2 texte(s) presque transparents au moment du test") if v not in texte]


def controle_h1_alt_et_listes():
    """H1 fait d'un logo : son texte de remplacement compte ; image de repli d'une vidéo sans alt : pas signalée ; pages
    suivantes d'une liste et recherche du site : reconnues, sans confusion."""
    from parsel import Selector
    erreurs = []
    for corps, nom in (('<h1><a href="/"><img src=a alt="Ma boutique"><img src=b alt="autre"></a></h1>', "Ma boutique"), ('<h1 aria-label="Nom"><img src=a alt=x></h1>', "Nom"),
                       ('<h1><a href="/" aria-label=" Ma  boutique"><svg></svg></a></h1>', "Ma boutique"), ('<h1><img src=a alt=""></h1>', ""),
                       ("<h1><img src=a></h1>", ""), ("<h1>Titre <img src=a alt=logo></h1>", ""), ("<h2><img src=a alt=logo></h2>", "")):
        lu = Selector(f"<html><body>{corps}</body></html>").xpath(seo_advertools.XPATH["nom_h1"]).get()
        if lu != nom:
            erreurs.append(f"H1 {corps} : « {lu} »")
    sans_alt = Selector("<video><source src=a.mp4><img src=repli.jpg></video><img src=vraie.jpg>").xpath(seo_advertools.XPATH["images_sans_alt"]).get()
    if float(sans_alt) != 1:
        erreurs.append(f"images sans alt : {sans_alt} au lieu de 1")
    # suite d'une liste seulement si sa première page est connue, sous l'une de ses adresses : sinon, une page numérotée
    codes = {**dict.fromkeys(("/", "/c", "/d?page=1", "/blog", "/e/", "/?tri=date", "/c?b=2&a=1", "/index.php", "/liste.php?cat=3", "/page", "/page/2024/", "/drupal",
                              "/drupal?page=0", "/absente", "/renvoi", "/limitee", "/muette"), 200),
             "/absente?page=0": 404, "/renvoi?page=0": 302, "/refusee": 429, "/limitee?page=0": 429, "/muette?page=0": 0}
    statuts = {seo_advertools.normaliser("https://boutique.example" + c): code for c, code in codes.items()}
    listes = {"/c?page=2": "suite", "/c?page=1": "", "/d?page=2": "suite", "/blog/page/3/": "suite", "/blog/page/1/": "", "/e?page=2": "suite", "/page/2/": "suite",
              "/drupal?page=0": "", "/drupal?page=1": "suite", "/drupal?page=2": "suite", "/drupal?a=1&page=1": "",
              "/absente?page=1": "", "/absente?page=2": "suite", "/renvoi?page=1": "", "/refusee?page=2": "suite",
              "/limitee?page=1": "suite", "/muette?page=1": "suite",
              "/?paged=4&tri=date": "suite", "/c?a=1&page=3&b=2": "suite", "/liste.php?cat=3&page=2": "suite", "/?p=12": "", "/page/contact": "",
              "/inconnue?page=2": "", "/inconnue/page/2/": "", "/index.php?page=2": "", "/page/2024/": "", "/c?page=2027123": "", "/c?page=²": "", "/c?page=deux": "", "/c?page=": "",
              "/search": "recherche", "/fr/search?q=a": "recherche", "/?s=": "recherche", "/fr/?s=mot": "recherche", "/search/mot/": "recherche", "/recherche?q=a": "recherche",
              "/recherche.php?s=a": "recherche", "/research": "", "/recherche/equipe": "", "/search-engine": "", "/": "", "/?q=contact": "", "/produit?s=3": ""}
    for chemin, attendu in listes.items():
        u = "https://boutique.example" + chemin
        lu = "suite" if seo_advertools.suite_de_liste(u, statuts) else "recherche" if seo_advertools.recherche_interne(u) else ""
        if lu != attendu:
            erreurs.append(f"{chemin} : « {lu} » au lieu de « {attendu} »")
    return erreurs


def explorer(reponse, signee=False):
    """Exploration complète, par Scrapy, d'un serveur du poste (reponse : voir serveur), sans les délais qui ménagent un vrai site :
    (code de retour, resume.json, problemes.csv en (code, chemin), chemins des pages, écritures des adresses redirigées)."""
    reglages = {"KIT_ALLURE_SEO_DELAI": "0.01", "KIT_ALLURE_SEO_SIMULTANEES": "1", "KIT_SEO_ATTENTE_DEFAUT": "0.05", "KIT_SEO_ATTENTE_MAX": "0.2"}
    crawl = seo_advertools.adv.crawl
    with serveur(reponse) as (port, _), signatures(**({f"127_0_0_1__{port}": fabriquer()} if signee else {})), tempfile.TemporaryDirectory() as d:
        racine = f"http://127.0.0.1:{port}"
        os.environ.update(reglages)
        logging.disable(logging.INFO)   # advertools annonce chaque lecture
        # Scrapy compte cinq secondes entre les premières pages de chaque passe (AutoThrottle)
        seo_advertools.adv.crawl = lambda *a, custom_settings, **k: crawl(*a, custom_settings={**custom_settings, "AUTOTHROTTLE_START_DELAY": 0.01}, **k)
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = seo_advertools.principal(racine + "/", _dossier(d, "seo"))
        finally:
            seo_advertools.adv.crawl = crawl
            logging.disable(logging.NOTSET)
            for n in reglages:
                os.environ.pop(n)
        lire = lambda nom: list(csv.DictReader(io.StringIO((Path(d) / "seo" / nom).read_text(encoding="utf-8").replace(racine, ""))))
        return (code, json.loads((Path(d) / "seo/resume.json").read_text(encoding="utf-8")), [(l["code"], l["url"]) for l in lire("problemes.csv")],
                {l["url"] for l in lire("pages.csv")}, {l["adresse"]: l["ecritures"].split() for l in lire("redirections.csv")})


def controle_exploration_de_boutique():
    """Exploration complète d'une petite boutique locale : une liste sur deux pages, son tri, la recherche et un logo en
    guise de H1. Signalés : la première page redonnée en ?page=1 (même titre, adresse à paramètre) et le tri ; pas
    signalés : la page 2, la recherche, le H1 en image, l'image de repli de la vidéo. Adresses qui redirigent vers le
    panier : notées telles que la page les écrit, sans ouvrir le panier."""
    achats = ('<a href="/offre?z=1&b=2#ici">1</a><a href="/offre?id=2&currency=EUR">2</a><map name="m"><area href="/offre?z=3&amp;b=2"></map>'
              '<a href="/offre?z=4&amp;b=2">non fermé <a href="/offre?b=2&amp;z=1">5</a>')
    paniers = []

    def page(titre, h1, corps="", canonique=""):
        return ('<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                f'<title>{titre}</title><meta name="description" content="Description de {titre}, assez longue pour ne pas être signalée comme trop courte.">'
                f'{canonique}</head><body><header></header><nav></nav><main><h1>{h1}</h1>{corps}</main><footer></footer></body></html>').encode()

    def reponse(chemin, requete):
        site = f"http://{requete.headers['Host']}"
        canonique = f'<link rel="canonical" href="{site}{chemin}">'
        fichier = chemin.partition("?")[0]
        paniers.extend([chemin] * fichier.startswith("/cart"))
        if fichier == "/offre":
            return 302, {"Location": "/cart/add?id=1"}, b""
        if fichier == "/robots.txt":
            return 200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n"
        corps = {"/": page("Accueil de la boutique témoin", '<a href="/"><img src="/logo.png" alt="Boutique témoin"></a>',
                           '<video><img src="/repli.jpg"></video>' + achats + "".join(f'<a href="{a}">{a[1:]}</a> ' for a in ("/bijoux", "/search", "/vide")), canonique),
                 "/bijoux": page("Bijoux faits main", "Bijoux", "".join(f'<a href="/bijoux{q}">{q[1:]}</a> ' for q in ("?page=1", "?page=2", "?tri=prix")), canonique),
                 "/search": page("Bijoux faits main", "Bijoux", "", canonique),
                 "/vide": page("Page au logo sans nom", '<img src="/logo.png" alt="">', "", canonique)}.get(fichier)
        return (200, {"Content-Type": "text/html; charset=utf-8"}, corps) if corps else (404, {}, b"")

    code, _, constats, pages, ecritures = explorer(reponse)
    erreurs = [f"code {code}"] if code else []
    if paniers or ecritures != {"/offre?b=2&z=1": ["/offre?b=2&z=1", "/offre?z=1&b=2"], "/offre?currency=EUR&id=2": ["/offre?id=2&currency=EUR"],
                                "/offre?b=2&z=3": ["/offre?z=3&b=2"], "/offre?b=2&z=4": ["/offre?z=4&b=2"]}:
        erreurs.append(f"redirections vers le panier : {ecritures}, paniers ouverts : {paniers}")
    if pages != {"/", "/bijoux", "/bijoux?page=1", "/bijoux?page=2", "/bijoux?tri=prix", "/search", "/vide"}:
        erreurs.append(f"pages explorées : {sorted(pages)}")
    liste = {"/bijoux", "/bijoux?page=1", "/bijoux?tri=prix"}
    for c, attendues in {"title-double": liste, "description-double": liste, "h1-double": liste, "h1-absent": {"/vide"}, "images-sans-alt": set(),
                         "adresse-parametres": liste - {"/bijoux"}}.items():
        trouvees = {u for code_, u in constats if code_ == c}
        if trouvees != attendues:
            erreurs.append(f"{c} : {sorted(trouvees)} au lieu de {sorted(attendues)}")
    return erreurs


# --- Signature de robot (lib/signature.py) : valeurs inventées, fabriquées à l'exécution ---------------
def fabriquer(hote="boutique.example", cle=None, agent='"https://plateforme.example"', fin=30 * 86400, keyid="cle-inventee",
              composants='"@authority" "signature-agent"', tag="web-bot-auth"):
    """Les trois en-têtes d'une signature ; authentique si cle (clé privée Ed25519) est donnée."""
    debut = int(time.time()) - 60
    params = (f'({composants});keyid="{keyid}";nonce="{base64.b64encode(os.urandom(48)).decode()}";tag="{tag}"'
              f';created={debut};expires={int(time.time()) + fin}')
    lignes = {'"@authority"': hote, '"signature-agent"': agent, '"signature-agent";key="sig1"': agent.partition("=")[2]}
    base = "\n".join([*(f"{c}: {lignes.get(c, '')}" for c in signature.composants(params)), f'"@signature-params": {params}'])
    octets = cle.sign(base.encode()) if cle else os.urandom(64)
    return {"Signature-Input": f"sig1={params}", "Signature": f"sig1=:{base64.b64encode(octets).decode()}:", "Signature-Agent": agent}


def message(v, forme="{n} :\n{v}\n\n", ordre=("Signature", "Signature-Input", "Signature-Agent"), fin="Bonne journée (à bientôt) ;\n06 00 00 00 00\n"):
    return "Bonjour,\n\nVoici les valeurs :\n\n" + "".join(forme.format(n=n, v=v[n]) for n in ordre) + fin


def couper_avant(texte, morceau, reste):
    """Texte où morceau est coupé par une fin de ligne, reste caractères avant sa fin."""
    return texte.replace(morceau, f"{morceau[:-reste]}\n{morceau[-reste:]}")


def controle_signature_lue_dans_un_message():
    """Le message du propriétaire est accepté tel qu'une messagerie le déforme, et chaque valeur en ressort intacte."""
    v = fabriquer()
    w = fabriquer(agent='sig1="https://plateforme.example"', composants='"@authority" "signature-agent";key="sig1"')
    x = {**v, "Signature-Input": v["Signature-Input"] + ';alg="ed25519"'}
    simple, entree, agent, numero = message(v), v["Signature-Input"], v["Signature-Agent"], "06 00 00 00 00\n"
    fin_entree, fin_agent = ("Signature-Agent", "Signature", "Signature-Input"), ("Signature", "Signature-Input", "Signature-Agent")
    couper = lambda t, n: "\n".join(l[i:i + n] for l in t.split("\n") for i in range(0, max(len(l), 1), n))
    formes = {
        "valeur sous son nom": simple, "sur une ligne, autre ordre": message(v, "{n}: {v}\n", signature.NOMS),
        "citée": "> " + simple.replace("\n", "\r\n> "), "citée deux fois": simple + "> " + simple.replace("\n", "\n> "),
        "guillemets courbes, espaces insécables": re.sub(r'"([^"]*)"', "“\\1”", simple).replace(" :", "\u00a0:").replace("sig1=", "\u200bsig1="),
        "guillemets français": re.sub(r'"([^"]*)"', "«\u00a0\\1\u00a0»", simple),
        "coupée à l'espace": simple.replace('" "', '" \n"'), "coupée tous les 60 caractères": couper(simple, 60),
        "collée dans un terminal": "\x1b[200~" + simple.replace("\n", "\r") + "\x1b[201~", "en JSON": json.dumps(v),
        "adresse dédoublée": simple.replace('example"', 'example <https://plateforme.example>"'),
        "adresse sans guillemets": simple.replace(agent, agent.strip('"')), "adresse sans guillemets, dans une phrase": simple.replace(agent, agent.strip('"') + ", voilà."),
        "adresse sans guillemets, point final": simple.replace(agent, agent.strip('"') + "."), "adresse entre apostrophes": simple.replace(agent, agent.replace('"', "'")),
        "gras": message(v, "**{n}** : `{v}`\n"),
        # une coupure oblige à relire sans les fins de ligne : la suite du message ne doit pas s'y coller
        "date coupée, numéro après une ligne vide": couper_avant(message(v, ordre=fin_entree, fin=numero), entree, 4),
        "adresse coupée, numéro à la ligne suivante": couper_avant(message(v, "{n}\n{v}\n", fin_entree, numero), agent, 9),
        "date coupée, mot sous l'adresse sans guillemets": couper_avant(message({**v, "Signature-Agent": agent.strip('"')}, "{n}: {v}\n", fin_agent, "Cordialement\n"), entree, 4),
        "date coupée, noms seuls sur leur ligne": couper_avant(message(v, "{n}\n{v}\n", fin_agent), entree, 4),
    }
    erreurs = []
    for nom, texte, attendu in [*((n, t, v) for n, t in formes.items()), ("agent nommé", message(w), w), ("dernier paramètre coupé", couper_avant(message(x), x["Signature-Input"], 12), x)]:
        try:
            lu = signature.extraire(texte)
        except signature.Refus as e:
            lu = {"refus": str(e)}
        if lu != attendu:
            erreurs.append(f"{nom} : {lu.get('refus') or [n for n in attendu if lu[n] != attendu[n]]}")
    return erreurs


def controle_signature_coupee_n_importe_ou():
    """Fin de ligne insérée à chaque endroit de Signature-Input, seule ou à la place d'une espace, dans plusieurs ordres :
    la valeur est lue entière ou refusée, jamais tronquée ni prolongée par la suite du message."""
    v, erreurs, essais, refus = fabriquer(), [], 0, 0
    entree = v["Signature-Input"]
    nom, composants, *params = re.fullmatch(r'(sig1=)(\([^)]*\))((?:;[^;]+)+)', entree).groups()
    params = params[0].split(";")[1:]
    for ordre_params in (params, params[::-1], params[2:] + params[:2]):
        x = {**v, "Signature-Input": nom + composants + "".join(";" + p for p in ordre_params)}
        entree = x["Signature-Input"]
        for forme, ordre in (("{n} :\n{v}\n\n", ("Signature", "Signature-Input", "Signature-Agent")), ("{n}: {v}\n", ("Signature-Agent", "Signature", "Signature-Input")),
                             ("{n}\n{v}\n", ("Signature-Input", "Signature-Agent", "Signature"))):
            texte = message(x, forme, ordre, "06 00 00 00 00\n")
            for i in range(1, len(entree)):
                for coupee in {entree[:i] + "\n" + entree[i:], entree[:i] + "\n" + entree[i:].lstrip(" ")}:
                    essais += 1
                    try:
                        lu = signature.extraire(texte.replace(entree, coupee))
                    except signature.Refus:
                        refus += 1
                        continue
                    if lu != x:
                        erreurs.append(f"position {i}, ordre {ordre} : « {lu['Signature-Input'][-30:]} » au lieu de « {entree[-30:]} »")
    return erreurs + ([f"{refus} refus sur {essais} essais"] if refus > essais // 20 else [])


def controle_signature_inutilisable_refusee():
    """Texte incomplet ou signature inutilisable : refus qui dit pourquoi, sans citer aucune valeur. Refusé aussi, un nom de
    domaine que Python et curl liraient différemment : la signature partirait vers un autre site."""
    v = fabriquer()
    cas = {
        "introuvable dans ce texte : Signature-Agent": message({**v, "Signature-Agent": ""}),
        "introuvable dans ce texte : Signature-Input, Signature, Signature-Agent": "Bonjour, je regarde ça demain.",
        "plusieurs signatures différentes": message(v) + message(fabriquer()),
        "pas le même nom": message({**v, "Signature": v["Signature"].replace("sig1", "sig2")}),
        "Signature est incomplète": message({**v, "Signature": "sig1=:" + v["Signature"][6:50] + ":"}),
        "Signature-Input est incomplète": message({**v, "Signature-Input": v["Signature-Input"][:-4]}),
        "la valeur Signature-Input est incomplète (date": couper_avant(message(v, "{n} : {v}\n", ("Signature", "Signature-Agent", "Signature-Input"), "06 00 00 00 00\n"), v["Signature-Input"], 4),
        "pas une signature de robot": message(fabriquer(tag="autre")),
        "une requête précise": message(fabriquer(composants='"@authority" "@path" "signature-agent"')),
        "a expiré le": message(fabriquer(fin=-10)),
    }
    erreurs = []
    for attendu, texte in cas.items():
        try:
            signature.extraire(texte)
            erreurs.append(f"accepté : {attendu}")
        except signature.Refus as e:
            if attendu not in str(e) or re.search(r"[A-Za-z0-9+/]{30}|expires=\d|plateforme", str(e)):
                erreurs.append(f"attendu « {attendu} », reçu « {e} »")
    with signatures() as d:
        (d / "message.txt").write_text(message(v), encoding="utf-8")
        refus = []
        for site in ("straße.example", "http://www.STRAẞE.example/", "βόλος.example", "a\u200db.example", "xn--strae-oqa.example/straße"):
            with contextlib.redirect_stdout(io.StringIO()):
                try:
                    signature.enregistrer(site, str(d / "message.txt"))
                except signature.Refus as e:
                    refus.append("xn--" in str(e))
        if refus != [True] * 4 or list(signature.lire()) != ["xn--strae-oqa.example"]:
            erreurs.append(f"noms ambigus : {refus}, enregistrée pour {list(signature.lire())}")
    return erreurs


@contextlib.contextmanager
def signatures(**par_hote):
    """Fichier de signatures provisoire (dans un nom d'hôte donné en argument, « __ » vaut « : » et « _ » vaut « . »)."""
    avant = os.environ.get("KIT_AUDIT_SIGNATURES")
    with tempfile.TemporaryDirectory() as d:
        os.environ["KIT_AUDIT_SIGNATURES"] = f"{d}/audit-kit/signatures.json"
        signature.ecrire({h.replace("__", ":").replace("_", "."): v for h, v in par_hote.items()})
        try:
            yield Path(d)
        finally:
            os.environ.pop("KIT_AUDIT_SIGNATURES")
            if avant:
                os.environ["KIT_AUDIT_SIGNATURES"] = avant
            signature.signatures.cache_clear()


def controle_signature_envoyee_au_seul_hote_signe():
    """pour(), etat() et urllib : hôte exact, https, non expirée ; rien ne suit une redirection vers un autre site."""
    erreurs = []
    v = fabriquer()
    with signatures(boutique_example=v, vieille_example=fabriquer(fin=-10), www_seule_example=v, **{"xn--caf-dma_example": v}):
        oui, non = {"https://boutique.example/", "https://BOUTIQUE.example:443/a?b=1", "https://xn--caf-dma.example/", "https://Café.example/a"}, {
            "http://boutique.example/", "https://www.boutique.example/", "https://boutique.example:8443/", "https://vieille.example/",
            "https://boutique.example.pirate.example/", "https://pirate.example/?u=https://boutique.example/", "ftp://boutique.example/", "https://["}
        erreurs += [f"non signée : {u}" for u in oui if signature.pour(u) != v] + [f"signée : {u}" for u in non if signature.pour(u)]
        for url, motif in {"https://boutique.example/": "^signature de robot jointe aux requêtes vers boutique.example \\(valable",
                           "http://boutique.example/": "^signature de robot jointe", "https://vieille.example/": "a expiré le",
                           "https://seule.example/": "vaut pour www.seule.example, pas pour seule.example", "https://autre.example/": "^$",
                           "https://www.café.example/": "vaut pour xn--caf-dma.example, pas pour www.xn--caf-dma.example"}.items():
            if not re.search(motif, signature.etat(url)):
                erreurs.append(f"etat({url}) : « {signature.etat(url)} »")
    with serveur(lambda c, _: (200, {"Content-Type": "text/html"}, b"<p>tiers</p>")) as (tiers, recus_tiers):
        page = f'<a href="/ok">ok</a><a href="http://localhost:{tiers}/lien">tiers</a>'.encode()
        with serveur(lambda c, _: (302, {"Location": f"http://localhost:{tiers}/arrivee"}, b"") if c == "/sortie" else
                     (302, {"Location": "/ok"}, b"") if c == "/interne" else (200, {"Content-Type": "text/html"}, page)) as (site, recus):
            with signatures(**{f"127_0_0_1__{site}": v}):
                url = f"http://127.0.0.1:{site}"
                codes = [kit.recuperer(url + c)[0] for c in ("/ok", "/interne", "/sortie")] + [kit.recuperer(url + "/sans", signer=False)[0]]
                attendus = [("/ok", 3), ("/interne", 3), ("/ok", 3), ("/sortie", 3), ("/sans", 0)]
                if codes != [200] * 4 or [(c, len(e)) for c, e in recus] != attendus or [len(e) for _, e in recus_tiers] != [0]:
                    erreurs.append(f"urllib : codes {codes}, site {recus}, tiers {recus_tiers}")
                # Scrapy : posée juste avant l'envoi, retirée au retour ; une requête recopiée vers un autre hôte repart sans
                from scrapy import Request
                m, r = signature.SignatureRobot(), Request(url + "/ok")
                m.process_request(r)
                pose, marque = [r.headers.get(n) for n in signature.NOMS], r.meta.get("kit_signee")
                ailleurs = r.replace(url=f"http://localhost:{tiers}/")
                m.process_request(ailleurs)
                m.process_response(r, None)
                if None in pose or not marque or any(q.headers.get(n) for q in (r, ailleurs) for n in signature.NOMS) or ailleurs.meta.get("kit_signee"):
                    erreurs.append(f"Scrapy : posée {None not in pose}, marque {marque}, restes {r.headers}, ailleurs {ailleurs.headers}")
                # lychee : en-têtes du seul hôte signé (configuration par un tube, comme bin/liens), débit par hôte gardé
                del recus[:], recus_tiers[:]
                debut = time.monotonic()
                q = subprocess.run(["bash", "-c", 'lychee --config "$1/config/lychee.toml" --config <(python -m signature lychee "$2") '
                                    '--host-concurrency 1 --host-request-interval 700ms --no-progress "$2"', "-", str(RACINE), url + "/"],
                                   capture_output=True, text=True, stdin=subprocess.DEVNULL)
                duree = time.monotonic() - debut
                if q.returncode or {len(e) for _, e in recus} != {3} or {len(e) for _, e in recus_tiers} != {0} or duree < 0.7:
                    erreurs.append(f"lychee : code {q.returncode}, site {recus}, tiers {recus_tiers}, {duree:.1f} s, {q.stderr[:200]}")
    return erreurs


def controle_entetes_du_site():
    """bin/entetes : signature jointe au seul hôte signé, redirections comptées, contenu des adresses sensibles ni gardé ni lu en
    entier. Sans signature, la page de vérification du site n'est prise ni pour la page d'accueil ni pour une de ses réponses."""
    erreurs, partis, v = [], [], fabriquer()
    racine, a_tester = entetes_releve.adresses("https://www.exemple.example/")
    attendues = [f"{p}://{h}exemple.example/" for p in ("http", "https") for h in ("", "www.")]
    if racine != "https://www.exemple.example" or a_tester[:4] != attendues or not all(u.startswith(racine + "/") for u in a_tester[4:]):
        erreurs.append(f"adresses : {racine}, {a_tester}")

    def secret():   # 64 Mo : un client qui lit tout les reçoit tous
        for _ in range(1000):
            partis.append(1)
            yield b"CLE_SECRETE=".ljust(65536, b"x")

    def reponse(chemin, requete):
        if not requete.headers.get("Signature"):
            return 403, {"CF-Mitigated": "challenge", "X-Powered-By": "protection"}, b"<title>Verification</title>"
        return {"/": (200, {"X-Content-Type-Options": "nosniff", "X-Powered-By": "essai"}, b"accueil"), "/.env": (200, {}, secret()),
                "/.git/HEAD": (302, {"Location": "/perdue"}, b"CLE_SECRETE"), "/feed/": (301, {"Location": f"http://localhost:{tiers}/flux"}, b""),
                "/robots.txt": (301, {"Location": "/robots"}, b"Moved"), "/robots": (200, {}, b"User-agent: *")}.get(chemin, (404, {}, b"introuvable"))

    with serveur(lambda c, _: (200, {}, b"tiers")) as (tiers, recus_tiers), serveur(reponse) as (site, recus), tempfile.TemporaryDirectory() as t:
        url = f"http://127.0.0.1:{site}/"
        racine, a_tester = entetes_releve.adresses(url)

        def resumer(d):   # (résumé, bilan de l'outil, voyant, contenu de la synthèse, message)
            with contextlib.redirect_stdout(io.StringIO()) as dit:
                entetes_resume.principal(d, url)
            s = synthese.Synthese(d.parent)
            s.securite()
            return json.loads((d / "resume.json").read_text(encoding="utf-8")), bilan.bilan(d.parent)["outils"]["entetes"], s.voyants[-1], \
                str(s.sections), dit.getvalue()

        def releve(nom):
            d = _dossier(t, nom, "entetes")
            entetes_releve.relever(d, url, racine, [u for u in a_tester if u.startswith(racine)])   # sans les variantes : pas d'autre nom ici
            r = resumer(d)[0]
            (d / "redirections.txt").unlink()   # ce site d'essai n'a pas de https : ses adresses mettraient le voyant au rouge
            return d, r, *resumer(d)[1:]

        codes = lambda r: {u.removeprefix(racine): (x["code"], x["redirections"], "refus" in x) for u, x in r["variantes"].items() if "inexistante" not in u}
        with signatures(**{f"127_0_0_1__{site}": v}):
            d, r, etat, voyant, contenu, dit = releve("signe")
        if codes(r) != {**{c: ("404", 0, False) for c in ("/wp-admin/", "/wp-login.php", "/xmlrpc.php")}, "/feed/": ("200", 1, False),
                        "/.git/HEAD": ("404", 1, False), "/.env": ("200", 0, False)}:
            erreurs.append(f"codes : {codes(r)}")
        if r["accueil_non_obtenu"] or [n for n, x in r["securite"].items() if x["present"]] != ["x-content-type-options"] \
                or r["divulgation"].get("x-powered-by") != "essai":
            erreurs.append(f"accueil : {r['accueil_non_obtenu']}, {r['securite']}, {r['divulgation']}")
        if r["fichiers_publics"] != {"robots.txt": "200", ".well-known/security.txt": "404", "sitemap.xml": "404"} \
                or (d / "robots.txt").read_bytes() != b"User-agent: *" or (d / "sitemap.xml").exists():
            erreurs.append(f"fichiers publics : {r['fichiers_publics']}")
        if {len(e) for _, e in recus} != {3} or recus_tiers != [("/flux", [])]:
            erreurs.append(f"signature : site {recus}, tiers {recus_tiers}")
        gardes = [f.name for f in d.iterdir() if b"CLE_SECRETE" in f.read_bytes()]
        if gardes or not 0 < len(partis) < 500:
            erreurs.append(f"contenu sensible : gardé dans {gardes}, {len(partis)} morceaux partis (1000 par adresse lue en entier)")
        if etat["etat"] != "reussi" or voyant[1] != "orange" or "5 en-tête(s) de sécurité absent(s) sur 6" not in voyant[3]:
            erreurs.append(f"signé : {etat}, {voyant}")

        d, r, etat, voyant, contenu, dit = releve("sans")
        raison = "code 403 : page de vérification pour les robots"
        if r["accueil_non_obtenu"] != raison or r["securite"] or r["divulgation"] or {x[::2] for x in codes(r).values()} != {("403", True)}:
            erreurs.append(f"vérification : {r['accueil_non_obtenu']}, {r['securite']}, {r['variantes']}")
        if set(r["fichiers_publics"].values()) != {"403, page de vérification"} or (d / "robots.txt").exists():
            erreurs.append(f"vérification, fichiers publics : {r['fichiers_publics']}")
        if etat["etat"] != "incomplet" or raison not in etat["manquants"][0] or raison not in dit or "absent" in voyant[3] + dit \
                or voyant[1] != "gris" or "Non relevés" not in contenu or "non relevées" not in contenu:
            erreurs.append(f"vérification : {etat}, {voyant}, {dit}")

        def cause(manquants):
            return diagnostic.causes_probables(d.parent, "entetes", 0, manquants)[0] if manquants else {"id": "", "passagere": False}

        if cause(etat["manquants"])["id"] != "verification" or cause(etat["manquants"])["passagere"]:
            erreurs.append(f"vérification, cause : {cause(etat['manquants'])}")

        demande = 'Accept-Signature: sig1=("@authority" "signature-agent");created;expires;tag="web-bot-auth"'
        for texte, attendu, attendue in (   # fin du relevé de la page d'accueil, raison, cause (vide : rien à reprendre)
                ("HTTP/1.1 429 Too Many Requests\n\n", "code 429 : trop de requêtes", "blocage"),
                (f"HTTP/2 429\n{demande}\n\n", "code 429 : trop de requêtes, signature de robot demandée", "signature_robots"),
                (f"HTTP/2 429\n{demande}\n\nrequête signée\n", "code 429 : trop de requêtes malgré la signature de robot envoyée", "signature_refusee"),
                ("HTTP/2 500\n\n", "code 500", "inconnue"), ("", "aucune réponse", "inconnue"),
                ("HTTP/1.1 302 Found\nLocation: /\n\n", "code 302", ""), ("HTTP/2 404\n\nrequête signée\n", "code 404", ""),
                ("HTTP/1.1 301 Moved\nLocation: /\n\nHTTP/1.1 200 OK\n\nrequête signée\n", "", ""),
                ("HTTP/1.1 301 Moved\nLocation: /\n\naucune réponse : curl: (28) Connection timed out\n",
                 "aucune réponse : curl: (28) Connection timed out", "delai")):
            (d / "entetes_accueil.txt").write_text(texte, encoding="utf-8")
            r, etat, *_ = resumer(d)
            obtenu = r["accueil_non_obtenu"], cause(etat["manquants"])["id"]
            if obtenu != (attendu, attendue) or bool(r["securite"]) != (not attendu) or etat["etat"] != ("incomplet" if attendue else "reussi"):
                erreurs.append(f"{texte!r} : {obtenu}, {etat['etat']}")

        (d / "entetes_accueil.txt").write_text("HTTP/2 200\n" + "".join(f"{n}: x\n" for n in entetes_resume.SECURITE) + "\n", encoding="utf-8")
        for ligne, couleur, texte in (   # réponse à http://exemple.example/ : rouge si le site n'y passe pas en https, pas si elle est inconnue
                ("403 0 redirection(s) -> http://exemple.example/", "rouge", "NON : une variante"),
                ("000 1 redirection(s) -> https://exemple.example/", "rouge", "NON : une variante"),   # https injoignable
                ("301 10 redirection(s) -> https://exemple.example/", "rouge", "NON : une variante"),   # boucle
                ("403 0 redirection(s) -> http://exemple.example/ (page de vérification)", "gris", "non vérifié : page de vérification"),
                ("429 0 redirection(s) -> http://exemple.example/", "gris", "non vérifié : trop de requêtes"),
                ("403 1 redirection(s) -> https://exemple.example/?a== (page de vérification)", "vert", "<td>oui</td>"),
                ("200 1 redirection(s) -> https://exemple.example/", "vert", "<td>oui</td>")):
            (d / "redirections.txt").write_text(f"== http://exemple.example/\n{ligne}\n", encoding="utf-8")
            _, _, voyant, contenu, _ = resumer(d)
            inconnue = "vérification" in ligne or "429" in ligne
            if voyant[1] != couleur or texte not in contenu or ("réponse du site inconnue" in contenu) != inconnue \
                    or ("HTTPS non vérifié" in voyant[3]) != (couleur == "gris"):
                erreurs.append(f"adresse http, « {ligne} » : {voyant}")
    return erreurs


@contextlib.contextmanager
def site_en_https(reponse):
    """Site d'essai en http et en https : curl, lancé par entetes_releve, y est mené quel que soit le nom d'hôte demandé.
    reponse(protocole, hôte, chemin, requête) ; rend [(protocole, hôte, chemin, signée)]."""
    recus = []

    def repondre(protocole):
        def r(chemin, requete):
            recus.append((protocole, requete.headers["Host"], chemin, all(requete.headers.get(n) for n in signature.NOMS)))
            return reponse(*recus[-1][:3], requete)
        return r

    with tempfile.TemporaryDirectory() as t:
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2",
                        "-subj", "/CN=essai", "-keyout", f"{t}/cle", "-out", f"{t}/certificat"], check=True, capture_output=True)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(f"{t}/certificat", f"{t}/cle")
        with serveur(repondre("http")) as (clair, _), serveur(repondre("https"), tls) as (chiffre, _), \
                unittest.mock.patch.object(entetes_releve, "CURL", (
                    *entetes_releve.CURL, "--insecure", "--noproxy", "*", "--connect-to", f":80:127.0.0.1:{clair}", "--connect-to", f"::127.0.0.1:{chiffre}")):
            yield recus


def controle_entetes_signature_par_hote():
    """bin/entetes, sur un site en https dont un seul nom d'hôte est signé : la réponse de l'autre, avec www., est dite inconnue. La
    signature ne part ni en clair, ni vers un autre port, ni vers l'hôte que curl lirait autrement que le kit dans une
    adresse piégée ou accentuée. Elle n'est ni sur la ligne de commande de curl, ni dans les fichiers relevés, même si le
    site la recopie dans sa réponse ; un ~/.curlrc n'y change rien."""
    erreurs, v = [], fabriquer()
    echappee = entetes_releve.urllib.parse.quote(v["Signature"], safe="")

    def reponse(protocole, hote, chemin, requete):
        if protocole == "http":
            return 301, {"Location": f"https://{hote}{chemin}"}, b""
        if not requete.headers.get("Signature"):
            return 403, {"cf-mitigated": "challenge"}, b""
        if chemin.startswith("/piege/"):
            return 302, {"Location": pieges[int(chemin[7:])]}, b""
        if chemin == "/echo":
            return 302, {"Location": f"https://autre.example/?{v['Signature']}&{echappee}"}, b""
        return 200, {"X-Frame-Options": "DENY", "X-Recu": v["Signature-Input"]}, v["Signature"].encode()

    pieges = [p.replace("SIGNE", "exemple.example").replace("AUTRE", "autre.example") for p in (
        "https://SIGNE\\@AUTRE/", "https://AUTRE\\@SIGNE/", "https://SIGNE%2F@AUTRE/", "https://AUTRE#@SIGNE/", "https://AUTRE?@SIGNE/", "https://SIGNE@AUTRE/",
        "https://AUTRE%2F@SIGNE/", "https://SIGNE\t@AUTRE/", "https://AUTRE\t@SIGNE/", "//AUTRE/", "https://SIGNE:8443/", "https://SIGNE.AUTRE/", "https://SIGNE./",
        "http://SIGNE/", "https:AUTRE/", "https://SIGNE/é b", "ftp://SIGNE/", "file:///etc/hostname")]
    with site_en_https(reponse) as recus, tempfile.TemporaryDirectory() as t, signatures(exemple_example=v, strasse_example=v, **{"xn--caf-dma_example": v}), \
            unittest.mock.patch.dict(os.environ, CURL_HOME=t), unittest.mock.patch.object(subprocess, "run", wraps=subprocess.run) as lances:
        Path(t, ".curlrc").write_text(f'location\ntrace-ascii = "{t}/trace"\n', encoding="utf-8")
        d = _dossier(t, "audit", "entetes")
        entetes_releve.relever(d, "https://exemple.example/", *entetes_releve.adresses("https://exemple.example/"))
        with contextlib.redirect_stdout(io.StringIO()):
            entetes_resume.principal(d, "https://exemple.example/")
        r = json.loads((d / "resume.json").read_text(encoding="utf-8"))
        obtenu = {u: (x["code"], x["redirections"], x.get("finale"), "refus" in x) for u, x in list(r["variantes"].items())[:4]}
        if obtenu != {f"{p}://{h}exemple.example/": ("403" if h else "200", int(p == "http"), f"https://{h}exemple.example/", bool(h))
                      for p in ("http", "https") for h in ("", "www.")} or r["accueil_non_obtenu"] or not r["securite"]["x-frame-options"]["present"]:
            erreurs.append(f"variantes : {obtenu}, {r['accueil_non_obtenu']!r}")
        finales = [entetes_releve.demander(f"https://exemple.example/piege/{n}")[-1] for n in range(len(pieges))]
        if any("Protocol" not in f.erreur or f.entetes for f in finales[-2:]) or finales[-3].url != "https://exemple.example/%E9%20b" \
                or ("https", "exemple.example", "/%E9%20b", True) not in recus:
            erreurs.append(f"autres protocoles ou adresse accentuée : {finales[-3:]}")
        echo = entetes_releve.demander("https://exemple.example/echo")[-1].url
        if echo != "https://autre.example/?[signature]&[signature]" or (d / "robots.txt").read_text(encoding="utf-8") != "[signature]":
            erreurs.append(f"signature recopiée par le site : {echo}")
        visibles = [f"{f.name} : {f.read_text(encoding='utf-8')}" for f in d.iterdir()] + [f"commande : {' '.join(a.args[0])}" for a in lances.call_args_list]
        trouvees = [x.partition(" : ")[0] for x in visibles if any(secret in x for secret in (*v.values(), echappee))]
        if trouvees or len(visibles) < 40 or Path(t, "trace").exists():
            erreurs.append(f"signature visible : {trouvees}, ou ~/.curlrc suivi")
        if any(signee != (protocole == "https" and hote == "exemple.example") for protocole, hote, _, signee in recus) \
                or len({hote for _, hote, *_ in recus}) < 4:   # l'autre site et ses sous-domaines ont bien été demandés
            erreurs.append(f"signature : {sorted({(p, h, s) for p, h, _, s in recus})}")
        for nom, demande in {"café.example": "xn--caf-dma.example", "CAFÉ.example": "xn--caf-dma.example", "straße.example": "strasse.example",
                             "perdu.example": "perdu.example", "été.example": "xn--t-9fab.example"}.items():
            recus.clear()
            entetes_releve.demander(f"https://{nom}/été ?q=à")
            if recus != [("https", demande, "/%C3%A9t%C3%A9%20?q=%C3%A0", demande in ("xn--caf-dma.example", "strasse.example"))]:
                erreurs.append(f"{nom} : {recus}")
    return erreurs


def controle_entetes_reponses_inhabituelles():
    """bin/entetes : réponse provisoire 103, en-tête mal formé, espace après l'adresse d'une redirection, plus de cent en-têtes, valeur
    accentuée, en-tête envoyé après le contenu : la page d'accueil est lue comme par un navigateur. Des en-têtes coupés en
    route ne passent pas pour absents, ni un fichier public coupé pour entier."""
    erreurs = []

    def reponse(chemin, requete):
        if chemin == "/boucle":
            return 302, {"Location": "/boucle"}, b""
        if chemin == "/coupee":
            requete.wfile.write(b"HTTP/1.1 103 Early Hints\r\n\r\n")
            requete.end_headers = requete.flush_headers   # sans la ligne vide qui les finit
            return 200, {"X-Frame-Options": "DENY"}, b""
        if chemin == "/":
            requete.wfile.write(b"HTTP/1.1 103 Early Hints\r\nLink: </a.css>; rel=preload\r\n\r\n")
            return 302, {"X-Mal forme": "a", "Location": "/suite/ "}, b"x" * 200_000
        if chemin == "/robots.txt":
            return 200, {"Content-Length": "100"}, b"User-agent"
        if chemin != "/suite/":
            return 404, {}, b""
        requete.protocol_version = "HTTP/1.1"
        return 200, {**{f"X-{n}": "a" for n in range(150)}, "X-Powered-By": "Société Ångstrom".encode().decode("latin-1"), "X-Frame-Options": "DENY",
                     "Content-Length": None, "Transfer-Encoding": "chunked"}, b"2\r\nok\r\n0\r\nX-Fin: a\r\n\r\n"

    with serveur(reponse) as (site, _), tempfile.TemporaryDirectory() as t:
        for chemin, raison in {"": "", "coupee": "aucune réponse lisible : en-têtes coupés en route"}.items():
            d = _dossier(t, "audit", "entetes")
            entetes_releve.relever(d, f"http://127.0.0.1:{site}/{chemin}", f"http://127.0.0.1:{site}", [])
            with contextlib.redirect_stdout(io.StringIO()):
                entetes_resume.principal(d, f"http://127.0.0.1:{site}/{chemin}")
            r = json.loads((d / "resume.json").read_text(encoding="utf-8"))
            obtenu = r["accueil_non_obtenu"], r["divulgation"].get("x-powered-by"), [n for n, x in r["securite"].items() if x["present"]]
            if obtenu != ((raison, None, []) if raison else ("", "Société Ångstrom", ["x-frame-options"])) \
                    or (b"X-Fin: a" in (d / "entetes_accueil.txt").read_bytes()) == bool(raison):
                erreurs.append(f"/{chemin} : {obtenu}")
            if (d / "robots.txt").exists() or r["fichiers_publics"]["robots.txt"] != "200":
                erreurs.append(f"robots.txt coupé en route : {r['fichiers_publics']}")
        boucle = [r.code for r in entetes_releve.demander(f"http://127.0.0.1:{site}/boucle")]
        if boucle != ["302"] * 21:
            erreurs.append(f"boucle de redirections : {boucle}")
    return erreurs


def controle_signature_abimee_ignoree():
    """Fichier des signatures retouché à la main : la signature abîmée n'est pas envoyée, et le message qui le dit ne la cite
    pas (urllib et lychee citeraient, eux, la valeur refusée) ; les autres servent encore."""
    v, saine, dit = fabriquer(), fabriquer(), io.StringIO()
    with signatures(saine_example=saine, vide_example={}, **{"127_0_0_1__9": {**v, "Signature": v["Signature"] + "\n"}}):
        with contextlib.redirect_stderr(dit), contextlib.redirect_stdout(dit):
            lues = signature.pour("https://127.0.0.1:9/"), signature.pour("https://saine.example/"), signature.lychee("https://127.0.0.1:9/")
            r = subprocess.run(["python", "-m", "kit", "acces", "https://127.0.0.1:9/"], capture_output=True, text=True,
                               env={**os.environ, "PYTHONPATH": f"{RACINE}/lib", "KIT_ACCES_SIGNE": "1"})
    texte = dit.getvalue() + r.stdout + r.stderr + lues[2]
    erreurs = [] if lues[0] == {} and lues[1] == saine else [f"envoyées : {[*lues[0]]}, {[*lues[1]]}"]
    if "signature de robot de 127.0.0.1:9 abîmée" not in texte or "de vide.example abîmée" not in texte or "saine" in texte:
        erreurs.append(f"message : {texte[:300]}")
    return erreurs + (["valeur citée"] if v["Signature"][6:40] in texte or v["Signature-Input"][60:100] in texte else [])


def controle_signature_renoncement():
    """429 qui redemande une signature malgré celle envoyée : l'exploration s'arrête au troisième refus, au quatrième si c'est la
    même page qui est redemandée. Un 503, un 429 sans cette demande, ou des refus isolés après beaucoup de pages obtenues,
    même par une passe précédente : attentes habituelles, arrêt au septième. La marque d'arrêt dit si la signature est en
    cause : non si le dernier refus ne la redemande pas, ou si c'est la durée totale des attentes qui est épuisée."""
    from scrapy import Request
    from scrapy.http import Response
    from scrapy.settings import Settings
    from scrapy_attente import AttenteRetryAfter

    def refus_avant_arret(code=429, signee=True, redemandee=True, obtenues=0, avant=0, meme_page=False, duree=10800):
        marque = Path(d) / "marque"
        marque.unlink(missing_ok=True)
        m = AttenteRetryAfter.from_crawler(types.SimpleNamespace(stats=Compteur(), settings=Settings({
            "KIT_SIGNEES": str(avant), "KIT_ATTENTE_TOTALE": str(duree), "KIT_MARQUE_RENONCE": str(marque)})))
        marques = lambda: {"kit_envoi": m.reprise_a, "kit_signee": signee}   # partie après la dernière attente
        for n in range(obtenues):
            q = Request(f"https://boutique.example/ok{n}", meta=marques())
            m.process_response(q, Response(q.url, status=200, request=q))
        entetes = {"Retry-After": "1", **({"Accept-Signature": 'sig1=("@authority" "signature-agent");created;expires;tag="web-bot-auth"'} if redemandee else {})}
        file = [Request(f"https://boutique.example/{n}") for n in "ab"]
        for n in range(1, 40):
            q = file.pop(0)
            q.meta.update(marques())
            suite = m.process_response(q, Response(q.url, status=code, headers=entetes, request=q))
            if m.renonce:
                return n, marque.read_text(encoding="utf-8").splitlines()[1:] == ["signature"]
            file.insert(0 if meme_page else 1, suite if isinstance(suite, Request) else Request(f"https://boutique.example/autre{n}"))
        return None

    class Compteur:
        def inc_value(self, *a):
            pass
        set_value = inc_value

    logging.disable(logging.CRITICAL)
    try:
        with tempfile.TemporaryDirectory() as d:
            lus = {nom: refus_avant_arret(**r) for nom, r in {
                "signature non reconnue": {}, "après dix pages": {"obtenues": 10}, "série de refus après 200 pages": {"obtenues": 200},
                "même page, après 25 pages": {"obtenues": 25, "meme_page": True}, "200 pages d'une passe précédente": {"avant": 200},
                "durée épuisée": {"obtenues": 200, "duree": 4}, "durée épuisée au dernier refus d'une page": {"obtenues": 200, "duree": 63, "meme_page": True}, "503": {"code": 503}, "429 ordinaire": {"redemandee": False}, "sans signature": {"signee": False}}.items()}
    finally:
        logging.disable(logging.NOTSET)
    attendus = {"signature non reconnue": (3, True), "après dix pages": (3, True), "série de refus après 200 pages": (7, True), "même page, après 25 pages": (4, True),
                "200 pages d'une passe précédente": (7, True), "durée épuisée": (4, False), "durée épuisée au dernier refus d'une page": (7, False), "503": (7, False), "429 ordinaire": (7, False), "sans signature": (7, False)}
    return [] if lus == attendus else [f"refus avant l'arrêt, signature en cause : {lus}"]


def controle_signature_conclusion_de_l_exploration():
    """Ce que le relevé permet de dire : signature non reconnue, absente, ou expirée pendant l'exploration ; rien si les refus ne
    la demandent pas, ou s'ils sont rares et que l'exploration n'a pas été arrêtée par eux."""
    import pandas as pd
    demande = 'sig1=("@authority" "signature-agent");created;expires;tag="web-bot-auth"'

    def releve(*groupes):   # (nombre, statut, signée, le refus demande une signature)
        return pd.DataFrame([{"url": f"https://boutique.example/{i}", "status": s, "kit_signee": signee, "resp_headers_accept-signature": demande if d else None}
                             for i, (n, s, signee, d) in enumerate(groupes) for _ in range(n)])
    envoyee, demandee, refusee = ({f"signature_robots_{x}": True} for x in ("envoyee", "demandee", "refusee"))
    signees, refus_signes, refus_nus = (50, 200, True, False), (3, 429, True, True), (5, 429, None, True)
    cas = [("tout obtenu", releve(signees), None, envoyee), ("non reconnue", releve((2, 200, True, False), refus_signes), None, envoyee | demandee | refusee),
           ("un refus isolé", releve(signees, (1, 429, True, True)), None, envoyee), ("429 qui ne demande rien", releve((9, 429, True, False)), None, envoyee),
           ("503 seuls", releve((9, 503, True, True)), None, envoyee), ("sans signature", releve((1, 200, None, False), refus_nus), None, demandee),
           ("expirée en route", releve(signees, refus_nus), None, envoyee | demandee), ("refus d'avant la signature", releve(signees), releve(signees, refus_nus), envoyee),
           ("refus d'une exploration antérieure", releve((3, 200, None, False)), releve(refus_nus), demandee), ("relevé sans ces colonnes", pd.DataFrame([{"url": "x", "status": 200}]), None, {})]
    cas = [(*c, False) for c in cas] + [("arrêtée malgré la signature", releve((200, 200, True, False), refus_signes), None, envoyee | demandee | refusee, True),
                                        ("arrêtée par des 503", releve((200, 200, True, False), (1, 429, True, True), (9, 503, True, False)), None, envoyee, False),
                                        ("expirée en route, après un refus isolé", releve((200, 200, True, False), (1, 429, True, True), refus_nus), None, envoyee | demandee, False)]
    erreurs = []
    for expiree in (False, True):
        with signatures(**({"boutique_example": fabriquer(fin=-10)} if expiree else {})):
            for nom, nouvelles, toutes, attendu, arretee in cas:
                with contextlib.redirect_stdout(io.StringIO()) as dit:
                    lu = seo_advertools.limiteur_de_robots(nouvelles, nouvelles if toutes is None else toutes, "https://boutique.example/", arretee)
                etat = lu.pop("signature_robots_etat", "")
                if lu != attendu or ("a expiré le" in etat) != (expiree and "signature_robots_demandee" in attendu and "signature_robots_refusee" not in attendu):
                    erreurs.append(f"{nom} : {lu}, « {etat} »")
                if ("malgré la signature" in dit.getvalue()) != ("signature_robots_refusee" in attendu) or ("il demande une signature" in dit.getvalue()) != (
                        "signature_robots_demandee" in attendu and "signature_robots_refusee" not in attendu):
                    erreurs.append(f"{nom}, annoncé : {dit.getvalue()}")
    return erreurs


def controle_signature_d_une_passe_a_l_autre():
    """Exploration signée d'un serveur local. Trois refus passagers au début de la passe du sitemap, après 71 pages obtenues :
    surmontés. Site qui ne sert plus rien après soixante pages : exploration arrêtée au cinquième refus, et la cause est dite.
    Une page refusée à part, puis un arrêt dû à d'autres refus, qui ne demandent aucune signature : elle n'est pas accusée."""
    refus = {"Retry-After": "1", "Accept-Signature": 'sig1=("@authority" "signature-agent");created;expires;tag="web-bot-auth"'}

    def essai(refuser):
        """refuser(chemin, pages déjà servies, refus déjà opposés) : faux, vrai ou en-têtes du refus → (ce que resume.json en
        dit, pages servies, refus opposés)."""
        servies, refusees = set(), []

        def reponse(chemin, requete):
            site = f"http://{requete.headers['Host']}"
            if chemin == "/robots.txt":
                return 200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n"
            if chemin == "/sitemap.xml":
                return 200, {"Content-Type": "application/xml"}, ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(
                    f"<url><loc>{site}/plan/{n}</loc></url>" for n in range(4)) + "</urlset>").encode()
            if entetes := refuser(chemin, len(servies), len(refusees)):
                refusees.append(chemin)
                return 429, refus if entetes is True else entetes, b""
            servies.add(chemin)
            return 200, {"Content-Type": "text/html; charset=utf-8"}, "".join(f'<a href="/p/{n}">{n}</a>' for n in range(70)).encode()

        resume = explorer(reponse, signee=True)[1]
        return {c for c in resume if c.startswith("signature_robots_") or c == "exploration_arretee"}, len(servies), len(refusees)

    passagers = essai(lambda chemin, servies, refusees: chemin.startswith("/plan/") and refusees < 3)
    durables = essai(lambda chemin, servies, refusees: servies >= 60)
    autres = essai(lambda chemin, servies, refusees: chemin == "/p/69" or chemin.startswith("/plan/") and {"Retry-After": "1"})
    erreurs = [] if passagers == ({"signature_robots_envoyee"}, 75, 3) else [f"refus passagers : {passagers}"]
    if durables != ({"signature_robots_envoyee", "signature_robots_demandee", "signature_robots_refusee", "exploration_arretee"}, 60, 5):
        erreurs.append(f"refus durables : {durables}")
    if autres[:2] != ({"signature_robots_envoyee", "exploration_arretee"}, 70):
        erreurs.append(f"arrêt sans rapport avec la signature : {autres}")
    return erreurs


def controle_signature_configuration_de_lychee():
    """lychee ne regarde ni le protocole ni le port d'un hôte : pas de signature en http, une seule table par nom, celle de
    l'hôte exact ; chaque valeur seule sur sa ligne, car lychee recopie dans son message la ligne qu'il refuse."""
    v, autre, erreurs = fabriquer(), fabriquer(), []
    with signatures(boutique_internal__8443=autre, boutique_internal=v, **{"www_boutique_internal": autre, "ma-boutique_internal": v, "127_0_0_1__9": v}) as d:
        texte = signature.lychee("https://boutique.internal/")
        lu = tomllib.loads(texte)
        if {n: h["headers"] for n, h in lu["hosts"].items()} != {"boutique.internal": v, "www.boutique.internal": autre}:
            erreurs.append(f"tables : {sorted(lu['hosts'])}, valeurs de l'hôte exact {lu['hosts'].get('boutique.internal', {}).get('headers') == v}")
        if tomllib.loads(signature.lychee("https://boutique.internal:8443/"))["hosts"]["boutique.internal"]["headers"] != autre:
            erreurs.append("valeurs d'un autre port que celui du site")
        if "remap" in tomllib.loads(signature.lychee("http://127.0.0.1:9/")):
            erreurs.append("serveur du poste réécrit en https")
        secrets = [x for s in (v, autre) for x in (s["Signature"][6:40], signature.parametres(s["Signature-Input"])["nonce"][:30])]
        lignes = [l for l in texte.splitlines() if any(x in l for x in secrets)]
        if len(lignes) != 4 or not all(re.fullmatch(r'"Signature(-Input)?" = ".*"', l) for l in lignes):
            erreurs.append(f"{len(lignes)} ligne(s) portent une valeur secrète, au lieu de 4 qui ne portent qu'elle")
        page = d / "page.html"
        for url, liens in (("https://boutique.internal/", {
                "http://boutique.internal/a?b=1": "https://boutique.internal/a?b=1", "http://boutique.internal": "https://boutique.internal/",
                "http://www.boutique.internal/": "https://www.boutique.internal/", "https://boutique.internal/c": None, "http://boutique.internal:8080/": None,
                "http://boutique.internal.pirate.internal/": None, "http://xboutique.internal/": None, "http://boutiquexinternal.internal/": None}),
                ("https://ma-boutique.internal/", {"http://ma-boutique.internal/a": "https://ma-boutique.internal/a"})):
            page.write_text("".join(f'<a href="{l}">x</a>' for l in liens), encoding="utf-8")
            r = subprocess.run(["bash", "-c", 'lychee --config "$1/config/lychee.toml" --config <(python -m signature lychee "$2") --dump "$3"', "-", str(RACINE), url, str(page)],
                               capture_output=True, text=True, stdin=subprocess.DEVNULL)
            if r.returncode or set(r.stdout.split()) != {fin or l for l, fin in liens.items()}:
                erreurs.append(f"adresses demandées par lychee pour {url} (code {r.returncode}) : {r.stdout.split()} {r.stderr[:200]}")
    return erreurs


def controle_signature_authenticite():
    """Contrôle à la saisie avec la clé publique de la plateforme : bon hôte, variante www., fausse, clé inconnue, hors ligne."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    cle, h = Ed25519PrivateKey.generate(), "boutique.example"
    x = base64.urlsafe_b64encode(cle.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode().rstrip("=")
    jwk = {"kty": "OKP", "crv": "Ed25519", "x": x, "kid": "cle-inventee"}
    bonne, nommee = fabriquer(h, cle), fabriquer(h, cle, 'sig1="https://plateforme.example"', composants='"@authority" "signature-agent";key="sig1"')
    erreurs, avant = [], signature.ANNUAIRES
    try:
        for reponse in (jwk, {"keys": [{"kty": "RSA", "kid": "autre"}, jwk]}):
            with serveur(lambda c, _: (200, {"Content-Type": "application/json"}, json.dumps(reponse).encode())) as (port, _):
                signature.ANNUAIRES = {"https://plateforme.example": f"http://127.0.0.1:{port}/cles"}
                for nom, v, attendu in (("bonne", bonne, h), ("agent nommé", nommee, h), ("créée pour www.", fabriquer("www." + h, cle), "www." + h),
                                        ("autre domaine", fabriquer("autre.example", cle), ""), ("fausse", fabriquer(h), ""),
                                        ("clé inconnue", fabriquer(h, cle, keyid="x"), None), ("plateforme inconnue", {**bonne, "Signature-Agent": '"https://x.example"'}, None)):
                    if (vu := signature.verifier(v, h)) != attendu:
                        erreurs.append(f"{nom} : {vu!r} au lieu de {attendu!r}")
                with signatures() as d:   # enregistrée sous le nom pour lequel elle a été créée, et c'est dit
                    (d / "message.txt").write_text(message(fabriquer("www." + h, cle)), encoding="utf-8")
                    dit = io.StringIO()
                    with contextlib.redirect_stdout(dit):
                        signature.enregistrer(h, str(d / "message.txt"))
                    if list(signature.lire()) != ["www." + h] or "créée pour www.boutique.example, pas pour boutique.example" not in dit.getvalue():
                        erreurs.append(f"enregistrée pour {list(signature.lire())} : {dit.getvalue()}")
                    for cas, attendu, exclu in (({}, "authenticité vérifiée", "non contrôlée"), ({"keyid": "x"}, "authenticité non contrôlée", "vérifiée")):
                        (d / "message.txt").write_text(message(fabriquer(h, cle, **cas)), encoding="utf-8")
                        with contextlib.redirect_stdout(io.StringIO()) as dit:
                            signature.enregistrer(h, str(d / "message.txt"))
                        if attendu not in dit.getvalue() or exclu in dit.getvalue():
                            erreurs.append(f"{attendu} : {dit.getvalue()}")
        if signature.verifier(bonne, h) is not None:   # serveur arrêté
            erreurs.append("hors ligne : réponse affirmative")
    finally:
        signature.ANNUAIRES = avant
    return erreurs


def controle_signature_collee_au_terminal():
    """Message collé dans un vrai terminal : rien ne s'affiche, la suite du collage n'est pas exécutée, l'écho revient."""
    import pty
    import select
    import signal
    v = fabriquer()

    def fermer():   # quoi qu'il soit arrivé : ni terminal bloqué, ni programme oublié, ni attente sans fin
        with contextlib.suppress(OSError):
            os.write(fd, b"\x03\rexit\r")
        for n in range(50):
            with contextlib.suppress(OSError):
                if select.select([fd], [], [], 0.1)[0]:
                    os.read(fd, 65536)
            if os.waitpid(pid, os.WNOHANG)[0]:
                break
        else:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        os.close(fd)

    with signatures() as d, contextlib.ExitStack() as fin_du_controle:
        temoin = d / "commande-executee"
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(RACINE)
            os.execvp("bash", ["bash", "--norc", "--noprofile", "-i"])
        fin_du_controle.callback(fermer)
        vu = b""

        def attendre(motif, delai=20):
            nonlocal vu
            fin = time.monotonic() + delai
            while time.monotonic() < fin and motif.encode() not in vu:
                if select.select([fd], [], [], 0.2)[0]:
                    vu += os.read(fd, 65536)
            return motif.encode() in vu

        os.write(fd, b"bin/signature https://boutique.example/\r")
        erreurs = [] if attendre("Ctrl+C pour abandonner") else ["invite absente"]
        entier = message(v)
        moitie = entier.index("Signature-Agent")
        os.write(fd, entier[:moitie].replace("\n", "\r").encode())
        erreurs += [] if attendre("Il manque encore : Signature-Agent") else ["valeur manquante non signalée"]
        os.write(fd, f"{entier[moitie:]}\ntouch {temoin}\n".replace("\n", "\r").encode())
        erreurs += [] if attendre("signature de robot enregistrée pour boutique.example") else ["non enregistrée"]
        os.write(fd, b"stty -a | grep -ow -- '-*echo'; echo fin-$((40+2))\r")
        erreurs += [] if attendre("fin-42") else ["terminal bloqué"]
        texte = vu.decode("utf-8", "replace")
        signature.signatures.cache_clear()
        if signature.pour("https://boutique.example/") != v:
            erreurs.append("valeurs mal enregistrées")
        if any(s in texte for s in (v["Signature"][6:40], v["Signature-Input"][60:100])) or "Voici les valeurs" in texte:
            erreurs.append("message affiché dans le terminal")
        if temoin.exists() or "06 00 00" in texte:
            erreurs.append("fin du collage passée à l'interpréteur de commandes")
        if "\n-echo" in texte.replace("\r", ""):
            erreurs.append("écho du terminal non rétabli")
    return erreurs


def principal(motif=""):
    code = 0
    for nom, controle in [(n, f) for n, f in globals().items() if n.startswith("controle_") and motif in n]:
        try:
            erreurs = controle()
        except Exception as e:  # noqa: BLE001 — une erreur inattendue est un échec du contrôle, pas un plantage
            erreurs = [repr(e)]
        print(f"{'ÉCHEC' if erreurs else 'OK':<10} {nom.removeprefix('controle_').replace('_', ' ')}"
              + "".join(f"\n             {e}" for e in erreurs[:8]))
        code = code or int(bool(erreurs))
    return code


if __name__ == "__main__":
    sys.exit(principal(*sys.argv[1:2]))
