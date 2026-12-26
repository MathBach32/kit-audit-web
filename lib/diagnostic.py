# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Diagnostic d'un audit incomplet : causes probables de chaque échec, indices tirés des journaux,
remède, commande de reprise et demande prête à coller dans une nouvelle session Claude Code.

  python3 -m diagnostic ecrire DOSSIER     → DOSSIER/diagnostic.json et diagnostic.md (supprimés si
                                             tout est complet) ; affiche un résumé
  python3 -m diagnostic reprenables DOSSIER → outils à reprendre dont la cause probable est passagère
                                             (blocage, délai…), un par ligne : reprise automatique de bin/tout
  python3 -m diagnostic blocage DOSSIER    → outils dont la cause probable est un blocage par l'hébergeur,
                                             un par ligne : bin/tout ralentit avant de les reprendre

S'appuie sur le bilan (lib/bilan.py) : un outil « incomplet » ou « en échec » reçoit les causes du
catalogue CAUSES dont les motifs apparaissent dans ses journaux, classées par nombre d'indices.
Le diagnostic est un document de travail : il ne figure pas dans la synthèse remise au client.
"""
import json
import re
import shlex
import sys
from datetime import datetime
from pathlib import Path

from bilan import bilan

RACINE = Path(__file__).resolve().parents[1]
I = re.I

# Catalogue des causes connues. motifs : expressions cherchées dans les journaux de l'outil ;
# codes : codes de retour qui la désignent ; passagere : une simple reprise plus tard peut suffire
# (sinon il faut d'abord corriger quelque chose) ; poids : priorité à indices égaux ; precise : la cause précise
# celle qu'elle nomme (mêmes refus) et passe juste devant elle quand les deux sont désignées.
CAUSES = [
    # Les refus 429 désignent aussi « blocage », par des indices bien plus nombreux que la seule ligne qui relève
    # la signature demandée (seo_advertools), d'où « precise ». Constaté sur une boutique Shopify en décembre 2026 :
    # fiches produit encore refusées au robot après 48 h sans requête, quelques-unes seulement à une autre reprise.
    {"id": "signature_refusee", "precise": "blocage",
     "libelle": "Signature de robot envoyée, mais refusée par le limiteur du site",
     "motifs": [r"malgré la signature de robot"], "passagere": False, "poids": 5,
     "explication": "L'audit a joint à ses requêtes la signature enregistrée pour ce site (Web Bot Auth), et le site a "
                    "quand même répondu 429. D'après l'aide de Shopify, c'est le signe d'une signature non valable : mal "
                    "recopiée, révoquée, ou créée pour un autre domaine (exemple.fr et www.exemple.fr en sont deux).",
     "remede": "Demander au propriétaire du site une nouvelle signature, pour le nom exact du site (Shopify : Boutique en "
               "ligne > Préférences > Crawler access), l'enregistrer avec bin/signature, puis reprendre."},
    {"id": "signature_robots", "precise": "blocage",
     "libelle": "Limiteur de robots du site (Cloudflare, Shopify…) : signature de robot exigée (Web Bot Auth)",
     "motifs": [r"signature de robot", r"web-bot-auth"], "exclure": r"malgré la signature", "passagere": False, "poids": 5,
     "explication": "Le site répond 429 en demandant aux robots une signature (Web Bot Auth, en-tête Accept-Signature). "
                    "Ce limiteur refuse surtout le robot d'exploration, souvent sur le catalogue (fiches produit, "
                    "collections), alors qu'un navigateur obtient les mêmes pages : ralentir ou attendre ne suffit pas.",
     "remede": "Ne pas relancer l'exploration en boucle : une reprise plus tard n'obtient au mieux que quelques pages. "
               "Demander au propriétaire du site une signature pour l'audit (Shopify : Boutique en ligne > Préférences > "
               "Crawler access), l'enregistrer avec bin/signature, puis reprendre : l'exploration, la vérification des "
               "liens et le relevé des en-têtes la joindront à leurs requêtes. Les outils fondés sur Chrome (Lighthouse, "
               "Unlighthouse, captures) mesurent ces pages sans elle."},
    {"id": "verification", "libelle": "Page de vérification servie aux robots à la place du site (Cloudflare, Shopify…)",
     "motifs": [r"page de vérification"], "passagere": False, "poids": 5,
     "explication": "Le site répond aux outils qu'il ne connaît pas par une page de vérification (code 403, en-tête "
                    "cf-mitigated: challenge), alors qu'un navigateur obtient la vraie page. Rien n'en est déduit sur le site.",
     "remede": "Boutique Shopify : demander au propriétaire une signature pour l'audit (Boutique en ligne > Préférences > "
               "Crawler access), l'enregistrer avec bin/signature, puis reprendre. Si le journal dit qu'une signature était "
               "jointe, elle n'est pas reconnue : en demander une nouvelle. Autre site : demander au propriétaire d'autoriser "
               "l'adresse IP du poste d'audit dans sa protection (Cloudflare…), puis reprendre."},
    {"id": "blocage", "libelle": "Blocage par le pare-feu de l'hébergeur (trop de requêtes du poste d'audit)",
     # 429 et 503 seulement comme codes de réponse (pas une durée ni un chemin qui contiendrait ces chiffres)
     "motifs": [r"(code|status|statut|HTTP|\[)\W{0,3}(429|503)\b", r"\b(429|503) (Too Many|Service Unavailable|Unknown Status)",
                r"status_count/(429|503)", r"Ralentissez", r"Too Many Requests", r"trop de requêtes", r"service indisponible",
                r"interstiti", r"ERR_CONNECTION_(RESET|REFUSED|CLOSED)", r"Connection reset by peer", r"handshake",
                r"ERR_SSL_PROTOCOL", r"unexpected eof", r"Remote end closed connection", r"refuse l'accès",
                r"refusée? par le serveur", r"blocage probable"],
     # port de débogage du navigateur local ; page isolée en erreur alors que le site répond (cause page_erreur)
     "exclure": r"ECONNREFUSED (127\.|::1)|erreur propre à la page", "passagere": True, "poids": 3,
     "explication": "L'hébergeur limite les robots trop rapides : il répond 429 ou 503, remplace la page par un écran "
                    "interstitiel ou refuse la connexion pendant quelques minutes. Les pages concernées n'ont pas été mesurées.",
     "remede": "Reprendre plus tard les seules parties manquantes : l'audit est déjà passé à une allure plus lente, "
               "retenue pour ce site. Si le blocage persiste à l'allure lente, demander à l'hébergeur d'autoriser "
               "l'adresse IP du poste d'audit, ou lancer l'audit depuis une autre connexion."},
    {"id": "page_erreur", "libelle": "Pages en erreur alors que le reste du site répond",
     "motifs": [r"erreur propre à la page"], "passagere": True, "poids": 3,
     "explication": "Certaines pages répondent par une erreur (503, page trop lente, écran interstitiel) alors que "
                    "l'accueil répond normalement : maintenance d'une page, page très lente, ou protection propre à "
                    "certaines adresses. Elles ont été sautées pour ne pas mesurer une page d'erreur.",
     "remede": "Ouvrir ces pages dans un navigateur : si elles sont en erreur, c'est un constat à remonter au client ; "
               "sinon reprendre plus tard les seules parties manquantes."},
    # code 127 (commande introuvable) : Node seulement pour les outils qui en dépendent
    {"id": "node", "libelle": "Node.js introuvable (audit lancé hors d'un terminal ?)",
     "motifs": [r"env: .?node", r"node: (not found|introuvable)", r"Node [\d.]+ ou plus récent introuvable", r"nvm install"],
     "codes": [127], "outils_codes": ["accessibilite", "lighthouse", "unlighthouse"], "passagere": False, "poids": 4,
     "explication": "Les outils fondés sur Node (pa11y-ci, Lighthouse, Unlighthouse) n'ont pas trouvé Node.",
     "remede": "Lancer ./installer.sh --verifier dans le dossier du kit ; installer Node avec nvm si besoin."},
    {"id": "outil_absent", "libelle": "Outil ou dépendance du kit absent",
     "motifs": [r"introuvable\. Lancer \./installer\.sh", r"command not found", r"ModuleNotFoundError", r"Cannot find module",
                r"environnement Python absent"],
     "codes": [127], "outils_codes": ["entetes", "seo", "inventaire", "liens", "psi", "captures", "synthese"],
     "passagere": False, "poids": 4,
     "explication": "Une dépendance du kit manque ou a été déplacée (mise à jour incomplète, environnement Python absent).",
     "remede": "Lancer ./installer.sh, puis tests/verifier.sh pour contrôler le kit."},
    {"id": "psi_ip", "libelle": "Clé PageSpeed Insights limitée à d'autres adresses IP",
     "motifs": [r"IP_ADDRESS_BLOCKED", r"restriction d'adresse IP"], "passagere": False, "poids": 5,
     "explication": "La clé de l'API Google n'accepte que certaines adresses IP, et celle du poste a changé.",
     "remede": "Ajouter les adresses affichées dans le journal (IPv4, et le préfixe /56 en IPv6) aux restrictions "
               "de la clé dans Google Cloud, ou retirer la restriction par adresse."},
    {"id": "psi_quota", "libelle": "Quota de l'API PageSpeed Insights dépassé",
     "motifs": [r"RESOURCE_EXHAUSTED", r"Quota exceeded", r"rateLimitExceeded", r"RATE_LIMIT_EXCEEDED"],
     "passagere": True, "poids": 4,
     "explication": "Google limite le nombre d'analyses par jour et par minute.",
     "remede": "Reprendre plus tard (le lendemain pour un quota journalier)."},
    {"id": "psi_cle", "libelle": "Clé PageSpeed Insights absente ou refusée",
     "motifs": [r"clé absente", r"API_KEY_INVALID", r"API key not valid", r"PERMISSION_DENIED", r"API_KEY_SERVICE_BLOCKED"],
     "passagere": False, "poids": 4,
     "explication": "La clé de l'API manque dans ~/.config/audit-kit/secrets.env, ou Google la refuse.",
     "remede": "Renseigner PSI_API_KEY (droits 600) et vérifier dans Google Cloud que l'API PageSpeed Insights est activée."},
    {"id": "non_html", "libelle": "Adresse qui n'est pas une page HTML",
     "motifs": [r"NOT_HTML", r"pas au format HTML", r"is not HTML"], "passagere": False, "poids": 5,
     "explication": "Lighthouse ne mesure que des pages HTML : l'adresse renvoie un autre type de contenu (fichier "
                    "Markdown ou texte, comme l'agents.md que Shopify déclare dans un sitemap pour les agents d'IA). "
                    "Une simple reprise échouera de la même façon.",
     "remede": "Si c'est un fichier (.md, .txt…), le retirer du pages.txt de l'outil puis reprendre ; le kit écarte "
               "désormais ces adresses de lui-même. Si c'est une vraie page, son serveur la sert avec un mauvais "
               "type (en-tête Content-Type) : constat à remonter au client."},
    {"id": "psi_chargement", "libelle": "Google n'a pas pu charger la page",
     "motifs": [r"FAILED_DOCUMENT_REQUEST", r"ERRORED_DOCUMENT_REQUEST", r"Lighthouse returned error", r"NO_FCP",
                r"unable to reliably load"],
     "exclure": r"NOT_HTML|pas au format HTML|is not HTML",   # contenu qui n'est pas une page : cause non_html
     "passagere": True, "poids": 2,
     "explication": "Les serveurs de Google n'ont pas obtenu la page : site lent, page en erreur, ou pare-feu qui bloque "
                    "les adresses de Google.",
     "remede": "Ouvrir la page dans un navigateur ; reprendre plus tard ; si cela se répète, vérifier que le pare-feu "
               "du site laisse passer Google."},
    {"id": "reseau_change", "libelle": "Réseau du poste modifié pendant l'audit",
     "motifs": [r"ERR_NETWORK_CHANGED", r"ERR_INTERNET_DISCONNECTED", r"Network is unreachable"],
     "passagere": True, "poids": 4,
     "explication": "La connexion du poste a changé en cours de mesure (Wi-Fi, VPN, réseau Docker créé ou supprimé).",
     "remede": "Reprendre l'audit sans toucher au réseau ni à Docker (docker compose up/down) pendant les mesures."},
    {"id": "dns", "libelle": "Nom de domaine introuvable (DNS)",
     "motifs": [r"ERR_NAME_NOT_RESOLVED", r"Name or service not known", r"Temporary failure in name resolution",
                r"getaddrinfo", r"failed to lookup address", r"Could not resolve host", r"No address associated"],
     "passagere": True, "poids": 3,
     "explication": "Le nom du site ne se résout pas : panne DNS du poste ou du fournisseur d'accès, domaine expiré ou mal configuré.",
     "remede": "Vérifier l'adresse du site et la connexion du poste (dig NOM) ; reprendre ensuite."},
    {"id": "delai", "libelle": "Délai dépassé : site trop lent à répondre",
     "motifs": [r"\btime ?out\b", r"timed out", r"TimeoutError", r"Navigation timeout", r"PROTOCOL_TIMEOUT", r"délai dépassé",
                r"took too long"],
     "exclure": r"commande surveillée|core dump|timeout -k", "passagere": True, "poids": 2,   # message de timeout(1) : arrêt forcé
     "explication": "Le site a mis trop de temps à répondre : serveur surchargé, page très lourde, ou ralentissement "
                    "volontaire de l'hébergeur face aux robots.",
     "remede": "Reprendre plus tard ; si cela se répète sur les mêmes pages, les signaler comme lentes dans l'audit."},
    {"id": "navigateur", "libelle": "Navigateur sans interface en panne",
     "motifs": [r"Failed to launch the browser process", r"SIGABRT", r"No usable sandbox", r"Target closed", r"Session closed",
                r"Browser was not found", r"ECONNREFUSED 127\.0\.0\.1", r"Chrome prematurely exited",
                r"aucune capture produite par", r"Protocol error", r"socket\(\) failed", r"core dump",
                r"waiting for (dynamic )?debugging port", r":FATAL:", r"\b(Abandon|Aborted)\b"],
     "passagere": True, "poids": 3,
     "explication": "Google Chrome ou Chromium n'a pas démarré ou s'est arrêté en cours de mesure (mise à jour du "
                    "navigateur, mémoire, dossier temporaire au chemin trop long).",
     "remede": "Lancer ./installer.sh --verifier puis tests/verifier.sh ; fermer les navigateurs inutiles ; reprendre."},
    {"id": "certificat", "libelle": "Certificat TLS du site invalide",
     "motifs": [r"ERR_CERT", r"certificate verify failed", r"SSL certificate problem", r"certificate has expired",
                r"CERTIFICATE_VERIFY_FAILED"],
     "passagere": False, "poids": 4,
     "explication": "Le certificat HTTPS du site est expiré, auto-signé ou ne correspond pas au nom : les navigateurs refusent la page.",
     "remede": "C'est un constat à remonter au client (voir entetes/certificat.txt) ; auditer l'adresse exacte du certificat."},
    {"id": "disque", "libelle": "Disque plein ou en lecture seule",
     "motifs": [r"No space left on device", r"ENOSPC", r"Read-only file system", r"lecture seulement"],
     # rapports de plantage de Chrome et état de Scrapy : écritures annexes, sans effet sur les résultats
     "exclure": r"crashpad|Crash Reports|scrapy/job_files|check_updates", "passagere": False, "poids": 4,
     "explication": "Le kit n'a pas pu écrire ses résultats.",
     "remede": "Libérer de la place (df -h) ou vérifier les droits du dossier des résultats, puis reprendre."},
    {"id": "memoire", "libelle": "Mémoire insuffisante",
     "motifs": [r"out of memory", r"ENOMEM", r"heap out of memory", r"MemoryError", r"^Killed$"],
     "passagere": True, "poids": 4,
     "explication": "Le système a arrêté un outil faute de mémoire (souvent Unlighthouse avec plusieurs navigateurs).",
     "remede": "Fermer les applications gourmandes et reprendre ; l'allure prudente ou lente utilise moins de navigateurs."},
    {"id": "robots", "libelle": "Exploration interdite par robots.txt",
     "motifs": [r"Forbidden by robots\.txt"], "passagere": False, "poids": 2,
     "explication": "Le fichier robots.txt du site interdit l'exploration des pages concernées.",
     "remede": "Constat à remonter au client si c'est involontaire ; sinon fournir la liste des pages (--pages)."},
    {"id": "site_muet", "libelle": "Le site ne répond pas",
     "motifs": [r"le site ne répond pas", r"aucune page trouvée"], "passagere": True, "poids": 3,
     "explication": "L'accueil du site n'a pas répondu : site en panne, adresse erronée, ou poste bloqué par l'hébergeur.",
     "remede": "Ouvrir le site dans un navigateur ; reprendre une fois qu'il répond."},
    {"id": "interruption", "libelle": "Audit interrompu",
     "motifs": [r"arrêt demandé", r"audit arrêté depuis l'interface"], "codes": [130, 143], "passagere": True, "poids": 5,
     "explication": "L'audit a été arrêté (interface, Ctrl+C ou fermeture du terminal) avant la fin de l'outil.",
     "remede": "Reprendre les parties manquantes."},
]
INCONNUE = {"id": "inconnue", "libelle": "Cause non reconnue", "passagere": True, "poids": 0,
            "explication": "Aucun motif connu dans les journaux : lire les dernières lignes ci-dessous.",
            "remede": "Reprendre une fois ; si l'échec se répète, enquêter dans une nouvelle session Claude Code (demande ci-dessous)."}
LIGNES_MAX = 400          # dernières lignes lues dans chaque journal d'outil
EXTRAITS = 3              # indices cités par cause


def lire(chemin, dernieres=LIGNES_MAX):
    try:
        with open(chemin, encoding="utf-8", errors="replace") as f:
            lignes = f.read().splitlines()
    except OSError:
        return []
    return lignes if dernieres is None else lignes[-dernieres:]


def section_journal(d, outil):
    """Lignes du journal principal consacrées à la dernière exécution de l'outil (entre le dernier
    « === outil » et la section suivante) : une exécution précédente a pu échouer pour une autre cause."""
    sections, dedans = [], False
    for l in lire(d / "journal.txt", dernieres=None):
        m = re.match(r"^\[\d\d:\d\d:\d\d\] === (\S+)$", l)
        if m:
            dedans = m.group(1) == outil
            if dedans:
                sections.append([])
            continue
        if dedans:
            sections[-1].append(l)
    return sections[-1] if sections else []


def depuis_reprise(lignes):
    """Lignes du journal d'un outil après le dernier repère « === reprise » (lib/commun.sh, preparer_sortie)."""
    reperes = [i for i, l in enumerate(lignes) if l.startswith("=== reprise ")]
    return lignes[reperes[-1] + 1:] if reperes else lignes


