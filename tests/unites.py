# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Contrôles des fonctions pures du kit : ni site, ni navigateur, ni réseau (quelques secondes).

  python3 tests/unites.py [MOTIF]     (MOTIF : ne lance que les contrôles dont le nom le contient)

Chaque fonction controle_* renvoie la liste de ses erreurs, vide si tout est conforme. Lancé aussi par
tests/verifier.sh. Code de retour : 0 si conforme.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "lib"))
os.environ["PATH"] = f"{RACINE}/.venv/bin:{Path.home()}/.local/bin:{os.environ['PATH']}"

import liens_resume  # noqa: E402
import seo_advertools  # noqa: E402
from kit import est_page, lire_liste  # noqa: E402

B = "http://127.0.0.1:9"   # jamais demandée ; lychee écarte d'office les domaines .example et .test
AGISSENT = [f"{B}{c}" for c in (
    "/buy/55372874744186:1?ucp/version=2026-08-25", "/cart/55372874744186:1,56982383591802:2", "/cart/123%3A1",
    "/cart/add?id=1", "/cart/add.js", "/fr/cart/add", "/cart/change?line=1&quantity=0", "/cart/clear", "/checkout/cart/add/product/3/",
    "/?add-to-cart=12", "/boutique/?orderby=price&add-to-cart=12", "/panier/?remove_item=ab12&_wpnonce=1", "/?wc-ajax=add_to_cart",
    "/checkout-link/?products=12:1", "/panier?add=1&id_product=3&token=x", "/panier?id_product=3&delete=1",
    "/?edd_action=add_to_cart&download_id=4", "/account/logout", "/customer/account/logout/", "/mon-compte/customer-logout/",
    "/?mylogout=", "/wp-login.php?action=logout&_wpnonce=1", "/user/logout?token=x", "/index.php?option=com_users&task=user.logout")]
PAGES = [f"{B}{c}" for c in (
    "/", "/cart", "/cart/", "/panier", "/checkout/", "/collections/all?page=2", "/products/buy-1-get-1", "/blogs/infos/cart/additions",
    "/account/login", "/mon-compte/", "/?p=12", "/blog/add-to-cart-ou-acheter/", "/search?q=add", "/a/buy/12", "/pages/logout-info")]


def controle_adresses_action():
    """Une adresse qui agit dès qu'on l'ouvre est écartée partout : listes de pages, exploration, lychee, résumé."""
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
    # lychee lit les mêmes motifs, avec le moteur d'expressions de Rust (--dump : liens à vérifier, sans les demander)
    motifs = lire_liste(RACINE / "config/adresses_action.txt")
    with tempfile.TemporaryDirectory() as d:
        page = Path(d) / "page.html"
        page.write_text("".join(f'<link rel="alternate" href="{u.replace("&", "&amp;")}">' for u in AGISSENT + PAGES), encoding="utf-8")
        r = subprocess.run(["lychee", "--config", str(RACINE / "config/lychee.toml"), "--dump",
                            *(x for m in motifs for x in ("--exclude", m)), str(page)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    vus = {l.split(" ")[0] for l in r.stdout.splitlines()}
    if r.returncode or not vus:
        erreurs.append(f"lychee --dump : code {r.returncode}, {r.stderr.strip()[:200]}")
    erreurs += [f"non exclue de lychee : {u}" for u in AGISSENT if u in vus]
    erreurs += [f"page ordinaire écartée de lychee : {u}" for u in PAGES if u not in vus]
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
            *([l["lien"] for l in liens_resume.csv.DictReader(open(d / f, encoding="utf-8"))] for f in ("liens_casses.csv", "a_verifier.csv")))


def lien(url, code=None, texte=""):
    return {"url": url, "status": {"text": texte, **({"code": code} if code else {})}}


def controle_resume_sans_adresses_action():
    """Relevé d'une version antérieure, qui ouvrait les adresses d'achat (403, 429) : ni cassées, ni à vérifier, ni
    comptées comme un blocage ; relevé actuel : écartées par lychee, comptées à part."""
    p = B + "/produit"
    refusees = [lien(f"{B}/buy/{n}:1", 429) for n in range(5)]
    with tempfile.TemporaryDirectory() as d:
        r, casses, verifier = resumer(d, error_map={p: [lien(AGISSENT[0], 403), lien(B + "/absente", 404), *refusees]})
        a_revoir = liens_resume.a_reverifier(d, B + "/")
        ancien = (casses, verifier, r["adresses_action"], a_revoir) == ([B + "/absente"], [], 0, {})
        r, casses, verifier = resumer(d, excluded_map={p: [lien(AGISSENT[0]), lien("https://www.facebook.com/x")]})
        actuel = (casses, verifier, r["adresses_action"]) == ([], ["https://www.facebook.com/x"], 1)
    return ([] if ancien else [f"ancien relevé : {casses}, {verifier}, {a_revoir}"]) + ([] if actuel else [f"relevé actuel : {casses}, {verifier}, {r}"])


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
