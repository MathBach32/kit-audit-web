# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Requêtes HTTP de bin/entetes : page d'accueil, variantes de l'adresse, adresses sensibles et fichiers publics du site.

  python3 -m entetes_releve DOSSIER URL  → entetes_accueil.txt, redirections.txt et fichiers_publics.txt, lus par
                                           lib/entetes_resume.py, et les fichiers publics trouvés (robots.txt…)

curl est lancé une fois par redirection : curl -L recopierait vers l'hôte suivant la signature de robot enregistrée pour le
site (lib/signature.py), qui n'est jointe ici qu'aux requêtes vers l'hôte signé. Elle passe par l'entrée standard de curl,
jamais par sa ligne de commande. Des adresses sensibles (/.env, /.git/HEAD…), seul le code est gardé : leur contenu n'est ni
affiché ni enregistré, et curl (8.4 ou suivant) cesse de le recevoir après 64 Ko.
"""
import collections
import os
import random
import re
import string
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

from kit import UA, domaine
from signature import LOCAUX, autorite, pour

SENSIBLES = ("wp-admin/", "wp-login.php", "xmlrpc.php", "feed/", ".git/HEAD", ".env")
PUBLICS = ("robots.txt", ".well-known/security.txt", "sitemap.xml")
# -q : sans le ~/.curlrc du poste, qui pourrait ajouter -L ou une trace des en-têtes envoyés
CURL = ("curl", "-q", "-sS", "--globoff", "--proto", "=http,https", "--max-time", "30", "-A", UA,
        "-H", "@-", "-D", "-", "-w", "\n%{http_code} %{redirect_url}")
SAUTS_MAX = 20   # redirections suivies, comme Chrome et Firefox

# Notes du relevé, relues par entetes_resume
VERIFICATION = " (page de vérification)"   # à la fin d'une ligne : réponse de la protection anti-robots, pas du site
SANS_REPONSE, SIGNEE = "aucune réponse", "requête signée"   # à la fin de entetes_accueil.txt

Reponse = collections.namedtuple("Reponse", "code url entetes signee erreur")


def a_demander(url):
    """(adresse à donner à curl, signature à y joindre). curl et Python ne lisent pas toujours le même hôte dans une adresse
    (« exemple.fr\\@autre.example », noms accentués) : celle d'une requête signée est refaite avec l'hôte signé."""
    signature = pour(url)
    if signature:
        p = urllib.parse.urlsplit(url)
        url = urllib.parse.urlunsplit((p.scheme, autorite(url), p.path or "/", p.query, ""))
    return urllib.parse.quote(url, safe=string.punctuation), signature


def sans_signature(reponse, signature):
    """Un site peut recopier dans sa réponse ce qu'il a reçu (page de débogage) : la signature n'y est ni gardée, ni suivie."""
    for valeur in signature.values():
        for forme in (valeur, urllib.parse.quote(valeur, safe="")):
            reponse = reponse.replace(forme.encode(), b"[signature]")
    return reponse


def demander(url, corps=os.devnull, options=()):
    """Réponses à une adresse, redirections suivies : la dernière est celle de la page. corps : fichier où écrire son contenu."""
    time.sleep(float(os.environ.get("KIT_ALLURE_ENTETES_PAUSE") or 0))   # allure de l'audit
    reponses = []
    while url and len(reponses) <= SAUTS_MAX:
        adresse, signature = a_demander(url)
        r = subprocess.run([*CURL, *options, "-o", corps, adresse], capture_output=True,
                           input="".join(f"{n}: {v}\n" for n, v in signature.items()).encode())
        entetes, _, fin = sans_signature(r.stdout, signature).rpartition(b"\n")
        code, _, suivante = fin.partition(b" ")
        if r.returncode and corps != os.devnull:
            Path(corps).unlink(missing_ok=True)   # contenu coupé en route
        elif signature and os.path.isfile(corps):
            Path(corps).write_bytes(sans_signature(Path(corps).read_bytes(), signature))
        # une ligne vide finit les en-têtes ; d'autres peuvent encore suivre le contenu (« trailers »)
        complets = code != b"000" and re.search(rb"\n\r?\n", re.split(rb"^HTTP/", entetes, flags=re.M)[-1])
        erreur = "" if complets else (r.stderr.decode("utf-8", "replace").strip().splitlines() or ["en-têtes coupés en route"])[0]
        reponses.append(Reponse(code.decode(), url, entetes, bool(signature), erreur))
        url = urllib.parse.quote(suivante, safe=string.punctuation)
    return reponses


def page_de_verification(entetes):
    """Vrai pour la page de vérification de Cloudflare (code 403, en-tête « cf-mitigated: challenge »), servie aux robots
    inconnus à la place de celle du site : elle ne dit rien de lui."""
    return bool(re.search(r"^cf-mitigated:\s*challenge\s*$", entetes, re.I | re.M))


def adresses(url):
    """Racine du site en https (telle quelle pour un site du poste : essais), et adresses à tester."""
    p, hote = urllib.parse.urlsplit(url), domaine(url)
    nu = hote.removeprefix("www.")
    racine = f"{p.scheme}://{p.netloc}" if hote in LOCAUX else f"https://{hote}"
    return racine, [f"http://{nu}/", f"http://www.{nu}/", f"https://{nu}/", f"https://www.{nu}/",
                    *(f"{racine}/{c}" for c in (f"page-inexistante-kit-audit-{random.randrange(100000)}/", *SENSIBLES))]


def relever(dossier, url, racine, a_tester):
    d = Path(dossier)
    marque = lambda r: VERIFICATION if page_de_verification(r.entetes.decode("utf-8", "replace")) else ""

    reponses = demander(url)
    fin = reponses[-1]
    note = f"{SANS_REPONSE}{'' if fin.code == '000' else ' lisible'} : {fin.erreur}" if fin.erreur else SIGNEE if fin.signee else ""
    (d / "entetes_accueil.txt").write_bytes(b"".join(r.entetes for r in reponses) + f"{note}\n".encode())

    lignes = []
    for u in a_tester:
        *sauts, fin = demander(u, options=("--max-filesize", "65536") if u.endswith(SENSIBLES) else ())
        lignes += [f"== {u}", f"{fin.code} {len(sauts)} redirection(s) -> {fin.url}{marque(fin)}",
                   *(f"{r.code} -> {suivante.url}" for r, suivante in zip(sauts, [*sauts[1:], fin]))]
    (d / "redirections.txt").write_text("\n".join(lignes) + "\n", encoding="utf-8")

    lignes = []
    for nom in PUBLICS:
        fichier = d / nom.replace("/", "_")
        fin = demander(f"{racine}/{nom}", corps=str(fichier))[-1]
        if fin.code != "200":   # le corps d'une erreur n'est pas le fichier
            fichier.unlink(missing_ok=True)
        lignes.append(f"{fin.code} {nom}{marque(fin)}")
    (d / "fichiers_publics.txt").write_text("\n".join(lignes) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    relever(sys.argv[1], sys.argv[2], *adresses(sys.argv[2]))
