# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Inventaire des contenus, pages, liens, médias et vidéos d'un site.

  python3 -m inventaire URL PAGES.txt DOSSIER

Sources : API WordPress quand le site en est un (WordPress.com : API publique v1.1 ; WordPress
installé : /wp-json/wp/v2), sitemaps et HTML des pages de PAGES.txt.
Sorties dans DOSSIER :
  contenus.csv     pages et articles (WordPress seulement) : titre, dates, nombre de mots, catégories
  pages_html.json  métadonnées extraites du HTML de chaque page (langue, title, Open Graph, titres…)
  liens.csv        tous les liens des pages (source, cible, ancre, rel, target) ; statuts : voir bin/liens
  formulaires.csv  adresses d'envoi des formulaires et leur méthode (GET, POST) : bin/liens les distingue des liens
  medias.csv       images et leur poids : celles des pages, telles que la page les demande (taille, format servi à un
                   navigateur), un fichier compté une fois ; puis celles que seul le sitemap déclare, fichiers
                   d'origine absents du HTML des pages analysées (premiere_page : « sitemap »)
  videos.csv       vidéos YouTube intégrées ou liées et leur disponibilité (oEmbed)
  resume.json      chiffres clés pour la synthèse
"""
import concurrent.futures as cf
import csv
import html
import json
import os
import re
import sys
import time
import urllib.parse
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

from kit import adresses_action, domaine, lire_liste, meme_site, recuperer
from sitemap import tout as sitemap_tout


def ecrire_csv(chemin, lignes, champs):
    with open(chemin, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=champs, extrasaction="ignore")
        w.writeheader()
        w.writerows(lignes)


def texte_brut(contenu):
    t = re.sub(r"<[^>]+>", " ", contenu or "")
    return html.unescape(re.sub(r"\s+", " ", t)).strip()


# --- Contenus WordPress --------------------------------------------------------------------------

def contenus_wordpress_com(site):
    api = f"https://public-api.wordpress.com/rest/v1.1/sites/{site}"
    statut, _, corps, _ = recuperer(api + "/?fields=ID,name")
    if statut != 200 or b'"ID"' not in corps:
        return None
    contenus = []
    for type_ in ("page", "post"):
        page = 1
        while True:
            q = urllib.parse.urlencode({"type": type_, "number": 100, "page": page,
                                        "fields": "ID,URL,slug,title,date,modified,status,content,categories,parent"})
            _, _, corps, _ = recuperer(f"{api}/posts/?{q}")
            donnees = json.loads(corps or b"{}")
            for p in donnees.get("posts", []):
                contenus.append({
                    "type": type_, "id": p["ID"], "url": p["URL"].replace("http://", "https://"), "slug": p["slug"],
                    "titre": html.unescape(p["title"]), "publie": p["date"][:10], "modifie": p["modified"][:10],
                    "mots": len(texte_brut(p.get("content")).split()),
                    "categories": "|".join((p.get("categories") or {}).keys()),
                    "nb_images": (p.get("content") or "").count("<img"), "nb_iframes": (p.get("content") or "").count("<iframe"),
                })
            if not donnees.get("posts") or len([c for c in contenus if c["type"] == type_]) >= donnees.get("found", 0):
                break
            page += 1
    return contenus


def contenus_wordpress(racine):
    statut, _, _, _ = recuperer(racine + "/wp-json/wp/v2/types")
    if statut != 200:
        return None
    contenus = []
    for type_, route in (("page", "pages"), ("post", "posts")):
        page = 1
        while True:
            q = urllib.parse.urlencode({"per_page": 100, "page": page,
                                        "_fields": "id,link,slug,title,date,modified,status,content,categories"})
            statut, _, corps, entetes = recuperer(f"{racine}/wp-json/wp/v2/{route}?{q}")
            if statut != 200:
                break
            for p in json.loads(corps or b"[]"):
                contenu = (p.get("content") or {}).get("rendered", "")
                contenus.append({
                    "type": type_, "id": p["id"], "url": p["link"], "slug": p["slug"],
                    "titre": html.unescape((p.get("title") or {}).get("rendered", "")),
                    "publie": p["date"][:10], "modifie": p["modified"][:10], "mots": len(texte_brut(contenu).split()),
                    "categories": "|".join(map(str, p.get("categories") or [])),
                    "nb_images": contenu.count("<img"), "nb_iframes": contenu.count("<iframe"),
                })
            total = int({k.lower(): v for k, v in entetes.items()}.get("x-wp-totalpages", 1))
            if page >= total:
                break
            page += 1
    return contenus


# --- Analyse HTML --------------------------------------------------------------------------------

def est_adresse(valeur):
    """Faux pour une image écrite dans la page (« data: »), un modèle qu'un script complète (« photo_{width}x.jpg ») et l'image
    vide d'une visionneuse (« # »)."""
    return bool(valeur) and not valeur.startswith(("data:", "#")) and "{" not in valeur


