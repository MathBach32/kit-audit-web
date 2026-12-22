# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Résume le rapport JSON de lychee.

  python3 -m liens_resume DOSSIER URL
    DOSSIER/lychee.json → liens_casses.csv, a_verifier.csv, resume.json ; DOSSIER/../inventaire, s'il existe, dit
    quelles adresses sont celles de formulaires (bin/inventaire passe avant bin/liens dans bin/tout)
  python3 -m liens_resume fusionner DOSSIER
    DOSSIER/par-page/*.json (vérification page par page) → DOSSIER/lychee.json
  python3 -m liens_resume a-reverifier DOSSIER URL
    pages à vérifier de nouveau, une par ligne : pages non vérifiées (pages_non_verifiees.txt) et, si au
    moins SEUIL_BLOCAGE liens internes ont été refusés (429 ou 503 : blocage par le pare-feu de
    l'hébergeur), les pages qui contiennent ces liens et qui n'ont pas déjà été revérifiées une à une
    (pages_reverifiees.txt)
  python3 -m liens_resume redirections DOSSIER
    expressions (--exclude de lychee) des adresses qui redirigent vers une adresse d'action (motifs_redirigees)
"""
import csv
import json
import os
import re
import sys
import urllib.parse
from collections import Counter
from pathlib import Path

from kit import adresses_action, meme_site

# Liens exclus de lychee qu'il n'y a pas lieu de vérifier à la main : vidéos YouTube (vérifiées
# par bin/inventaire, oEmbed), points d'accès techniques que lychee écarte de lui-même
# (xmlrpc.php) et liens qui ne mènent pas à une page web (téléphone, courriel, SMS, JavaScript).
NON_A_VERIFIER = re.compile(r"^https?://((www\.)?youtube(-nocookie)?\.com/(embed|watch|shorts)|youtu\.be/)|/xmlrpc\.php$"
                            r"|^(tel|mailto|sms|javascript|data):", re.I)
FAMILLES = [  # (motif, libellé) : regroupement lisible des liens « à vérifier dans un navigateur »
    (r"[?&]share=", "boutons de partage (?share=)"),
    (r"wordpress\.com/log-in", "connexion WordPress.com"),
    (r"(^|\.)(facebook\.com|fb\.me|fb\.com)$", "Facebook"),
    (r"(^|\.)instagram\.com$", "Instagram"),
    (r"(^|\.)linkedin\.com$", "LinkedIn"),
    (r"(^|\.)(twitter|x)\.com$", "X (Twitter)"),
    (r"(^|\.)helloasso\.com$", "HelloAsso"),
]


REFUS_TEMPORAIRE = "refus temporaire du serveur (protection anti-robots ou surcharge)"
FORMULAIRE = "adresses d'envoi de formulaire (essayer le formulaire)"
# Codes par lesquels un autre site refuse un robot (accès réservé, interdit, format non accepté) alors qu'un
# navigateur obtient la page. Un tel refus du site audité à un lien de ses propres pages reste un lien cassé.
REFUS_ROBOT = {401, 403, 406}
# Hébergements de fichiers : ils répondent 403 à tout le monde pour un fichier absent ou privé, qui reste un lien cassé.
STOCKAGES = re.compile(r"(^|\.)(amazonaws\.com|cloudfront\.net|storage\.googleapis\.com|digitaloceanspaces\.com)$", re.I)
# Liens internes distincts refusés (429, 503) à partir desquels on conclut à un blocage du poste par le
# pare-feu de l'hébergeur (des dizaines d'adresses d'un coup), et non à une ressource qui refuse
# toujours les robots (une ou deux adresses) : les pages concernées sont alors à vérifier de nouveau.
SEUIL_BLOCAGE = 3
# Signes d'expressions que lychee accepte en tout (« Compiled regex exceeds size limit »). Mesuré avec la version 0.24 : de
# 153 000 (adresses sans rien de commun) à 370 000 (numérotées), soit au moins 2 400 adresses au jeton de 64 signes.
VOLUME_MOTIFS = 120_000


def refus_temporaire(code):
    """Redirection non aboutie (défi par cookie ou boucle), 429 ou 503 : le serveur refuse pour
    l'instant de répondre au robot ; ce n'est pas la preuve d'un lien cassé."""
    try:
        code = int(code)
    except (TypeError, ValueError):
        return False
    return 300 <= code < 400 or code in (429, 503)


def refus_robot(code, lien):
    """Code par lequel un site refuse un robot, sauf d'un hébergement de fichiers (STOCKAGES)."""
    try:
        return int(code) in REFUS_ROBOT and not STOCKAGES.search(urllib.parse.urlsplit(lien).hostname or "")
    except (TypeError, ValueError):
        return False


def colonnes(fichier, *champs):
    """Colonnes d'un fichier CSV du dossier d'audit, ligne par ligne ; rien s'il manque ou ne se lit pas."""
    try:
        with open(fichier, newline="", encoding="utf-8") as f:
            return [tuple(l[c] for c in champs) for l in csv.DictReader(f)]
    except (OSError, KeyError, ValueError, csv.Error):
        return []


# Port par défaut écrit dans un lien (https://site.fr:443/x) : lychee le retire, Scrapy le garde
PORT_PAR_DEFAUT = re.compile(r"^(?:(https://[^/?#]*):443|(http://[^/?#]*):80)(?=[/?#]|$)", re.I)


def forme(adresse):
    """Adresse sous une forme commune au HTML et à lychee : hôte en minuscules, accents et espaces échappés, sans fragment ni
    port par défaut."""
    try:
        from w3lib.url import canonicalize_url   # import tardif : seul ce contrôle en a besoin
        return canonicalize_url(PORT_PAR_DEFAUT.sub(r"\1\2", adresse))
    except (ImportError, ValueError):   # sans l'environnement .venv, ou adresse mal formée
        return adresse.split("#")[0]


def adresses_formulaires(dossier):
    """Adresses (forme) où des formulaires s'envoient (POST) et qu'aucun lien ne vise, d'après bin/inventaire ; vide sans
    lui. lychee les demande en GET, comme un lien, et reçoit souvent un code d'erreur (404, 405…) qui ne dit rien du
    formulaire. Un formulaire en GET (recherche) s'ouvre, lui, à cette adresse même : son erreur est réelle."""
    d = Path(dossier).parent / "inventaire"
    formulaires = [(forme(a), methode) for a, methode in colonnes(d / "formulaires.csv", "adresse", "methode")]
    if not formulaires:
        return set()
    ouvertes = {a for a, methode in formulaires if methode == "GET"} | {forme(c) for c, in colonnes(d / "liens.csv", "cible")}
    return {a for a, _ in formulaires} - ouvertes


def redirigees(dossier):
    """Adresses (forme) que l'exploration (bin/seo, redirections.csv) a vues rediriger vers une adresse qui agit dès qu'on
    l'ouvre (config/adresses_action.txt). lychee, qui suit les redirections, l'ouvrirait : bin/liens les écarte aussi."""
    return {forme(adresse) for adresse, *suite in
            colonnes(Path(dossier).parent / "seo" / "redirections.csv", "adresse", "vers", "destination_finale")
            if any(adresses_action().search(u or "") for u in suite)}


def sans_action(pages, dossier):
    """pages, moins celles qui agissent dès qu'on les ouvre et celles que l'exploration a vues y mener (redirigees)."""
    vers_action = redirigees(dossier)
    return [p for p in pages if not adresses_action().search(p) and forme(p) not in vers_action]


def motifs_redirigees(dossier):
    """Expressions, pour lychee, des adresses redirigees, sous toutes les écritures qu'en ont les pages, car il ne trie pas les
    paramètres : relevées par l'exploration (redirections.csv) et par bin/inventaire. Scrapy échappe « [ », « | », « ^ »…,
    que lychee laisse parfois tels quels : reconnus des deux façons. Un site peut avoir une telle adresse par produit :
    réunies par lots, début commun en facteur, car lychee refuse un ensemble d'expressions trop volumineux (VOLUME_MOTIFS).
    N'y sont pas celles que config/adresses_action.txt désigne déjà, même suivies d'une ancre ou d'un « ? »."""
    vers_action = redirigees(dossier)
    if not vers_action:
        return []
    from w3lib.url import safe_url_string
    audit = Path(dossier).parent
    ecrites = {e for adresse, ecritures in colonnes(audit / "seo" / "redirections.csv", "adresse", "ecritures")
               if forme(adresse) in vers_action for e in ecritures.split()}
    ecrites |= {safe_url_string(c) for c, in colonnes(audit / "inventaire" / "liens.csv", "cible") if forme(c) in vers_action}

    echappes, signe = re.compile("%(5[B-E]|60|7[B-D])", re.I), lambda m: chr(int(m.group(1), 16))

    def motif(texte):
        return echappes.sub(lambda m: f"(?:{m.group()}|{re.escape(signe(m))})", re.escape(texte))

    def designee(e):   # sous toutes les écritures que son motif reconnaîtrait
        return all(adresses_action().search(v + fin) for v in (e, echappes.sub(signe, e)) for fin in (("", "#") if "?" in e else ("", "#", "?")))

    ecrites = vers_action | {PORT_PAR_DEFAUT.sub(r"\1\2", e) for e in ecrites}
    textes, motifs = sorted(e for e in ecrites if not designee(e)), []
    for n in range(0, len(textes), 20):
        lot = textes[n:n + 20]
        debut = re.sub("%.?$", "", os.path.commonprefix(lot))   # sans couper un signe échappé
        motifs.append(f"^{motif(debut)}(?:{'|'.join(motif(t[len(debut):]) for t in lot)})" + r"\??(?:#|$)")
    if sum(map(len, motifs)) > VOLUME_MOTIFS:
        raise ValueError(f"{len({forme(t) for t in textes})} adresses redirigent vers un ajout au panier ou une déconnexion, trop pour les écarter "
                         "une à une. Ajouter à config/adresses_action.txt une expression qui les désigne toutes, comme l'indique son en-tête. "
                         "Exemple d'adresse : " + textes[0])
    return motifs


def pages_non_verifiees(dossier):
    """Pages que bin/liens n'a pas pu vérifier, sauf celles qui agissent, retenues par une version antérieure du kit."""
    f = Path(dossier) / "pages_non_verifiees.txt"
    pages = [l.strip() for l in f.read_text(encoding="utf-8").splitlines()] if f.is_file() else []
    return sans_action(filter(None, pages), dossier)


def famille(url):
    hote = urllib.parse.urlsplit(url).netloc.lower()
    for motif, libelle in FAMILLES:
        if re.search(motif, url if "/" in motif or "?" in motif else hote):
            return libelle
    return hote.removeprefix("www.")


def lignes(carte, site, nature):
    """Liens d'une carte de lychee, sans doublon par page. Les adresses qui agissent dès qu'on les ouvre (ajout au
    panier, déconnexion : config/adresses_action.txt) n'y sont pas : ni cassées ni à vérifier à la main, même
    dans le relevé d'une version antérieure du kit, qui les ouvrait."""
    vues = set()
    for source, liens in (carte or {}).items():
        for l in liens:
            cle = (source, l["url"])
            if cle in vues or adresses_action().search(l["url"]):
                continue
            vues.add(cle)
            statut = l.get("status") or {}
            yield {"page": source, "lien": l["url"], "interne": meme_site(l["url"], site),
                   "code": statut.get("code", ""), "detail": statut.get("text", "").replace(" (cached)", ""),
                   "nature": nature, "famille": famille(l["url"])}


def ecrire(chemin, donnees):
    champs = ["page", "lien", "interne", "code", "detail", "nature", "famille"]
    with open(chemin, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=champs)
        w.writeheader()
        w.writerows(donnees)


def fusionner(dossier):
    """Réunit les relevés de lychee faits page par page en un seul lychee.json. Une page vérifiée de
    nouveau (reprise) remplace ses liens des relevés précédents : un refus levé ne reste pas compté."""
    d = Path(dossier)
    redirections = 0
    cartes = {"success_map": {}, "error_map": {}, "excluded_map": {}, "timeout_map": {}}
    fichiers = [f for f in (d / "par-page").glob("*.json") if f.stem.isdigit()]
    for f in sorted(fichiers, key=lambda f: int(f.stem)):
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        redirections += r.get("redirects", 0) or 0
        sources = {source for cle in cartes for source in (r.get(cle) or {})}
        for carte in cartes.values():
            for source in sources:
                carte.pop(source, None)
        for cle, carte in cartes.items():
            for source, liens in (r.get(cle) or {}).items():
                carte.setdefault(source, []).extend(liens)
    if not any(cartes.values()):
        return 1
    liens = [l for carte in cartes.values() for ls in carte.values() for l in ls]
    total = {"total": len(liens), "unique": len({l.get("url") for l in liens}), "redirects": redirections}
    (d / "lychee.json").write_text(json.dumps({**total, **cartes}, ensure_ascii=False), encoding="utf-8")
    return 0


def a_reverifier(dossier, site):
    """{page : raison} des pages à vérifier de nouveau : non vérifiées (pages_non_verifiees.txt),
    ou dont des liens internes ont reçu un 429 ou un 503 (blocage par le pare-feu de l'hébergeur, pas
    un lien cassé : la page est revérifiée en entier lors d'une reprise)."""
    d = Path(dossier)
    pages = {page: "page non vérifiée (refus du serveur ou relevé interrompu)" for page in pages_non_verifiees(d)}
    try:
        r = json.loads((d / "lychee.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return pages
    # une page déjà revérifiée page par page, au débit lent, qui garde des refus : ressources qui
    # refusent toujours les robots, laissées « à vérifier » plutôt que reprises sans fin
    reverifiees = {forme(p) for p in (d / "pages_reverifiees.txt").read_text(encoding="utf-8").splitlines()} \
        if (d / "pages_reverifiees.txt").is_file() else set()
    refus = [l for l in lignes(r.get("error_map"), site, "erreur")
             if l["interne"] and str(l["code"]) in ("429", "503") and forme(l["page"]) not in reverifiees]
    if len({l["lien"] for l in refus}) < SEUIL_BLOCAGE:
        return pages   # une ressource qui refuse toujours les robots (flux protégé) n'est pas un blocage
    nombre = Counter(l["page"] for l in refus)
    for page in sans_action(nombre, d):
        n = nombre[page]
        pages.setdefault(page, f"{n} lien{'s' if n > 1 else ''} interne{'s' if n > 1 else ''} refusé{'s' if n > 1 else ''} (429 ou 503)")
    return pages


def principal(dossier, site):
    d = Path(dossier)
    r = json.loads((d / "lychee.json").read_text(encoding="utf-8"))
    erreurs = list(lignes(r.get("error_map"), site, "erreur"))
    # lychee détaille une erreur la première fois (« Rejected status code: … »), puis écrit « Error (cached) » pour la
    # même adresse trouvée sur les pages suivantes : le détail le plus parlant vaut pour toutes
    details = {}
    for l in erreurs:
        details[l["lien"], l["code"]] = max(details.get((l["lien"], l["code"]), ""), l["detail"], key=len)
    formulaires = adresses_formulaires(d)
    casses, refus, autres = [], [], []
    for l in erreurs:
        l["detail"] = details[l["lien"], l["code"]]
        if refus_temporaire(l["code"]):
            refus.append({**l, "nature": "refus temporaire", "famille": REFUS_TEMPORAIRE})
        elif l["code"] and forme(l["lien"]) in formulaires:   # sans code, le serveur n'existe pas ou ne répond pas : cassé
            autres.append({**l, "nature": "formulaire", "famille": FORMULAIRE})
        elif not l["interne"] and refus_robot(l["code"], l["lien"]):
            autres.append({**l, "nature": "refus au robot"})
        else:
            casses.append(l)
    vers_action = redirigees(d)
    exclus = [l for l in lignes(r.get("excluded_map"), site, "anti-robots") if forme(l["lien"]) not in vers_action]
    a_verifier = [l for l in exclus if not NON_A_VERIFIER.search(l["lien"])]
    a_verifier += list(lignes(r.get("timeout_map"), site, "délai dépassé")) + refus + autres
    ecrire(d / "liens_casses.csv", casses)
    ecrire(d / "a_verifier.csv", a_verifier)
    familles = Counter()
    for f, lien in {(l["famille"], l["lien"]) for l in a_verifier}:
        familles[f] += 1
    resume = {
        "pages_analysees": len({*r.get("success_map", {}), *r.get("error_map", {}), *r.get("excluded_map", {})}),
        "liens_verifies": r.get("total", 0), "liens_uniques": r.get("unique", 0),
        "liens_casses": len({c["lien"] for c in casses}),
        "liens_casses_internes": len({c["lien"] for c in casses if c["interne"]}),
        "occurrences_cassees": len(casses),
        "a_verifier_navigateur": len({c["lien"] for c in a_verifier}),
        "a_verifier_par_famille": dict(familles.most_common()),
        "redirections": r.get("redirects", 0),
        "refus_temporaires": len({l["lien"] for l in refus}),
        # écartées de lychee (excluded_map) : jamais ouvertes, contrairement au relevé d'une version antérieure
        "adresses_action": len({l["url"] for ls in (r.get("excluded_map") or {}).values() for l in ls
                                if adresses_action().search(l["url"]) or forme(l["url"]) in vers_action}),
        "pages_non_verifiees": pages_non_verifiees(d),
    }
    (d / "resume.json").write_text(json.dumps(resume, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{resume['liens_verifies']} liens vérifiés, {resume['liens_casses']} cassés "
          f"(dont {resume['liens_casses_internes']} internes), {resume['a_verifier_navigateur']} à vérifier dans un navigateur"
          + (f", dont {resume['refus_temporaires']} refusés temporairement par le serveur" if refus else ""))
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "fusionner":
        sys.exit(fusionner(sys.argv[2]))
    if len(sys.argv) == 4 and sys.argv[1] == "a-reverifier":
        print("".join(p + "\n" for p in a_reverifier(sys.argv[2], sys.argv[3])), end="")
        sys.exit(0)
    if len(sys.argv) == 3 and sys.argv[1] == "redirections":
        try:
            print("".join(m + "\n" for m in motifs_redirigees(sys.argv[2])), end="")
        except ValueError as e:   # trop d'adresses : bin/liens s'arrête
            sys.exit(f"ERREUR : {e}")
        sys.exit(0)
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(principal(sys.argv[1], sys.argv[2]))
