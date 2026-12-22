# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Contrôles des fonctions du kit une à une, sans site témoin ni navigateur, sur le poste seul (quelques secondes).

  python3 tests/unites.py [MOTIF]     (MOTIF : ne lance que les contrôles dont le nom le contient)

Chaque fonction controle_* renvoie la liste de ses erreurs, vide si tout est conforme. Lancé aussi par
tests/verifier.sh. Code de retour : 0 si conforme.
"""
import base64
import contextlib
import http.server
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "lib"))
os.environ["PATH"] = f"{RACINE}/.venv/bin:{Path.home()}/.local/bin:{os.environ['PATH']}"

import kit  # noqa: E402
import liens_resume  # noqa: E402
import seo_advertools  # noqa: E402
import signature  # noqa: E402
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


def message(v, forme="{n} :\n{v}\n\n", ordre=("Signature", "Signature-Input", "Signature-Agent")):
    return "Bonjour,\n\nVoici les valeurs :\n\n" + "".join(forme.format(n=n, v=v[n]) for n in ordre) + "Bonne journée (à bientôt) ;\n06 00 00 00 00\n"


def controle_signature_lue_dans_un_message():
    """Le message du propriétaire est accepté tel qu'une messagerie le déforme, et chaque valeur en ressort intacte."""
    v = fabriquer()
    w = fabriquer(agent='sig1="https://plateforme.example"', composants='"@authority" "signature-agent";key="sig1"')
    simple = message(v)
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
    }
    erreurs = []
    for nom, texte in [*formes.items(), ("agent nommé", message(w))]:
        attendu = w if nom == "agent nommé" else v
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
        "incomplète": message({**v, "Signature": "sig1=:" + v["Signature"][6:50] + ":"}),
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
    """Fichier de signatures provisoire (les hôtes s'écrivent avec « __ » pour « : » et « _ » pour « . »)."""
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


@contextlib.contextmanager
def serveur(reponse):
    """Serveur local : reponse(chemin) → (code, en-têtes, corps). Rend (port, [(chemin, en-têtes de signature reçus)])."""
    recus = []

    class G(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            recus.append((self.path, sorted(n for n in signature.NOMS if self.headers.get(n))))
            code, entetes, corps = reponse(self.path)
            self.send_response(code)
            for n, v in {"Content-Length": str(len(corps)), **entetes}.items():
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


def controle_signature_envoyee_au_seul_hote_signe():
    """pour(), etat() et urllib : hôte exact, https, non expirée ; rien ne suit une redirection vers un autre site."""
    erreurs = []
    v = fabriquer()
    with signatures(boutique_example=v, vieille_example=fabriquer(fin=-10), www_seule_example=v):
        oui, non = {"https://boutique.example/", "https://BOUTIQUE.example:443/a?b=1"}, {
            "http://boutique.example/", "https://www.boutique.example/", "https://boutique.example:8443/", "https://vieille.example/",
            "https://boutique.example.pirate.example/", "https://pirate.example/?u=https://boutique.example/", "ftp://boutique.example/", "https://["}
        erreurs += [f"non signée : {u}" for u in oui if signature.pour(u) != v] + [f"signée : {u}" for u in non if signature.pour(u)]
        for url, motif in {"https://boutique.example/": "^signature de robot jointe aux requêtes vers boutique.example \\(valable",
                           "http://boutique.example/": "^signature de robot jointe", "https://vieille.example/": "a expiré le",
                           "https://seule.example/": "vaut pour www.seule.example, pas pour seule.example", "https://autre.example/": "^$"}.items():
            if not re.search(motif, signature.etat(url)):
                erreurs.append(f"etat({url}) : « {signature.etat(url)} »")
    with serveur(lambda c: (200, {"Content-Type": "text/html"}, b"<p>tiers</p>")) as (tiers, recus_tiers):
        page = f'<a href="/ok">ok</a><a href="http://localhost:{tiers}/lien">tiers</a>'.encode()
        with serveur(lambda c: (302, {"Location": f"http://localhost:{tiers}/arrivee"}, b"") if c == "/sortie" else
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
            with serveur(lambda c: (200, {"Content-Type": "application/json"}, json.dumps(reponse).encode())) as (port, _):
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