def candidates(srcset):
    """[(adresse, taille)] d'un attribut srcset (« a.jpg 300w, b.jpg 2x ») ; taille 1 si elle n'est pas dite."""
    lues = []
    for mot in (srcset or "").split():
        if lues and (m := re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)[wxh](?:,(\S*))?", mot)):
            lues[-1], mot = (lues[-1][0], float(m[1])), m[2] or ""
        if mot.strip(","):
            lues.append((mot.strip(","), 1.0))
    return [(u, taille) for u, taille in lues if est_adresse(u)]


def adresse_image(a, offertes):
    """Adresse qu'affiche une balise <img> d'attributs a : src, sinon celle du chargement différé (src provisoire), sinon la
    plus grande de srcset (offertes)."""
    for nom in ("src", "data-src", "data-lazy-src", "data-original"):
        if est_adresse((a.get(nom) or "").strip()):
            return a[nom].strip()
    return max(offertes, key=lambda c: c[1])[0] if offertes else a.get("src") or ""


class AnalyseurPage(HTMLParser):
    """Extrait liens, formulaires, images, iframes, balises meta et titres d'une page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.liens, self.images, self.iframes, self.meta, self.titres = [], [], [], {}, []
        self.formulaires, self._methode = [], "GET"   # [(adresse d'envoi, méthode)], méthode du formulaire en cours
        self.offertes = []   # adresses d'images proposées selon l'écran (srcset des <img> et des <source>)
        self.lang, self.title, self.jsonld = None, "", 0
        self._dans_title, self._a, self._h = False, None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html":
            self.lang = a.get("lang")
        elif tag == "title":
            self._dans_title = True
        elif tag == "meta":
            cle = a.get("property") or a.get("name")
            if cle:
                self.meta[cle.lower()] = a.get("content", "")
        elif tag == "a" and a.get("href"):
            self._a = {"href": a["href"], "texte": "", "rel": a.get("rel", ""), "target": a.get("target", "")}
        elif tag in ("img", "source"):
            offertes = candidates(a.get("srcset")) + candidates(a.get("data-srcset"))
            self.offertes += [u for u, _ in offertes]
            if tag == "img":
                self.images.append({"src": adresse_image(a, offertes), "alt": a.get("alt"), "adaptative": bool(offertes or a.get("sizes")),
                                    "largeur": a.get("width"), "hauteur": a.get("height"), "loading": a.get("loading")})
        elif tag == "iframe":
            self.iframes.append(a.get("src") or a.get("data-src") or "")
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._h = [tag, ""]
        elif tag == "form":
            self._methode = (a.get("method") or "get").strip().upper()
            if a.get("action"):
                self.formulaires.append((a["action"], self._methode))
        elif tag in ("button", "input") and a.get("formaction"):   # bouton qui envoie ailleurs que son formulaire
            self.formulaires.append((a["formaction"], (a.get("formmethod") or self._methode).strip().upper()))
        elif tag == "script" and a.get("type") == "application/ld+json":
            self.jsonld += 1

    def handle_endtag(self, tag):
        if tag == "title":
            self._dans_title = False
        elif tag == "a" and self._a:
            self._a["texte"] = re.sub(r"\s+", " ", self._a["texte"]).strip()
            self.liens.append(self._a)
            self._a = None
        elif self._h and tag == self._h[0]:
            self.titres.append((self._h[0], re.sub(r"\s+", " ", self._h[1]).strip()))
            self._h = None
        elif tag == "form":
            self._methode = "GET"

    def handle_data(self, data):
        if self._dans_title:
            self.title += data
        if self._a is not None:
            self._a["texte"] += data
        if self._h is not None:
            self._h[1] += data


def absolue(href, page):
    """Adresse complète d'un lien ou d'une image de page, donnée telle que HTMLParser la rend (entités déjà décodées)."""
    href = href.strip()
    if href.startswith("data:"):
        return href[:100]   # le contenu y est entier : au-delà de 128 Ko, le module csv ne relirait pas liens.csv
    if href.startswith(("mailto:", "tel:", "javascript:", "#")):
        return href
    try:
        return urllib.parse.urljoin(page, href).split("#")[0]
    except ValueError:   # adresse impossible (« http://[url]/ »), gardée telle quelle : aucun hôte, voir domaine()
        return href


# --- Images ----------------------------------------------------------------------------------------

# En-tête d'un navigateur : sans lui, un serveur d'images (CDN de Shopify…) envoie un format ancien, plus lourd
ACCEPT_IMAGE = "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8"
# Paramètres d'adresse qui changent la taille, le format ou la version d'une image, pas le fichier (Shopify,
# WordPress.com, imgix…). Les autres le désignent (/_next/image?url=…, vignette.php?src=…).
VARIANTE_IMAGE = {"width", "height", "w", "h", "crop", "fit", "resize", "zoom", "dpr", "scale", "pad_color", "format", "fm", "auto",
                  "quality", "q", "strip", "ssl", "v", "ver"}
# Mesure d'audience et publicité : ces « images » enregistrent une visite quand on les demande
SUIVI = re.compile(r"/(?:matomo|piwik)\.php\b|//(?:www\.)?facebook\.com/tr\b|//(?:px\.ads\.linkedin|bat\.bing|ct\.pinterest)\.com/"
                   r"|//[^/]*\b(?:google-analytics|googletagmanager|googleadservices|doubleclick)\.(?:com|net)/", re.I)


def fichier_image(u):
    """Clé d'un fichier image : la même pour toutes ses tailles, avec ou sans « www. »."""
    p = urllib.parse.urlsplit(u)
    parametres = urllib.parse.parse_qsl(p.query, keep_blank_values=True)
    designent = sorted(c for c in parametres if c[0].lower() not in VARIANTE_IMAGE)
    if len(designent) < len(parametres):   # imgix : s signe l'adresse, il change avec la taille
        designent = [c for c in designent if c[0].lower() != "s"]
    # surrogateescape : %E9 et %E8, noms d'un vieux site en Latin-1, restent distincts
    chemin = urllib.parse.unquote(p.path, errors="surrogateescape")
    return (f"{p.scheme}://{p.netloc.lower().removeprefix('www.')}{chemin}", *designent)


