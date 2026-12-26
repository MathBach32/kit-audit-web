# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Signature de robot (Web Bot Auth) : l'audit présente au site la signature que son propriétaire a créée pour lui.

Certaines plateformes limitent les robots inconnus : Shopify leur répond 429 et demande une signature (en-tête
Accept-Signature … tag="web-bot-auth"). Le propriétaire de la boutique peut en créer une dans son administration
(Boutique en ligne > Préférences > Crawler access). Elle tient en trois en-têtes, à joindre à chaque requête, et vaut
pour un seul nom d'hôte, jusqu'à une date fixée à sa création. Le kit l'envoie telle quelle : il ne signe rien.

  python3 -m signature enregistrer URL [FICHIER] → garde les trois valeurs trouvées dans un texte (le message entier
                                     du propriétaire convient) : collé dans le terminal sans s'afficher, reçu sur
                                     l'entrée standard, ou lu dans FICHIER
  python3 -m signature etat URL    → une ligne pour le journal de l'audit : signature envoyée, expirée, ou enregistrée
                                     pour un autre nom d'hôte ; rien sans signature pour ce site
  python3 -m signature liste       → hôtes et dates de fin
  python3 -m signature supprimer URL
  python3 -m signature lychee URL  → configuration de lychee (TOML) : les en-têtes, pour les seuls hôtes signés du site

Qui détient ces valeurs passe le limiteur de robots de ce site : elles restent hors du dépôt, dans
~/.config/audit-kit/signatures.json (droits 600 ; KIT_AUDIT_SIGNATURES pour un autre fichier). Le kit ne les affiche
jamais et ne les écrit ni dans un journal, ni dans un résultat, ni sur une ligne de commande.

Elles ne partent que vers l'hôte exact pour lequel elles sont enregistrées, en https (http : vers le poste lui-même
seulement, pour les tests). Sont signés l'exploration (SignatureRobot, middleware de Scrapy), les requêtes Python du
kit (Signataire, pour urllib), celles de curl pour bin/entetes (lib/entetes_releve.py) et lychee ; ne le sont pas les
outils fondés sur Chrome et PageSpeed Insights. Limites de lychee : il garde les en-têtes d'un hôte en suivant une redirection, même vers un autre site, et ne
distingue pas les ports d'un même hôte (les liens en http, eux, sont réécrits en https avant l'envoi : voir lychee()).
"""
import base64
import functools
import json
import os
import re
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from kit import domaine_racine, normaliser_url, recuperer

NOMS = ("Signature-Input", "Signature", "Signature-Agent")
LOCAUX = ("127.0.0.1", "localhost")
BIENTOT = 7 * 86400   # secondes avant la fin où le journal prévient
# Clés publiques des plateformes connues, pour contrôler une signature à la saisie sans rien demander au site
ANNUAIRES = {"https://shopify.com": "https://shopify.com/.well-known/http-message-signatures-directory"}
# Composants signés compatibles avec une signature réutilisée pour toutes les pages d'un hôte
COMPOSANTS = {'"@authority"', '"@scheme"', '"signature-agent"'}


class Refus(ValueError):
    """Texte inutilisable : le message dit pourquoi, sans jamais citer une valeur."""


# --- Lecture du texte reçu --------------------------------------------------------------------------
JETON = r"[A-Za-z*][\w\-.*]*"
VALEUR = r"(?:\"[^\"]*\"|:[A-Za-z0-9+/=\s]*:|\?[01]|-?\d+(?:\.\d+)?|[A-Za-z*][\w\-.:/*+%!#$&'^`|~]*)"
CHAMPS = {
    "Signature-Input": re.compile(rf"(?<![\w\-.*])({JETON}\s*=\s*\([^()]*\)(?:\s*;\s*{JETON}(?:\s*=\s*{VALEUR})?)+)"),
    "Signature": re.compile(rf"(?<![\w\-.*])({JETON}\s*=\s*:[A-Za-z0-9+/=\s]+:)"),
    "Signature-Agent": re.compile(rf"signature-agent\W{{0,12}}?((?:{JETON}\s*=\s*)?\"\s*https?://[^\"\s<>]+(?:\s*<[^>]*>)?\s*\")", re.I),
}
AGENT_SANS_GUILLEMETS = re.compile(r"signature-agent[\s:*`']{0,12}(https?://[^\"\s<>]*[\w/])", re.I)   # sans la ponctuation qui suit
IMPRIMABLE = re.compile(r"[\x20-\x7e]{1,4096}")   # ce qu'un en-tête HTTP peut porter


def nettoyer(texte):
    """Texte collé ramené à ce que le propriétaire voyait dans son administration : guillemets droits, espaces
    ordinaires, ni caractère invisible, ni chevron de citation, ni repère de collage du terminal."""
    texte = re.sub(r"\x1b\[20[01]~", "", texte).replace("\r\n", "\n").replace("\r", "\n")
    texte = re.sub("[\u200b\u200c\u200d\u2060\ufeff\u00ad]", "", texte)
    texte = re.sub("[\u00a0\u2007\u202f\t]", " ", texte)
    texte = re.sub(r"« ?| ?»", '"', texte)
    texte = re.sub("[\u201c\u201d\u201e\u201f\u2033]", '"', texte).replace('\\"', '"')
    return re.sub(r"(?m)^ *(?:> ?)+", "", texte)


def recoller(valeur):
    """Valeur sur une seule ligne. Seules les coupures de ligne disparaissent (une espace reste entre deux composants) :
    la suite est envoyée telle que la plateforme l'a écrite."""
    return re.sub(r" *\n\s*", "", re.sub(r'" *\n\s*"', '" "', valeur)).strip()


