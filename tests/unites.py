# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Contrôles des fonctions du kit une à une, sans site témoin ni navigateur, sur le poste seul (une vingtaine de secondes).

  python3 tests/unites.py [MOTIF]     (MOTIF : ne lance que les contrôles dont le nom le contient)

Chaque fonction controle_* renvoie la liste de ses erreurs, vide si tout est conforme. Lancé aussi par
tests/verifier.sh. Code de retour : 0 si conforme.
"""
import base64
import contextlib
import csv
import http.server
import io
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "lib"))
os.environ["PATH"] = f"{RACINE}/.venv/bin:{Path.home()}/.local/bin:{os.environ['PATH']}"

import a11y_resume  # noqa: E402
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
    # lychee lit les mêmes motifs, avec le moteur d'expressions de Rust (--dump : liens à vérifier, sans les demander)
    motifs = lire_liste(RACINE / "config/adresses_action.txt")
    with tempfile.TemporaryDirectory() as d:
        page = Path(d) / "page.html"
        reseau = "https://www.facebook.com/page"   # écartée par config/lychee.toml, que les --exclude complètent sans la remplacer
        page.write_text("".join(f'<link rel="alternate" href="{u.replace("&", "&amp;")}">' for u in [reseau, *AGISSENT, *PAGES]), encoding="utf-8")
        r = subprocess.run(["lychee", "--config", str(RACINE / "config/lychee.toml"), "--dump",
                            *(x for m in motifs for x in ("--exclude", m)), str(page)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    vus = {l.split(" ")[0] for l in r.stdout.splitlines()}
    if r.returncode or not vus:
        erreurs.append(f"lychee --dump : code {r.returncode}, {r.stderr.strip()[:200]}")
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


def controle_liens_formulaires_et_robots():
    """Adresse d'envoi d'un formulaire, refus d'un autre site au robot : à vérifier, pas cassés. Restent cassés : une
    vraie 404, un refus du site à ses propres pages, une adresse de formulaire visée aussi par un lien ou ouverte en GET, ou
    dont le serveur ne répond pas, un fichier absent d'un hébergement de fichiers (403 pour tout le monde)."""
    erreurs = []
    p, q = B + "/produit", B + "/autre"
    injoignable, fichier = "https://formulaire.invalid/envoi", "https://seau.s3.eu-west-3.amazonaws.com/notice.pdf"
    en_erreur = [lien(injoignable), lien(fichier, 403), lien("https://faux-amazonaws.com/x", 403), lien(B + "/localization", 404), lien(B + "/contact#formulaire", 404), lien(B + "/recherche", 404), lien(B + "/commande", 405),
                 lien(B + "/compte", 403), lien("http://127.0.0.2/compte", 406), lien("http://127.0.0.2/prive", 401), lien("http://127.0.0.2/perdue", 404)]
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
                                                                 (B + "/commande", "POST"), (injoignable, "POST"))],
            ["page", "adresse", "methode"])
        inventaire.ecrire_csv(Path(d) / "inventaire/liens.csv", [{"source": q, "cible": B + "/commande"}], ["source", "cible"])
        r, casses, verifier = resumer(dossier, **cartes)
        attendus = {B + "/recherche", B + "/commande", B + "/compte", "http://127.0.0.2/perdue", injoignable, fichier}
        a_verifier = {B + "/localization", B + "/contact#formulaire", "http://127.0.0.2/compte", "http://127.0.0.2/prive", "https://faux-amazonaws.com/x"}
        if set(casses) != attendus or set(verifier) != a_verifier or r["liens_casses"] != 6 or r["a_verifier_navigateur"] != 5:
            erreurs.append(f"cassés {sorted(set(casses))}, à vérifier {sorted(set(verifier))}")
        if r["a_verifier_par_famille"].get(liens_resume.FORMULAIRE) != 2:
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
    return erreurs


def controle_formulaires_d_une_page():
    """Adresse et méthode d'envoi de chaque formulaire, boutons qui envoient ailleurs compris ; hors formulaire : GET."""
    a = inventaire.AnalyseurPage()
    a.feed('<form method=post action=/a><button formaction=/b></button><input type=submit formaction=/c formmethod=get></form>'
           '<button formaction=/d></button><form action=/e></form><form method=POST></form>')
    attendu = [("/a", "POST"), ("/b", "POST"), ("/c", "GET"), ("/d", "GET"), ("/e", "GET")]
    return [] if a.formulaires == attendu else [f"relevés : {a.formulaires}"]