def sources(d, outil):
    """(nom de la source, lignes) où chercher les indices de la dernière exécution d'un outil."""
    o = d / outil
    try:
        debut = (o / ".debut").read_text(encoding="utf-8").strip()   # écrit par preparer_sortie
    except OSError:
        debut = ""
    yield "journal.txt", section_journal(d, outil)
    for f in sorted(o.glob("*.log")) + sorted(o.glob("journal.txt")) + sorted(o.glob("complements/*/journal.txt"), key=lambda f: f.stat().st_mtime)[-1:]:
        yield str(f.relative_to(d)), depuis_reprise(lire(f))
    for f in sorted(o.glob("*.erreur.txt"))[:20]:
        yield str(f.relative_to(d)), lire(f, 40)
    if outil == "seo":
        yield "seo/scrapy.log", [l for l in lire(o / "scrapy.log", 4000) if re.search(r"ERROR|WARNING|status_count/(429|503)|Retrying", l)]
        try:   # relevé par seo_advertools dans les refus (en-tête Accept-Signature), lors de cette exécution
            r, d0 = o / "resume.json", o / ".debut"
            seo = json.loads(r.read_text(encoding="utf-8")) if not d0.exists() or r.stat().st_mtime >= d0.stat().st_mtime else {}
            if seo.get("signature_robots_refusee"):
                yield "seo/resume.json", ["refus du limiteur de robots du site malgré la signature de robot envoyée (Web Bot Auth)"]
            elif seo.get("signature_robots_demandee"):
                yield "seo/resume.json", ["refus du limiteur de robots du site : il demande une signature de robot (Web Bot Auth)",
                                          *filter(None, [seo.get("signature_robots_etat")])]
        except (OSError, ValueError, AttributeError):
            pass
    refus = []
    for l in lire(d / "refus.tsv", None):
        champs = l.split("\t")
        if champs[1:2] != [outil] or champs[0] < debut:
            continue
        if len(champs) >= 5 and champs[3] == "page" and "429" not in champs[2]:   # le reste du site répondait
            l = f"erreur propre à la page ({champs[2]}) : {champs[4]}"
        refus.append(l)
    yield "refus.tsv", refus


