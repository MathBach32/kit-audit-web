# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Requêtes HTTP de bin/entetes : page d'accueil, variantes de l'adresse, adresses sensibles et fichiers publics du site.

  python3 -m entetes_releve DOSSIER URL  → entetes_accueil.txt, redirections.txt et fichiers_publics.txt, lus par
                                           lib/entetes_resume.py, et les fichiers publics trouvés (robots.txt…)

Elles passent par kit.recuperer : la signature de robot enregistrée pour le site (lib/signature.py) y est jointe, et
l'hôte revérifié à chaque redirection (curl -L la recopierait vers l'hôte suivant, même un autre site). Des adresses
sensibles (/.env, /.git/HEAD…), seul le code est gardé : leur contenu n'est ni lu ni enregistré.
"""
import os
import random
import sys
import time
import urllib.parse
import urllib.request
from http.client import responses
from pathlib import Path

from kit import domaine, page_de_verification, recuperer
from signature import LOCAUX, Signataire

SENSIBLES = ("wp-admin/", "wp-login.php", "xmlrpc.php", "feed/", ".git/HEAD", ".env")
PUBLICS = ("robots.txt", ".well-known/security.txt", "sitemap.xml")
VERIFICATION = " (page de vérification)"   # à la fin d'une ligne : réponse de la protection anti-robots, pas du site
SANS_REPONSE = "aucune réponse"


class Suivi(urllib.request.HTTPRedirectHandler):
    """Redirections suivies par urllib, notées au passage : [(code, en-têtes, adresse suivante)]."""

    def __init__(self):
        self.sauts = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        suite = super().redirect_request(req, fp, code, msg, headers, newurl)
        self.sauts.append((code, headers, newurl))
        return suite


def demander(url, lecture=lambda reponse: b""):
    """(code, redirections suivies, adresse finale, corps, en-têtes) ; code 0 et message d'erreur dans corps sans réponse.
    Le corps d'une réponse n'est lu que par lecture ; par défaut, il ne l'est pas."""
    time.sleep(float(os.environ.get("KIT_ALLURE_ENTETES_PAUSE") or 0))   # allure de l'audit
    suivi = Suivi()
    code, _, corps, entetes = recuperer(url, lecture=lecture, ouvrir=urllib.request.build_opener(Signataire(), suivi))
    return code, suivi.sauts, suivi.sauts[-1][2] if suivi.sauts else url, corps, entetes


def adresses(url):
    """Racine du site en https (telle quelle pour un site du poste : essais), et adresses à tester."""
    p, hote = urllib.parse.urlsplit(url), domaine(url)
    nu = hote.removeprefix("www.")
    racine = f"{p.scheme}://{p.netloc}" if hote in LOCAUX else f"https://{hote}"
    return racine, [f"http://{nu}/", f"http://www.{nu}/", f"https://{nu}/", f"https://www.{nu}/",
                    *(f"{racine}/{c}" for c in (f"page-inexistante-kit-audit-{random.randrange(100000)}/", *SENSIBLES))]


def bloc(code, entetes):
    lignes = [f"HTTP/1.1 {code} {responses.get(code, '')}".rstrip(), *(f"{n}: {v}" for n, v in entetes.items())]
    return "\n".join(lignes) + "\n\n"


def marque(entetes):
    return VERIFICATION if page_de_verification(entetes) else ""


def relever(dossier, url, racine, a_tester):
    d = Path(dossier)
    code, sauts, _, corps, entetes = demander(url)
    fin = bloc(code, entetes) if code else f"{SANS_REPONSE} : {' '.join(corps.decode('utf-8', 'replace').split())}\n"
    (d / "entetes_accueil.txt").write_text("".join(bloc(c, h) for c, h, _ in sauts) + fin, encoding="utf-8")

    lignes = []
    for u in a_tester:
        code, sauts, finale, _, entetes = demander(u)
        lignes += [f"== {u}", f"{code:03d} {len(sauts)} redirection(s) -> {finale}{marque(entetes)}",
                   *(f"{c} -> {suivante}" for c, _, suivante in sauts)]
    (d / "redirections.txt").write_text("\n".join(lignes) + "\n", encoding="utf-8")

    lignes = []
    for nom in PUBLICS:
        code, _, _, corps, entetes = demander(f"{racine}/{nom}", lecture=lambda r: r.read(5_000_000))
        if code == 200:
            (d / nom.replace("/", "_")).write_bytes(corps)
        lignes.append(f"{code:03d} {nom}{marque(entetes)}")
    (d / "fichiers_publics.txt").write_text("\n".join(lignes) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    relever(sys.argv[1], sys.argv[2], *adresses(sys.argv[2]))