def largeur_demandee(u):
    """Largeur demandée au serveur d'images (Shopify : width ; WordPress.com : w, resize, fit ; Squarespace : format=750w), la
    hauteur à défaut ; infinie sans paramètre de taille : c'est alors le fichier d'origine."""
    parametres = {n.lower(): v for n, v in urllib.parse.parse_qsl(urllib.parse.urlsplit(u).query)}
    for nom in ("width", "w", "resize", "fit", "format", "height", "h"):
        m = re.match(r"\d+(?=w$)" if nom == "format" else r"\d+", parametres.get(nom, ""))
        if m:
            return int(m.group())
    return float("inf")


def images_a_peser(images_pages, images_sitemap, offertes=(), site=""):
    """{adresse à peser : première page qui la demande, ou « sitemap »}, un fichier compté une fois. images_pages : liste
    de (adresse, page) dans l'ordre des pages ; un fichier demandé en plusieurs tailles est pesé dans la plus grande.
    offertes : adresses, avec leur page, que srcset propose à certains écrans ; seules celles d'un fichier que le sitemap
    déclare sont pesées, au compte de cette page. site : racine du site audité, dont Shopify sert les fichiers sous deux adresses,
    /cdn/shop/files/x.jpg dans les pages et cdn.shopify.com/s/files/1/<boutique>/files/x.jpg dans le sitemap."""
    boutiques = {m.group() for a in images_sitemap if (m := re.match(r"https?://cdn\.shopify\.com/s/files/(?:\d+/)+", a))}

    def cle(adresse):
        boutique = next((b for b in boutiques if adresse.startswith(b)), None)
        return fichier_image(f"{site}/cdn/shop/{adresse[len(boutique):]}" if boutique else adresse)

    def plus_grandes(images):
        retenues = {}
        for adresse, page in images:
            connue = retenues.setdefault(cle(adresse), [adresse, page])
            if largeur_demandee(adresse) > largeur_demandee(connue[0]):
                connue[:] = [adresse, page]
        return retenues

    fichiers, proposees = plus_grandes(images_pages), plus_grandes(offertes)
    for adresse in images_sitemap:
        fichiers.setdefault(cle(adresse), proposees.get(cle(adresse), [adresse, "sitemap"]))
    return {adresse: page for adresse, page in fichiers.values()}