def recoller_lignes(texte):
    """Texte dont les lignes d'un même paragraphe sont mises bout à bout. Une ligne vide ou le nom d'un en-tête sépare deux
    paragraphes : sans cela, la suite du message (un numéro de téléphone…) se collerait à la fin d'une valeur."""
    texte = re.sub(r"(?im)^([^\w\n]*signature(?:-input|-agent)?[^\w\n]*)$", r"\n\1\n", texte)   # nom seul sur sa ligne
    texte = re.sub(r"(?im)^(?=[^\w\n]*signature(?:-input|-agent)?\b)", "\n", texte)
    return "\n".join(recoller(p) for p in re.split(r"\n\s*\n", texte))


def reconnaitre(texte):
    trouvees = {"Signature-Input": {recoller(v) for v in CHAMPS["Signature-Input"].findall(texte)}}
    reste = CHAMPS["Signature-Input"].sub(" ", texte)   # il cite lui-même « signature-agent » parmi ses composants
    trouvees["Signature"] = {re.sub(r"\s+", "", v) for v in CHAMPS["Signature"].findall(reste)}
    agents = {re.sub(r"\s*<[^>]*>|\s+", "", v) for v in CHAMPS["Signature-Agent"].findall(reste)}
    trouvees["Signature-Agent"] = agents or {f'"{v}"' for v in AGENT_SANS_GUILLEMETS.findall(reste)}
    return trouvees


def entiere(entree):
    """Vrai si rien ne montre que Signature-Input a été coupée : usage (tag), date de fin, une valeur à chaque paramètre et
    dix chiffres à chaque date."""
    p = parametres(entree)
    return {"tag", "expires"} <= set(p) and all(p.values()) and all(re.fullmatch(r"\d{10}", p[d]) for d in ("created", "expires") if d in p)


def reperer(texte):
    """{en-tête: ensemble des valeurs différentes trouvées dans le texte}, reconnues à leur forme. Ce que le premier essai
    laisse manquant ou incomplet est cherché une seconde fois sans les fins de ligne : une ligne trop longue a pu être
    coupée au milieu d'un mot."""
    texte = nettoyer(texte)
    trouvees = reconnaitre(texte)
    incomplets = [n for n, v in trouvees.items() if not v or n == "Signature-Input" and not all(map(entiere, v))]
    if incomplets:
        seconde = reconnaitre(recoller_lignes(texte))
        trouvees.update({n: seconde[n] for n in incomplets if seconde[n]})
    return trouvees


def manquantes(texte):
    return [n for n, v in reperer(texte).items() if not v]


def parametres(entree):
    """Paramètres de Signature-Input (keyid, tag, created, expires…), sans leurs guillemets."""
    return {nom: valeur.strip('"') for nom, valeur in
            re.findall(rf";\s*({JETON})(?:\s*=\s*({VALEUR}))?", entree[entree.find(")"):])}


def expiration(valeurs):
    """Date de fin (secondes depuis 1970), 0 si elle manque ou est illisible."""
    fin = parametres(valeurs["Signature-Input"]).get("expires", "")
    return int(fin) if fin.isdigit() else 0