def causes_probables(d, outil, code, manquants=()):
    """Causes du catalogue dont les motifs apparaissent dans les journaux de l'outil, classées par
    indices (lignes distinctes ; un refus consigné ou un code de la page manquante compte davantage)
    pondérés par la priorité de la cause ; trois au plus."""
    trouvees, vues = {}, set()
    for nom, lignes in [("pages manquantes", list(manquants)), *sources(d, outil)]:
        for l in lignes:
            texte = l.strip()
            if not texte:
                continue
            forme = (nom, re.sub(r"\d+", "#", texte))   # même message à d'autres heures ou pour d'autres processus
            repetee = forme in vues
            vues.add(forme)
            for c in CAUSES:
                if outil == "psi" and c["id"] == "blocage":
                    continue   # PageSpeed Insights interroge Google, pas le site : un 429 y est un quota
                if any(re.search(m, texte, I) for m in c["motifs"]) and not (c.get("exclure") and re.search(c["exclure"], texte, I)):
                    t = trouvees.setdefault(c["id"], {"cause": c, "indices": 0, "extraits": []})
                    # refus consigné ou code de la page manquante : indice fort ; message répété : faible
                    t["indices"] += 6 if nom in ("refus.tsv", "pages manquantes") else 0.25 if repetee else 1
                    extrait = f"{nom} : {l.strip()[:220]}"
                    if len(t["extraits"]) < EXTRAITS and extrait not in t["extraits"]:
                        t["extraits"].append(extrait)
    for c in CAUSES:
        if code in c.get("codes", []) and outil in c.get("outils_codes", [outil]):
            t = trouvees.setdefault(c["id"], {"cause": c, "indices": 0, "extraits": []})
            t["indices"] += 10
            t["extraits"].insert(0, f"manifeste.json : {outil} a fini avec le code {code}")
    score = {i: t["indices"] * (1 + t["cause"]["poids"]) for i, t in trouvees.items()}
    for i, t in trouvees.items():
        if t["cause"].get("precise") in score:
            score[i] = max(score[i], score[t["cause"]["precise"]] + 0.01)
    classees = sorted(trouvees.values(), key=lambda t: score[t["cause"]["id"]], reverse=True)[:3]
    if not classees:
        fin = [f"{nom} : {l.strip()[:220]}" for nom, lignes in sources(d, outil) for l in lignes[-5:] if l.strip()][-EXTRAITS * 2:]
        classees = [{"cause": INCONNUE, "indices": 0, "extraits": fin}]
    return [{"id": t["cause"]["id"], "libelle": t["cause"]["libelle"], "explication": t["cause"]["explication"],
             "remede": t["cause"]["remede"], "passagere": t["cause"]["passagere"], "indices": round(t["indices"], 2),
             "extraits": t["extraits"]} for t in classees]