OCTETS_MAX, DUREE_MAX = 20_000_000, 20   # au-delà (en secondes pour la durée), le poids d'une image reste inconnu
REFUS_MAX = 3   # images refusées (403) en GET comme en HEAD après lesquelles un hôte n'est plus interrogé deux fois
refusees = Counter()   # par hôte


def poids_recu(r):
    """Octets d'une image reçue en GET : le poids annoncé, sinon ce qui arrive ; None si ce n'est pas une image, ou si elle
    dépasse OCTETS_MAX ou DUREE_MAX. Une webcam envoie un flux sans fin : le lire en entier bloquerait l'inventaire."""
    if r.headers.get("Content-Type", "").lower().startswith(("text/", "multipart/")):   # page, flux de webcam
        return None
    annonce = r.headers.get("Content-Length", "")
    if annonce.isdigit() and int(annonce):
        return int(annonce)
    total, fin = 0, time.monotonic() + DUREE_MAX
    while bloc := r.read1(65536):
        total += len(bloc)
        if total > OCTETS_MAX or time.monotonic() > fin:
            return None
    return total


def peser(u, telecharger=True):
    """(statut, octets, type) d'une image, telle que le serveur l'envoie à un navigateur ; octets None si le poids reste
    inconnu. Le serveur qui refuse HEAD ou n'y annonce pas de poids (ou 0) est interrogé en GET (telecharger)."""
    entetes, hote = {"Accept": ACCEPT_IMAGE}, urllib.parse.urlsplit(u).netloc
    statut, _, _, h = recuperer(u, "HEAD", delai=20, entetes=entetes)
    h = {k.lower(): v for k, v in h.items()}
    octets = int(h["content-length"]) or None if h.get("content-length", "").isdigit() else None
    if telecharger and (statut in (405, 501) or statut == 403 and refusees[hote] < REFUS_MAX or statut == 200 and octets is None):
        time.sleep(PAUSE)   # seconde requête pour la même image : même écart qu'entre deux images
        statut, _, octets, h = recuperer(u, delai=20, entetes=entetes, lecture=poids_recu)
        h = {k.lower(): v for k, v in h.items()}
        refusees[hote] += statut == 403
    return statut, octets if statut == 200 else None, h.get("content-type", "")


def pixel_de_suivi(img, adresse):
    """Image invisible (1 × 1) ou service de mesure connu : ni pesée ni comptée, la demander fausserait les statistiques.
    Next.js écrit aussi width="0" height="0" pour une image qui prend la largeur de l'écran : elle a sizes ou srcset."""
    cotes = {str(img[c]).removesuffix("px") for c in ("largeur", "hauteur")}
    return cotes <= {"0", "1"} and not img["adaptative"] or bool(SUIVI.search(adresse) or adresses_action().search(adresse))