def composants(entree):
    """Composants signés, avec leurs paramètres : ['"@authority"', '"signature-agent";key="sig1"']."""
    return re.findall(r'"[^"]*"(?:;[^\s()]+)?', entree[entree.find("(") + 1:entree.find(")")])


def extraire(texte):
    """Les trois en-têtes trouvés dans un texte, contrôlés ; Refus si l'un manque ou ne peut pas servir."""
    trouvees = reperer(texte)
    absents = [n for n, v in trouvees.items() if not v]
    if absents:
        raise Refus(f"introuvable dans ce texte : {', '.join(absents)} (il faut les trois valeurs : {', '.join(NOMS)})")
    if any(len(v) > 1 for v in trouvees.values()):
        raise Refus("ce texte contient plusieurs signatures différentes : ne donner que celle de ce site")
    valeurs = {n: next(iter(trouvees[n])) for n in NOMS}
    entree, signature = valeurs["Signature-Input"], valeurs["Signature"]
    if any(not IMPRIMABLE.fullmatch(v) for v in valeurs.values()):
        raise Refus("une des valeurs contient un caractère inattendu : la recopier depuis l'administration de la boutique")
    if entree.split("=", 1)[0].strip() != signature.split("=", 1)[0].strip():
        raise Refus("Signature-Input et Signature n'ont pas le même nom (« sig1 »…) : elles viennent de deux signatures différentes")
    try:
        octets = len(base64.b64decode(signature.split(":")[1], validate=True))
    except ValueError:
        octets = 0
    if octets != 64 and octets < 256:   # Ed25519, ou RSA d'au moins 2048 bits : les deux seuls admis par Web Bot Auth
        raise Refus("la valeur Signature est incomplète : la recopier en entier, avec ses deux-points au début et à la fin")
    if parametres(entree).get("tag") != "web-bot-auth":
        raise Refus("ce n'est pas une signature de robot (tag=\"web-bot-auth\" absent de Signature-Input)")
    signes = composants(entree)
    if '"@authority"' not in signes or any(c.split(";")[0] not in COMPOSANTS for c in signes):
        raise Refus("cette signature ne vaut que pour une requête précise, pas pour toutes les pages du site")
    if not entiere(entree):
        raise Refus("la valeur Signature-Input est incomplète (date de fin absente ou coupée, par exemple) : la recopier en entier")
    fin = expiration(valeurs)
    if fin <= time.time():
        raise Refus(f"cette signature a expiré le {jour(fin)} : en demander une nouvelle au propriétaire du site")
    return valeurs


# --- Fichier des signatures -------------------------------------------------------------------------
def nom_ascii(hote):
    """Nom d'hôte en minuscules, sans accents (« café.fr » → « xn--caf-dma.fr ») ; ValueError s'il est invalide."""
    hote = (hote or "").lower()
    return hote if hote.isascii() else hote.encode("idna").decode("ascii")


def fichier():
    return Path(os.environ.get("KIT_AUDIT_SIGNATURES") or Path.home() / ".config/audit-kit/signatures.json")


def autorite(url):
    """Hôte d'une adresse, avec son port s'il n'est pas celui du protocole, comme le composant @authority d'une
    signature (RFC 9421, 2.2.3) : un nom accentué s'écrit comme les outils le demandent (xn--…) ; "" si une requête
    vers cette adresse ne doit pas être signée (http ailleurs que sur le poste, adresse invalide)."""
    try:
        p = urllib.parse.urlsplit(url)
        hote, port = nom_ascii(p.hostname), p.port
    except ValueError:
        return ""
    if not hote or not (p.scheme == "https" or p.scheme == "http" and hote in LOCAUX):
        return ""
    return hote if port in (None, 443 if p.scheme == "https" else 80) else f"{hote}:{port}"


