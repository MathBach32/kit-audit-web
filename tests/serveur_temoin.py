#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Serveur du site témoin (tests/site-temoin) : fichiers statiques, plus les cas qu'un simple
serveur de fichiers ne sait pas produire (redirections, délai, en-tête X-Robots-Tag, erreurs 404 et 500).

  python3 tests/serveur_temoin.py [PORT]     (défaut 8765 ; 0 = port libre, affiché au démarrage)

« {{base}} » est remplacé dans les fichiers texte par l'adresse du serveur (http://hôte:port).

Pour les tests de blocage, de débit et de signature (tests/reprise.sh, tests/signature.sh) :
  KIT_TEMOIN_REFUS=FICHIER    chemins (un par ligne, « * » pour tous) auxquels répondre 429 « Ralentissez »,
                              comme un hébergeur qui bloque le poste ; « chemin N » : seulement les N
                              premières requêtes (blocage qui se lève) ; « chemin N CODE » ou
                              « chemin - CODE » : répondre CODE (503 : page en maintenance) au lieu de 429 ;
                              fichier relu à chaque requête
  KIT_TEMOIN_SIGNATURE=FICHIER  si ce fichier existe, les 429 demandent une signature de robot (en-tête
                              Accept-Signature … tag="web-bot-auth"), comme le limiteur de robots de Shopify ; si
                              en plus il contient une valeur, une requête qui la porte dans son en-tête Signature,
                              avec Signature-Input et Signature-Agent, n'est jamais refusée
  KIT_TEMOIN_JOURNAL=FICHIER  une ligne par requête : heure (s), méthode, chemin, code
  KIT_TEMOIN_SIGNEES=FICHIER  une ligne par requête : heure (s), méthode, chemin, « valable », « refusée » (signature
                              partielle ou d'une autre valeur) ou « aucune »
"""
import os
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RACINE = Path(__file__).resolve().parent / "site-temoin"
REDIRECTIONS = {"/ancienne-page": "/actualites.html", "/Page_Ancienne.html": "/a-propos/",
                "/se-connecter": "/wp-login.php?redirect_to=%2F",   # destination exclue (config/exclusions_pages.txt)
                "/offre-du-jour": "/cart/add?id=9876543210"}   # remplirait le panier (config/adresses_action.txt)
ERREURS = {"/erreur-serveur": 500, "/surcharge.xml": 429}   # 429 : serveur qui refuse les robots
DEFI = "/defi.xml"   # protection anti-robots : 307 vers elle-même avec un cookie, puis 200
DELAIS = {"/lente.html": 2.0}
ENTETES = {"/x-robots.html": {"X-Robots-Tag": "noindex"}}
TYPES = {".html": "text/html; charset=utf-8", ".xml": "application/xml", ".txt": "text/plain; charset=utf-8",
         ".md": "text/markdown; charset=utf-8",   # agents.md (déclaré dans le sitemap) : pas une page HTML
         ".svg": "image/svg+xml", ".pdf": "application/pdf"}


VERROU = threading.Lock()
VUES = {}   # chemin → requêtes refusées jusqu'ici (blocage limité à N requêtes)


def refuse(chemin):
    """Code du refus à opposer à la requête (KIT_TEMOIN_REFUS), ou 0."""
    try:
        with open(os.environ["KIT_TEMOIN_REFUS"], encoding="utf-8") as f:
            regles = [l.split() for l in f if l.strip()]
    except (KeyError, OSError):
        return 0
    for regle in regles:
        if regle[0] in ("*", chemin):
            code = int(regle[2]) if len(regle) > 2 else 429
            if len(regle) == 1 or regle[1] == "-":
                return code
            with VERROU:
                VUES[regle[0]] = VUES.get(regle[0], 0) + 1
                return code if VUES[regle[0]] <= int(regle[1]) else 0
    return 0


def signature_attendue():
    try:
        return Path(os.environ["KIT_TEMOIN_SIGNATURE"]).read_text(encoding="utf-8").strip()
    except (KeyError, OSError):
        return ""


class Gestionnaire(SimpleHTTPRequestHandler):
    def log_message(self, *args):  # silencieux : le kit a ses propres journaux
        pass

    def send_response(self, code, message=None):
        super().send_response(code, message)
        if os.environ.get("KIT_TEMOIN_JOURNAL"):
            with VERROU, open(os.environ["KIT_TEMOIN_JOURNAL"], "a", encoding="utf-8") as f:
                f.write(f"{time.time():.3f}\t{self.command}\t{self.path}\t{code}\n")

    def do_HEAD(self):
        self.repondre(corps=False)

    def do_GET(self):
        self.repondre(corps=True)

    def signature(self):
        recus = [self.headers.get(n, "") for n in ("Signature", "Signature-Input", "Signature-Agent")]
        etat = "aucune" if not any(recus) else "valable" if all(recus) and recus[0] == signature_attendue() else "refusée"
        if os.environ.get("KIT_TEMOIN_SIGNEES"):
            with VERROU, open(os.environ["KIT_TEMOIN_SIGNEES"], "a", encoding="utf-8") as f:
                f.write(f"{time.time():.3f}\t{self.command}\t{self.path}\t{etat}\n")
        return etat

    def repondre(self, corps):
        chemin = self.path.split("?", 1)[0].split("#", 1)[0]
        signature = self.signature()
        time.sleep(DELAIS.get(chemin, 0))
        code = 0 if signature == "valable" else refuse(chemin)
        if code == 429:
            entetes = {"Retry-After": "1"}
            if os.path.exists(os.environ.get("KIT_TEMOIN_SIGNATURE", "/nonexistent")):
                entetes["Accept-Signature"] = 'sig1=("@authority" "signature-agent";key="sig1");created;expires;tag="web-bot-auth"'
            self.envoyer(429, "text/html; charset=utf-8", "<!doctype html><title>HTTP 429</title><h1>Ralentissez</h1>".encode(),
                         corps, entetes)
            return
        if code:
            self.envoyer(code, "text/html; charset=utf-8", f"<!doctype html><title>HTTP {code}</title><h1>Maintenance</h1>".encode(), corps)
            return
        if chemin in REDIRECTIONS:
            self.send_response(301)
            self.send_header("Location", REDIRECTIONS[chemin])
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if chemin == DEFI and "defi=ok" not in self.headers.get("Cookie", ""):
            self.send_response(307)
            self.send_header("Location", DEFI)
            self.send_header("Set-Cookie", "defi=ok; Path=/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if chemin == DEFI:
            self.envoyer(200, "application/rss+xml", b"<rss version=\"2.0\"></rss>\n", corps)
            return
        if chemin in ERREURS:
            self.envoyer(ERREURS[chemin], "text/html; charset=utf-8", b"<!doctype html><title>Erreur</title><h1>Erreur</h1>", corps)
            return
        fichier = (RACINE / chemin.lstrip("/")).resolve()
        if fichier.is_dir():
            fichier = fichier / "index.html"
        if RACINE not in fichier.parents or not fichier.is_file():
            contenu = "<!doctype html><html lang=\"fr\"><title>Erreur 404</title><h1>Page introuvable</h1></html>".encode()
            self.envoyer(404, "text/html; charset=utf-8", contenu, corps)
            return
        contenu = fichier.read_bytes()
        type_ = TYPES.get(fichier.suffix, "application/octet-stream")
        if type_.startswith(("text/", "application/xml")):
            contenu = contenu.replace(b"{{base}}", f"http://{self.headers.get('Host', 'localhost')}".encode())
        self.envoyer(200, type_, contenu, corps, ENTETES.get(chemin, {}))

    def envoyer(self, code, type_, contenu, corps, entetes=None):
        self.send_response(code)
        self.send_header("Content-Type", type_)
        self.send_header("Content-Length", str(len(contenu)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (entetes or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if corps:
            self.wfile.write(contenu)


if __name__ == "__main__":
    serveur = ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 8765), Gestionnaire)
    print(f"site témoin : http://127.0.0.1:{serveur.server_address[1]}/", flush=True)
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        pass