def site_de(d):
    try:
        return (d / "site.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def diagnostic(dossier):
    d = Path(dossier).resolve()
    b = bilan(d)
    outils = []
    for outil in b["a_reprendre"]:
        e = b["outils"][outil]
        causes = causes_probables(d, outil, e["code"], e["manquants"])
        outils.append({"outil": outil, "etat": e["etat"], "resume": e["resume"], "manquants": e["manquants"][:50],
                       "nb_manquants": len(e["manquants"]), "causes": causes,
                       "reprise_utile": causes[0]["passagere"]})
    site = site_de(d)
    reprise = f"bin/tout {shlex.quote(site) if site else 'ADRESSE'} --reprendre --dossier {shlex.quote(str(d))}"
    return {"site": site, "dossier": str(d), "date": datetime.now().strftime("%Y-%m-%dT%H:%M"), "outils": outils,
            "commande_reprise": reprise, "demande_claude": demande_claude(site, d, outils, reprise)}


def demande_claude(site, d, outils, reprise):
    if not outils:
        return ""
    lignes = [f"Dans le dépôt du kit d'audit web ({RACINE}), l'audit de {site or d.parent.name} du {d.name} est resté incomplet :"]
    for o in outils:
        lignes.append(f"- {o['outil']} : {'incomplet' if o['etat'] == 'incomplet' else 'en échec'}, {o['resume']} ; "
                      f"cause probable : {o['causes'][0]['libelle'].lower()}.")
    lignes += [
        f"Le diagnostic est dans {d}/diagnostic.md, avec les indices relevés ; les journaux sont dans {d}/journal.txt "
        "et dans les sous-dossiers des outils.",
        "Trouve la cause réelle à partir des journaux. Si le défaut vient du kit, corrige-le sur une branche et vérifie "
        "avec tests/verifier.sh ; sinon, dis-moi ce que je dois régler.",
        f"Ensuite, relance seulement les parties manquantes : {reprise}",
        "Attention : n'envoie pas de requêtes répétées au site pendant l'enquête, son hébergeur peut bloquer le poste.",
    ]
    return "\n".join(lignes)


def markdown(diag):
    t = [f"# Diagnostic de l'audit de {diag['site'] or 'site inconnu'}", "",
         f"Dossier : `{diag['dossier']}`  ", f"Établi le {diag['date'].replace('T', ' à ')}.", "",
         "Document de travail : il ne figure pas dans la synthèse remise au client.", "",
         "## Bilan", "", "| Outil | État | Détail | Cause probable |", "|---|---|---|---|"]
    for o in diag["outils"]:
        t.append(f"| {o['outil']} | {'incomplet' if o['etat'] == 'incomplet' else 'échec'} | {o['resume']} | {o['causes'][0]['libelle']} |")
    for o in diag["outils"]:
        t += ["", f"## {o['outil']} : {o['resume']}", ""]
        for i, c in enumerate(o["causes"], 1):
            t += [f"### {i}. {c['libelle']}", "", c["explication"], "", f"**Que faire :** {c['remede']}", ""]
            if c["extraits"]:
                t += ["Indices :", "", "```text", *c["extraits"], "```", ""]
        if o["manquants"]:
            t += ["Ce qui manque" + (f" ({o['nb_manquants']}, 50 premiers)" if o["nb_manquants"] > 50 else "") + " :", "",
                  *[f"- {m}" for m in o["manquants"]], ""]
    t += ["## Reprendre seulement ce qui manque", "", "```bash", diag["commande_reprise"], "```", "",
          "Ou, dans l'interface graphique : bouton « Reprendre ce qui manque » sur la carte de l'audit.", "",
          "## Demande à coller dans une nouvelle session Claude Code", "", "```text", diag["demande_claude"], "```", ""]
    return "\n".join(t)


def ecrire(dossier):
    d = Path(dossier)
    diag = diagnostic(d)
    if not diag["outils"]:
        for nom in ("diagnostic.json", "diagnostic.md"):
            (d / nom).unlink(missing_ok=True)
        return 0
    (d / "diagnostic.json").write_text(json.dumps(diag, ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "diagnostic.md").write_text(markdown(diag), encoding="utf-8")
    for o in diag["outils"]:
        print(f"diagnostic : {o['outil']} ({o['resume']}) : cause probable : {o['causes'][0]['libelle']}")
    print(f"diagnostic détaillé et demande pour une session Claude Code : {d / 'diagnostic.md'}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "ecrire":
        sys.exit(ecrire(sys.argv[2]))
    if len(sys.argv) == 3 and sys.argv[1] == "reprenables":
        print("\n".join(o["outil"] for o in diagnostic(sys.argv[2])["outils"] if o["reprise_utile"]))
        sys.exit(0)
    if len(sys.argv) == 3 and sys.argv[1] == "blocage":
        print("\n".join(o["outil"] for o in diagnostic(sys.argv[2])["outils"] if o["causes"][0]["id"] == "blocage"))
        sys.exit(0)
    print(__doc__, file=sys.stderr)
    sys.exit(2)