@contextlib.contextmanager
def serveur(reponse):
    """Serveur local : reponse(chemin, requête) → (code, en-têtes, corps) ; Content-Length ajouté, sauf valeur None.
    Rend (port, [(chemin, en-têtes de signature reçus)])."""
    recus = []

    class G(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            recus.append((self.path, sorted(n for n in signature.NOMS if self.headers.get(n))))
            code, entetes, corps = reponse(self.path, self)
            self.send_response(code)
            for n, v in {"Content-Length": str(len(corps)), **entetes}.items():
                if v is not None:
                    self.send_header(n, v)
            self.end_headers()
            if self.command == "GET":
                self.wfile.write(corps)
        do_HEAD = do_GET

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), G)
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
    dans cette taille ; images du seul sitemap à part ; poids inconnu dit, pas compté 0."""
    pages = {"/": ["/cdn/shop/files/a.jpg?v=1&width=300", "/cdn/shop/files/a.jpg?height=80", "/cdn/shop/files/sans-poids.png?width=300", "/perdue.png", "data:image/gif;base64,R0lG"],
             "/b": ["/cdn/shop/files/a.jpg?v=1&width=600", "/logo.png"]}

    def reponse(chemin, requete):
        fichier, _, parametres = chemin.partition("?")
        if fichier in pages:
            corps = "".join(f'<img src="{s.replace("&", "&amp;")}" alt="">' for s in pages[fichier])
            return 200, {"Content-Type": "text/html; charset=utf-8"}, corps.encode()
        if fichier == "/sitemap.xml":
            site = f"http://{requete.headers['Host']}"
            images = "".join(f"<image:image><image:loc>{site}/cdn/shop/files/{f}?v=2</image:loc></image:image>" for f in ("a.jpg", "jamais-affichee.jpg", "muette.jpg"))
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
                "/cdn/shop/files/muette.jpg?v=2": ("", "sitemap")}
    erreurs = [] if medias == attendus else [f"medias.csv : {medias}"]
    resume = {c: r.get(c) for c in ("images", "images_mo", "images_non_pesees", "images_sitemap", "images_sitemap_mo", "images_sitemap_non_pesees")}
    if resume != {"images": 4, "images_mo": 0.1, "images_non_pesees": 1, "images_sitemap": 2, "images_sitemap_mo": 0.1, "images_sitemap_non_pesees": 1}:
        erreurs.append(f"résumé : {resume}")
    lourdes = [i["url"].removeprefix(racine) for i in r["images_lourdes"]]
    if lourdes != ["/logo.png", "/cdn/shop/files/a.jpg?v=1&width=600", "/cdn/shop/files/sans-poids.png?width=300"]:
        erreurs.append(f"plus lourdes : {lourdes}")
    for nombre, *adresses in (
            (1, "https://boutique.example/cdn/shop/files/a.jpg?v=1&width=300&height=200&crop=center", "https://cdn.shopify.com/s/files/1/0123/4567/8901/files/a.jpg?v=2"),
            (2, "https://x.example/_next/image?url=%2Fa.jpg&w=640&q=75", "https://x.example/_next/image?url=%2Fa.jpg&w=1080&q=75", "https://x.example/_next/image?url=%2Fb.jpg&w=640&q=75"),
            (2, "https://x.example/vignette.php?id=1", "https://x.example/vignette.php?id=2")):
        fichiers = {inventaire.fichier_image(u) for u in adresses}
        if len(fichiers) != nombre:
            erreurs.append(f"{len(fichiers)} fichier(s) au lieu de {nombre} : {adresses}")
    largeurs = [inventaire.largeur_demandee("https://x.example/a.jpg" + q) for q in (
        "?w=640", "?resize=300%2C200&ssl=1", "?fit=1024,683", "?height=80", "?height=80&Width=1200", "?v=3", "")]
    if largeurs != [640, 300, 1024, 80, 1200, float("inf"), float("inf")]:
        erreurs.append(f"largeurs demandées : {largeurs}")
    return erreurs


def controle_synthese_des_images():
    """Tableau des contenus : nouveau résumé (images des pages, du sitemap à part) et résumé d'une version antérieure."""
    base = {"pages_analysees": 2, "generateurs": [], "sans_lang": 0, "sans_og_image": 0, "sans_donnees_structurees": 0, "liens_internes": 1,
            "liens_externes": 0, "liens_ancre_vide": 0, "images": 3, "images_mo": 1.5, "images_lourdes": [{"url": "https://e.example/a.jpg?width=600", "ko": 6}],
            "videos": 0, "videos_indisponibles": 0}
    erreurs = []
    for ajout, voulus, exclus in (
            ({}, ("Images (fichiers originaux)", "3 images, 1,5"), ("Images des pages", "sitemap", "que la page demande")),
            ({"images_non_pesees": 1, "images_sitemap": 2, "images_sitemap_mo": 80.1, "images_sitemap_non_pesees": 5},
             ("Images des pages", "sans compter 1 image(s) au poids inconnu", "2 images, 80,1", "sans compter 5 image(s)", "que la page demande"), ("fichiers originaux",)),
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
    listes = {"/c?page=2": "suite", "/c?page=1": "", "/blog/page/3/": "suite", "/blog/page/1/": "", "/?paged=4&tri=date": "suite", "/?p=12": "", "/page/contact": "",
              "/c?page=deux": "", "/search": "recherche", "/fr/search?q=a": "recherche", "/?s=": "recherche", "/search/mot/": "recherche", "/research": "",
              "/recherche/equipe": "", "/search-engine": "", "/": ""}
    for chemin, attendu in listes.items():
        u = "https://boutique.example" + chemin
        lu = "suite" if seo_advertools.suite_de_liste(u) else "recherche" if seo_advertools.recherche_interne(u) else ""
        if lu != attendu:
            erreurs.append(f"{chemin} : « {lu} » au lieu de « {attendu} »")
    return erreurs


def controle_exploration_de_boutique():
    """Exploration complète d'une petite boutique locale : une liste sur deux pages, son tri, la recherche et un logo en
    guise de H1. Signalés : la première page redonnée en ?page=1 (même titre, adresse à paramètre) et le tri ; pas
    signalés : la page 2, la recherche, le H1 en image, l'image de repli de la vidéo."""
    def page(titre, h1, corps="", canonique=""):
        return ('<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                f'<title>{titre}</title><meta name="description" content="Description de {titre}, assez longue pour ne pas être signalée comme trop courte.">'
                f'{canonique}</head><body><header></header><nav></nav><main><h1>{h1}</h1>{corps}</main><footer></footer></body></html>').encode()

    def reponse(chemin, requete):
        site = f"http://{requete.headers['Host']}"
        canonique = f'<link rel="canonical" href="{site}{chemin}">'
        fichier = chemin.partition("?")[0]
        if fichier == "/robots.txt":
            return 200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n"
        corps = {"/": page("Accueil de la boutique témoin", '<a href="/"><img src="/logo.png" alt="Boutique témoin"></a>',
                           '<video><img src="/repli.jpg"></video>' + "".join(f'<a href="{a}">{a[1:]}</a> ' for a in ("/bijoux", "/search", "/vide")), canonique),
                 "/bijoux": page("Bijoux faits main", "Bijoux", "".join(f'<a href="/bijoux{q}">{q[1:]}</a> ' for q in ("?page=1", "?page=2", "?tri=prix")), canonique),
                 "/search": page("Bijoux faits main", "Bijoux", "", canonique),
                 "/vide": page("Page au logo sans nom", '<img src="/logo.png" alt="">', "", canonique)}.get(fichier)
        return (200, {"Content-Type": "text/html; charset=utf-8"}, corps) if corps else (404, {}, b"")

    reglages = {"KIT_ALLURE_SEO_DELAI": "0.01"}   # serveur du poste : pas d'attente entre les pages
    with serveur(reponse) as (port, _), signatures(), tempfile.TemporaryDirectory() as d:
        racine = f"http://127.0.0.1:{port}"
        os.environ.update(reglages)
        logging.disable(logging.INFO)   # advertools annonce chaque lecture
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = seo_advertools.principal(racine + "/", d)
        finally:
            logging.disable(logging.NOTSET)
            for n in reglages:
                os.environ.pop(n)
        with open(Path(d) / "problemes.csv", encoding="utf-8") as f:
            constats = [(l["code"], l["url"].removeprefix(racine)) for l in csv.DictReader(f)]
        with open(Path(d) / "pages.csv", encoding="utf-8") as f:
            pages = {l["url"].removeprefix(racine) for l in csv.DictReader(f)}
    erreurs = [f"code {code}"] if code else []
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
        "adresse sans guillemets": simple.replace(v["Signature-Agent"], v["Signature-Agent"].strip('"')),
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


def controle_signature_inutilisable_refusee():
    """Texte incomplet ou signature inutilisable : refus qui dit pourquoi, sans citer aucune valeur."""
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
                                   capture_output=True, text=True, stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONPATH": f"{RACINE}/lib"})
                duree = time.monotonic() - debut
                if q.returncode or {len(e) for _, e in recus} != {3} or {len(e) for _, e in recus_tiers} != {0} or duree < 0.7:
                    erreurs.append(f"lychee : code {q.returncode}, site {recus}, tiers {recus_tiers}, {duree:.1f} s, {q.stderr[:200]}")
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
                               capture_output=True, text=True, stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONPATH": f"{RACINE}/lib"})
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
        if signature.verifier(bonne, h) is not None:   # serveur arrêté
            erreurs.append("hors ligne : réponse affirmative")
    finally:
        signature.ANNUAIRES = avant
    return erreurs


def controle_signature_collee_au_terminal():
    """Message collé dans un vrai terminal : rien ne s'affiche, la suite du collage n'est pas exécutée, l'écho revient."""
    import pty
    import select
    v = fabriquer()
    with signatures() as d:
        temoin = d / "commande-executee"
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(RACINE)
            os.execvp("bash", ["bash", "--norc", "--noprofile", "-i"])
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
        os.write(fd, b"exit\r")
        os.waitpid(pid, 0)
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