def lire():
    """Contenu du fichier des signatures, {} s'il n'existe pas ; ValueError ou OSError s'il est illisible. Une signature abîmée
    (fichier retouché à la main) est écartée : urllib et lychee en citeraient la valeur dans leur message d'erreur."""
    try:
        d = json.loads(fichier().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(d, dict):
        raise ValueError("format inattendu")
    saines = {h: s for h, s in d.items() if isinstance(s, dict) and all(isinstance(s.get(n), str) and IMPRIMABLE.fullmatch(s[n]) for n in NOMS)}
    for h in d.keys() - saines.keys():
        print(f"attention : signature de robot de {h} abîmée dans {fichier()}, ignorée : l'enregistrer de nouveau (bin/signature)", file=sys.stderr)
    return saines


@functools.lru_cache(maxsize=None)
def signatures():
    """Signatures enregistrées, par hôte, lues une fois par processus. Fichier illisible : aucune, et c'est dit."""
    try:
        return lire()
    except (OSError, ValueError) as e:   # le message de l'exception pourrait citer le fichier : seulement son type
        print(f"attention : {fichier()} illisible ({type(e).__name__}) : requêtes envoyées sans signature", file=sys.stderr)
        return {}


def ecrire(toutes):
    """Remplace le fichier d'un seul coup, lisible par l'utilisateur seul."""
    f = fichier()
    f.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descripteur, provisoire = tempfile.mkstemp(dir=f.parent, prefix=".signatures-")   # créé avec les droits 600
    try:
        with os.fdopen(descripteur, "w", encoding="utf-8") as s:
            json.dump(toutes, s, ensure_ascii=False, indent=1)
        os.replace(provisoire, f)
    except BaseException:
        os.unlink(provisoire)
        raise
    signatures.cache_clear()


# --- Envoi --------------------------------------------------------------------------------------------
def pour(url):
    """En-têtes à joindre à une requête vers url ; {} sans signature valable pour cet hôte exact. La date de fin est
    revue à chaque requête : un audit peut durer plusieurs heures."""
    s = signatures().get(autorite(url))
    return {n: s[n] for n in NOMS} if s and expiration(s) > time.time() else {}


def non_reconnue(obtenues, refusees):
    """Vrai si le site ne reconnaît pas la signature : refusees refus en 429, qui en redemandent une malgré celle envoyée, face
    aux pages obtenues avec elle. De rares refus parmi beaucoup de pages obtenues ont une autre raison (limite propre à
    une adresse), et quelques pages sont servies à tout robot, signé ou non."""
    return obtenues < 20 * refusees


class SignatureRobot:
    """Middleware de Scrapy, le dernier avant l'envoi (priorité 990) : pose la signature et la retire au retour, car
    advertools écrit dans son relevé les en-têtes de chaque requête. request.meta["kit_signee"] dit à
    lib/scrapy_attente.py et au relevé que la requête est partie signée."""

    @staticmethod
    def retirer(request):
        for nom in NOMS:
            request.headers.pop(nom, None)

    def process_request(self, request, spider=None):
        self.retirer(request)
        request.meta.pop("kit_signee", None)   # recopié par request.copy() : revu à chaque envoi
        entetes = pour(request.url)
        if entetes:
            request.meta["kit_signee"] = True
            for nom, valeur in entetes.items():
                request.headers[nom] = valeur

    def process_response(self, request, response, spider=None):
        self.retirer(request)
        return response

    def process_exception(self, request, exception, spider=None):
        self.retirer(request)


class Signataire(urllib.request.BaseHandler):
    """Pour urllib : signature posée juste avant l'envoi, redirections comprises (en-têtes « non redirigés » : urllib
    ne les recopie pas vers la destination, qui n'est signée que si son hôte l'est)."""
    handler_order = 900

    def http_request(self, requete):
        for nom, valeur in pour(requete.full_url).items():
            requete.add_unredirected_header(nom, valeur)
        return requete

    https_request = http_request


@functools.lru_cache(maxsize=None)
def ouvreur():
    return urllib.request.build_opener(Signataire())


def hotes_du_site(url):
    """Hôtes ayant une signature et appartenant au site d'url (www. ignoré), celui d'url en dernier."""
    racine = domaine_racine(nom_ascii(urllib.parse.urlsplit(url).hostname))
    return sorted((h for h in signatures() if domaine_racine(urllib.parse.urlsplit("//" + h).hostname or "") == racine),
                  key=lambda h: h == autorite(url))


def lychee(url):
    """Configuration de lychee : en-têtes par nom d'hôte, que lychee n'envoie pas aux autres sites (sauf redirection). Il ne
    regarde pas le protocole : un lien en http vers un hôte signé est réécrit en https, sinon la signature partirait en
    clair. Chaque valeur est seule sur sa ligne : dans un message d'erreur, lychee recopie la ligne de configuration
    qu'il ne comprend pas, celle d'un nom et non d'une valeur."""
    tables = {}
    for hote in hotes_du_site(url):
        nom = urllib.parse.urlsplit("//" + hote).hostname
        entetes = pour(f"{'http' if nom in LOCAUX else 'https'}://{hote}/")
        if entetes:
            tables[nom] = f"[hosts.{json.dumps(nom)}.headers]\n" + "".join(f"{json.dumps(n)} = {json.dumps(v)}\n" for n, v in entetes.items())
    en_https = [f"^http://{re.escape(nom)}/ https://{nom}/" for nom in tables if nom not in LOCAUX]
    return "\n".join([*([f"remap = {json.dumps(en_https)}\n"] if en_https else []), *tables.values()]) or "# aucune signature de robot pour ce site\n"


# --- Messages et commandes ----------------------------------------------------------------------------
def jour(secondes, heure=False):
    return datetime.fromtimestamp(secondes).strftime("%d/%m/%Y à %H h %M" if heure else "%d/%m/%Y")


def etat(url):
    """Ce que l'audit d'url fait de la signature enregistrée, en une ligne ; "" s'il n'y en a pas pour ce site."""
    hote = hote_de(url)
    s = signatures().get(hote)
    if s:
        fin = expiration(s)
        if fin <= time.time():
            return (f"attention : la signature de robot de {hote} a expiré le {jour(fin)}, elle n'est plus envoyée : en demander "
                    "une nouvelle au propriétaire du site, puis bin/signature")
        return f"signature de robot jointe aux requêtes vers {hote} (valable jusqu'au {jour(fin)}" + (
            ", à renouveler bientôt)" if fin - time.time() < BIENTOT else ")")
    autres = hotes_du_site(url)
    if autres:
        return (f"attention : la signature de robot enregistrée vaut pour {', '.join(autres)}, pas pour {hote} : elle n'est pas envoyée "
                f"à {hote} (en demander une pour ce nom exact, ou auditer https://{autres[0]}/)")
    return ""


def verifier(valeurs, hote):
    """Hôte pour lequel la signature est authentique, parmi hote et sa variante avec ou sans « www. » ; "" si elle ne
    l'est pour aucun ; None si on ne peut pas le savoir (plateforme sans clé publique connue, hors ligne, clé
    remplacée). Rien n'est demandé au site : la clé publique vient de la plateforme (RFC 9421, 3.2)."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        agent = valeurs["Signature-Agent"]
        membre = agent[agent.index('"'):]
        cles = json.loads(recuperer(ANNUAIRES[membre.strip('"')], delai=10)[2])
        nom_cle = parametres(valeurs["Signature-Input"])["keyid"]
        cle = next(k for k in cles.get("keys", [cles]) if k.get("kid") == nom_cle and k.get("crv") == "Ed25519")
        publique = Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(cle["x"] + "=="))
        signes = composants(valeurs["Signature-Input"])
        for candidat in (hote, domaine_racine(hote) if hote.startswith("www.") else "www." + hote):
            connus = {'"@authority"': candidat, '"@scheme"': "https", '"signature-agent"': agent}
            base = [f"{c}: {membre if ';' in c else connus[c]}" for c in signes]
            base.append(f'"@signature-params": {valeurs["Signature-Input"].split("=", 1)[1].strip()}')
            try:
                publique.verify(base64.b64decode(valeurs["Signature"].split(":")[1]), "\n".join(base).encode())
                return candidat
            except InvalidSignature:
                continue
        return ""
    except Exception:  # noqa: BLE001 — contrôle facultatif : sans réponse claire, on ne sait pas
        return None


def lire_terminal(hote):
    """Texte collé dans le terminal, sans qu'il s'affiche. La lecture s'arrête seule quand les trois valeurs sont là et
    que plus rien n'arrive depuis une seconde ; ce qui suivrait est jeté, sans quoi l'interpréteur de commandes
    prendrait la fin du message pour des commandes."""
    import select
    import termios
    import tty
    print(f"Coller ici le message qui contient la signature de {hote} (en entier, il sera trié).\n"
          "Rien ne s'affiche pendant le collage, c'est voulu. Ctrl+C pour abandonner.", file=sys.stderr)
    fd, recu, dit = sys.stdin.fileno(), b"", b""
    reglages = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd, termios.TCSANOW)
        while True:
            if select.select([fd], [], [], 1.0)[0]:
                bloc = os.read(fd, 65536)
                recu += bloc.replace(b"\x04", b"")
                if not bloc or b"\x04" in bloc:   # fin de fichier, Ctrl+D
                    break
            elif recu.strip():
                absents = manquantes(recu.decode("utf-8", "replace"))
                if not absents:
                    break
                if recu != dit:
                    print(f"Il manque encore : {', '.join(absents)}. Coller la suite, ou Ctrl+C pour abandonner.", file=sys.stderr)
                    dit = recu
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, reglages)
    return recu.decode("utf-8", "replace")


def hote_de(adresse):
    """Hôte à signer pour l'adresse d'un site, même donnée en http (le site redirige alors vers https)."""
    url = normaliser_url(adresse)
    hote = autorite(url) or autorite(re.sub(r"^http:", "https:", url))
    if not hote:
        raise Refus(f"adresse invalide : {adresse}")
    return hote


def enregistrer(adresse, source=None):
    hote = hote_de(adresse)
    nom = urllib.parse.urlsplit(normaliser_url(adresse)).hostname
    if re.search("[ßς\u200c\u200d]", nom):   # « ss » pour Python, xn--… pour curl et les navigateurs : deux domaines différents
        raise Refus(f"les outils ne lisent pas tous le nom {nom} de la même façon : le donner sous sa forme xn--…")
    if source and source != "-":
        texte = Path(source).read_text(encoding="utf-8", errors="replace")
    else:
        texte = lire_terminal(hote) if sys.stdin.isatty() else sys.stdin.buffer.read().decode("utf-8", "replace")
    valeurs = extraire(texte)
    verifiee = verifier(valeurs, hote)
    if verifiee:
        if verifiee != hote:
            print(f"attention : cette signature a été créée pour {verifiee}, pas pour {hote} : enregistrée pour {verifiee}")
        hote = verifiee
    toutes = lire()
    toutes[hote] = {**valeurs, "enregistree": datetime.now().strftime("%Y-%m-%d")}
    ecrire(toutes)
    print(f"signature de robot enregistrée pour {hote}, valable jusqu'au {jour(expiration(valeurs), heure=True)}")
    if verifiee == "":
        print(f"attention : d'après la clé publique de la plateforme, cette signature n'est pas valable pour {hote} : mal recopiée, "
              "ou créée pour un autre domaine. Le limiteur de robots la refusera sans doute.")
    else:
        print("authenticité vérifiée avec la clé publique de la plateforme, sans rien demander au site" if verifiee else
              "authenticité non contrôlée : clé publique de la plateforme inconnue du kit, ou injoignable")
    if source and source != "-":
        print(f"penser à supprimer {source}, qui contient encore la signature")
    return 0


def lister():
    for hote, s in sorted(signatures().items()):
        fin = expiration(s)
        print(f"{hote} : " + ("expirée depuis le " if fin <= time.time() else "valable jusqu'au ") + jour(fin, heure=True))
    if not signatures():
        print("aucune signature de robot enregistrée")
    return 0


def supprimer(adresse):
    hote, toutes = hote_de(adresse), lire()
    if hote not in toutes:
        raise Refus(f"aucune signature enregistrée pour {hote}")
    del toutes[hote]
    ecrire(toutes)
    print(f"signature de robot de {hote} supprimée du poste (chez la plateforme, elle reste valable jusqu'à sa date de fin)")
    return 0


COMMANDES = {"enregistrer": (enregistrer, 1, 2), "etat": (lambda url: print(etat(url), end="\n" if etat(url) else ""), 1, 1),
             "liste": (lister, 0, 0), "supprimer": (supprimer, 1, 1), "lychee": (lambda url: print(lychee(url), end=""), 1, 1)}


def principal(arguments):
    commande, mini, maxi = COMMANDES.get(arguments[0] if arguments else "", (None, 0, 0))
    if not commande or not mini <= len(arguments) - 1 <= maxi:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        return commande(*arguments[1:]) or 0
    except KeyboardInterrupt:
        print("\nabandonné : rien n'est enregistré", file=sys.stderr)
        return 130
    except (OSError, ValueError) as e:   # Refus compris ; un ValueError de json ne cite que la position de l'erreur
        print(f"ERREUR : {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