def reglage(nom, defaut):
    """Réglage numérique de l'allure (variable KIT_ALLURE_<nom>, posée par lib/commun.sh)."""
    try:
        return float(os.environ.get(f"KIT_ALLURE_{nom}", defaut))
    except ValueError:
        return defaut


SIMULTANEES = max(1, int(reglage("INVENTAIRE_SIMULTANEES", 4)))
PAUSE = reglage("INVENTAIRE_PAUSE", 0)


def poli(fonction):
    """fonction précédée de la pause de l'allure : débit limité vers le site audité."""
    def appel(*args):
        if PAUSE:
            time.sleep(PAUSE)
        return fonction(*args)
    return appel


def analyser(url):
    statut, finale, corps, _ = recuperer(url)
    p = AnalyseurPage()
    p.feed(corps.decode("utf-8", "replace") if statut else "")
    return url, statut, finale, len(corps) if statut else 0, p


# --- Programme principal -------------------------------------------------------------------------

def principal(url, fichier_pages, dossier):
    d = Path(dossier)
    racine = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(url))
    resume = {}

    contenus = contenus_wordpress_com(domaine(url)) or contenus_wordpress(racine) or []
    if contenus:
        ecrire_csv(d / "contenus.csv", contenus, list(contenus[0].keys()))
        dates = sorted(c["modifie"] for c in contenus)
        resume["contenus"] = {"pages": sum(c["type"] == "page" for c in contenus), "articles": sum(c["type"] == "post" for c in contenus),
                              "derniere_modification": dates[-1], "plus_ancienne_modification": dates[0],
                              "sans_texte": sum(c["mots"] < 50 for c in contenus)}
    print(f"contenus WordPress : {len(contenus) if contenus else 'API non disponible (site non WordPress ?)'}")

    pages_sm, images_sm, _ = sitemap_tout(url)
    pages = lire_liste(fichier_pages)
    infos, liens, formulaires, images, offertes = {}, [], [], [], []
    with cf.ThreadPoolExecutor(SIMULTANEES) as ex:
        for u, statut, finale, poids, p in ex.map(poli(analyser), pages):
            infos[u] = {"statut": statut, "url_finale": finale, "lang": p.lang, "title": html.unescape(p.title.strip()),
                        "meta_description": p.meta.get("description"), "og_title": p.meta.get("og:title"),
                        "og_image": p.meta.get("og:image"), "og_description": p.meta.get("og:description"),
                        "twitter_card": p.meta.get("twitter:card"), "robots": p.meta.get("robots"),
                        "generateur": p.meta.get("generator"), "jsonld": p.jsonld, "titres": p.titres, "iframes": p.iframes,
                        "images": p.images, "nb_liens": len(p.liens), "poids_html": poids}
            for a in p.liens:
                cible = absolue(a["href"], u)
                liens.append({"source": u, "cible": cible, "interne": meme_site(cible, url), "ancre": a["texte"][:120],
                              "rel": a["rel"], "target": a["target"]})
            formulaires += [{"page": u, "adresse": absolue(action, u), "methode": methode} for action, methode in p.formulaires]
            affichees = [(img, absolue(img["src"], u)) for img in p.images if est_adresse(img["src"])]
            images += [(adresse, u) for img, adresse in affichees if domaine(adresse) and not pixel_de_suivi(img, adresse)]
            offertes += [(adresse, u) for adresse in (absolue(a, u) for a in p.offertes) if domaine(adresse)]
    (d / "pages_html.json").write_text(json.dumps(infos, ensure_ascii=False, indent=1), encoding="utf-8")
    ecrire_csv(d / "liens.csv", liens, ["source", "cible", "interne", "ancre", "rel", "target"])
    ecrire_csv(d / "formulaires.csv", formulaires, ["page", "adresse", "methode"])
    print(f"pages analysées : {len(infos)} ; liens : {len(liens)}")

    a_peser = images_a_peser(images, images_sm, offertes, racine)
    adresses = sorted(a_peser)
    with cf.ThreadPoolExecutor(SIMULTANEES if PAUSE else SIMULTANEES * 2) as ex:   # allure prudente ou lente : pas plus
        poids = list(ex.map(poli(lambda u: peser(u, telecharger=a_peser[u] != "sitemap")), adresses))
    medias = [{"url": u, "statut": statut, "octets": octets, "type": type_, "premiere_page": a_peser[u]}
              for u, (statut, octets, type_) in zip(adresses, poids)]
    ecrire_csv(d / "medias.csv", medias, ["url", "statut", "octets", "type", "premiere_page"])
    du_sitemap = [m for m in medias if m["premiere_page"] == "sitemap"]   # déclarées, dans le HTML d'aucune page analysée
    medias = [m for m in medias if m["premiere_page"] != "sitemap"]
    total, total_sitemap = (sum(m["octets"] or 0 for m in groupe) for groupe in (medias, du_sitemap))
    print(f"images des pages : {len(medias)}, {total / 1e6:.1f} Mo"
          + (f" ; {len(du_sitemap)} autre(s) déclarée(s) au sitemap seulement, {total_sitemap / 1e6:.1f} Mo" if du_sitemap else ""))

    videos = set()
    for u, info in infos.items():
        for src in info["iframes"]:
            m = re.search(r"youtube(?:-nocookie)?\.com/embed/([\w-]{11})", src)
            if m:
                videos.add((u, m.group(1)))
    for l in liens:
        m = re.search(r"(?:youtube\.com/(?:watch\?v=|shorts/)|youtu\.be/)([\w-]{11})", l["cible"])
        if m:
            videos.add((l["source"], m.group(1)))
    lignes_videos = []
    for page, vid in sorted(videos):
        q = urllib.parse.quote(f"https://www.youtube.com/watch?v={vid}", safe="")
        statut, _, corps, _ = recuperer(f"https://www.youtube.com/oembed?url={q}&format=json")
        titre = json.loads(corps).get("title", "") if statut == 200 else ""
        lignes_videos.append({"page": page, "video_id": vid, "statut_oembed": statut, "titre": titre})
    ecrire_csv(d / "videos.csv", lignes_videos, ["page", "video_id", "statut_oembed", "titre"])
    print(f"vidéos YouTube : {len(videos)}")

    ok = [i for i in infos.values() if i["statut"] == 200]
    resume.update({
        "pages_analysees": len(infos), "pages_sitemap": len(pages_sm),
        "sans_lang": sum(not i["lang"] for i in ok), "sans_og_image": sum(not i["og_image"] for i in ok),
        "sans_donnees_structurees": sum(i["jsonld"] == 0 for i in ok),
        "generateurs": sorted({i["generateur"] for i in ok if i["generateur"]}),
        "liens_internes": sum(l["interne"] for l in liens), "liens_externes": sum(not l["interne"] and l["cible"].startswith("http") for l in liens),
        "liens_ancre_vide": sum(not l["ancre"] for l in liens if l["cible"].startswith("http")),
        "images": len(medias), "images_mo": round(total / 1e6, 1), "images_non_pesees": sum(m["octets"] is None for m in medias),
        "images_lourdes": [{"url": m["url"], "ko": round(m["octets"] / 1024)}
                           for m in sorted(medias, key=lambda m: -(m["octets"] or 0))[:10] if m["octets"]],
        "images_sitemap": len(du_sitemap), "images_sitemap_mo": round(total_sitemap / 1e6, 1),
        "images_sitemap_non_pesees": sum(m["octets"] is None for m in du_sitemap),
        "videos": len(lignes_videos), "videos_indisponibles": sum(v["statut_oembed"] != 200 for v in lignes_videos),
    })
    (d / "resume.json").write_text(json.dumps(resume, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(principal(*sys.argv[1:]))
