# SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
# Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
# SPDX-License-Identifier: EUPL-1.2
"""Middleware Scrapy de l'exploration SEO (lib/seo_advertools.py) : respecter Retry-After.

Un serveur qui limite les robots répond 429 (ou 503) avec l'en-tête Retry-After : « revenez dans N
secondes ». Scrapy seul n'en tient pas compte : il réessaie la page trois fois au délai normal, puis
passe aux suivantes au même rythme, si bien que le blocage ne se lève jamais (Shopify : 741 refus
pour 20 pages servies en 46 minutes, le 12/12/2026). Ici, au premier refus, toute l'exploration
s'arrête le temps demandé, puis la page refusée est redemandée. Si le serveur refuse encore juste
après une attente complète, l'attente suivante double (plafond KIT_ATTENTE_MAX).

Une page refusée KIT_REFUS_MAX fois (page bloquée à part) est laissée de côté, à reprendre, et
l'exploration continue. Elle s'arrête (renoncement) après plus de KIT_REFUS_MAX refus d'affilée malgré les
attentes, portant sur au moins deux pages, la dernière refusée encore après une attente (blocage durable
du site : une seule page redemandée en boucle ne suffit pas, le 13/12/2026 elle arrêtait toute
l'exploration et la passe sitemap ; un refus isolé de la page suivante non plus), ou quand le total
des attentes atteint KIT_ATTENTE_TOTALE secondes : les
requêtes encore en file sont abandonnées sans partir, et les passes suivantes (autres processus Scrapy,
même dossier) n'envoient rien, grâce à la marque KIT_MARQUE_RENONCE. Continuer au rythme normal ne
ferait qu'accumuler les refus d'un serveur qui bloque. Les pages non obtenues restent « à reprendre ».

Un 429 qui redemande une signature de robot (en-tête Accept-Signature … web-bot-auth) à une requête qui en portait
une (lib/signature.py) dit que le site ne la reconnaît pas (« If your crawler is receiving rate-limiting errors, then
your signature isn't valid », aide de Shopify) : insister ne servirait qu'à accumuler les refus. Une page est alors
laissée de côté après REFUS_SIGNEE attentes, et l'exploration s'arrête dès qu'une autre est refusée ensuite. Un 503, un
429 ordinaire, ou des refus moins nombreux qu'un pour vingt pages obtenues avec la signature (passes précédentes
comprises : KIT_SIGNEES), ont une cause passagère : ils suivent les attentes habituelles.

Un 503 sans Retry-After est une page en erreur : il suit le chemin ordinaire (RetryMiddleware). Le 429
est retiré de RETRY_HTTP_CODES par seo_advertools : ce middleware s'en charge seul, sans renvoi en
rafale une fois qu'il a renoncé ; un 503 avec Retry-After auquel il renonce n'est pas non plus renvoyé
par RetryMiddleware (dont_retry).
"""
import logging
import os
import time

from scrapy.exceptions import IgnoreRequest

from kit import attente_demandee
from signature import non_reconnue

logger = logging.getLogger(__name__)
REFUS_SIGNEE = 2   # attentes accordées à une page quand le site ne reconnaît pas la signature de robot


class AttenteRetryAfter:
    def __init__(self, stats, refus_max=6, attente_max=600.0, attente_totale=10800.0, attente_defaut=60.0, crawler=None,
                 marque=None, signees=0):
        self.stats = stats
        self.crawler = crawler
        self.refus_max = max(int(refus_max), 1)
        self.attente_max = float(attente_max)
        self.attente_totale = float(attente_totale)
        self.attente_defaut = float(attente_defaut)
        self.reprise_a = 0.0       # heure (monotone) avant laquelle aucune requête ne part
        self.successifs = 0        # refus d'affilée de requêtes parties après la dernière attente
        self.serie = set()         # pages refusées pendant cette série de refus
        self.signees = signees     # réponses obtenues par des requêtes signées, ni 429 ni 503
        self.cumul = 0.0           # secondes d'attente demandées en tout
        self.marque = marque      # fichier posé au renoncement, lu par les passes suivantes
        self.renonce = bool(marque) and os.path.exists(marque)

    @classmethod
    def from_crawler(cls, crawler):
        s = crawler.settings
        return cls(crawler.stats, s.getint("KIT_REFUS_MAX", 6), s.getfloat("KIT_ATTENTE_MAX", 600),
                   s.getfloat("KIT_ATTENTE_TOTALE", 10800), s.getfloat("KIT_ATTENTE_DEFAUT", 60), crawler,
                   s.get("KIT_MARQUE_RENONCE") or None, s.getint("KIT_SIGNEES", 0))

    def retenir_files(self):
        """Requêtes déjà passées par process_request et en file dans le téléchargeur (une par slot avec un
        délai entre requêtes, davantage aux allures rapides) : leur départ est repoussé à la fin de
        l'attente, en avançant la date du dernier envoi du slot (Slot.lastseen, horloge de Scrapy) à
        cette fin. Scrapy ajoute ensuite le délai entre requêtes : rien n'est retranché d'avance, car
        ce délai est tiré au hasard à chaque calcul (RANDOMIZE_DOWNLOAD_DELAY) et AutoThrottle peut
        le réduire entre-temps ; une requête partait sinon avant la fin de l'attente (CI, 13/12/2026)."""
        try:
            slots = list(self.crawler.engine.downloader.slots.values())
        except AttributeError:
            return
        for slot in slots:
            vu = getattr(slot, "lastseen", 0)
            if not vu:
                continue
            # Scrapy 2.19 date lastseen par time.monotonic() ; une version antérieure, par time.time()
            horloge = time.monotonic if abs(vu - time.monotonic()) < abs(vu - time.time()) else time.time
            reste = self.reprise_a - time.monotonic()
            slot.lastseen = max(vu, horloge() + reste)

    @staticmethod
    def abandon(request, response):
        """Refus laissé tel quel (page à reprendre) : sans renvoi immédiat par RetryMiddleware, qui
        réessaierait un 503 en rafale (RETRY_HTTP_CODES), contre la demande d'attente du serveur."""
        request.meta["dont_retry"] = True
        return response

    async def process_request(self, request, spider=None):
        if self.renonce:   # exploration arrêtée : la requête ne part pas
            self.stats.inc_value("kit/abandonnees")
            raise IgnoreRequest("exploration arrêtée : refus persistants")
        # attente en cours : la requête part à sa fin (prolongée si un refus survient entre-temps)
        while (reste := self.reprise_a - time.monotonic()) > 0:
            from scrapy.utils.defer import maybe_deferred_to_future
            from twisted.internet import reactor   # celui que Scrapy a installé (import tardif)
            from twisted.internet.task import deferLater
            await maybe_deferred_to_future(deferLater(reactor, reste))
            if self.renonce:
                self.stats.inc_value("kit/abandonnees")
                raise IgnoreRequest("exploration arrêtée : refus persistants")
        request.meta["kit_envoi"] = time.monotonic()
        return None

    def process_response(self, request, response, spider=None):
        envoi = request.meta.get("kit_envoi", 0)
        signee = bool(request.meta.get("kit_signee"))
        if response.status not in (429, 503):
            self.signees += signee
            # le serveur répond (même par une erreur) à une requête partie après la dernière attente : il
            # ne refuse plus (une réponse à une requête partie avant ne dit rien de l'attente)
            if envoi >= self.reprise_a:
                self.successifs = 0
                self.serie.clear()
            return response
        valeur = response.headers.get(b"Retry-After")
        demandee = attente_demandee({"Retry-After": valeur.decode("latin-1") if valeur else ""}, maxi=int(self.attente_max))
        if response.status == 503 and not demandee:
            return response
        if self.renonce:
            return self.abandon(request, response)
        # requête partie avant la fin de la dernière attente (déjà en route au premier refus) : pas
        # un nouveau refus, seulement à redemander une fois l'attente finie
        en_route = envoi < self.reprise_a
        tentatives = request.meta.get("kit_attentes", 0)
        if not en_route:
            self.successifs += 1
            self.serie.add(request.url)
            redemandee = b"web-bot-auth" in b",".join(response.headers.getlist(b"Accept-Signature")).lower()
            # refus d'affilée, et non pages refusées : c'est la même page qui est redemandée après chaque attente
            malgre_signature = signee and response.status == 429 and redemandee
            mal_signee = malgre_signature and non_reconnue(self.signees, self.successifs)
            refus_max = min(self.refus_max, REFUS_SIGNEE) if mal_signee else self.refus_max
            if ((self.successifs > refus_max and len(self.serie) > 1 and (tentatives >= 1 or mal_signee))
                    or self.cumul >= self.attente_totale):
                self.renonce = True
                logger.warning("refus persistants (code %s, %d d'affilée, %d s d'attente en tout) : exploration "
                               "arrêtée, pages non obtenues à reprendre", response.status, self.successifs, self.cumul)
                self.stats.set_value("kit/renonce", True)
                if self.marque:   # « signature » : arrêt dû à des refus d'affilée, le dernier malgré la signature envoyée
                    with open(self.marque, "w", encoding="utf-8") as f:
                        f.write(f"{response.status} {request.url}\n" + "signature\n" * (malgre_signature and self.successifs > refus_max))
                return self.abandon(request, response)
            if tentatives >= refus_max:
                logger.warning("page toujours refusée après %d attentes (code %s) : %s", tentatives, response.status, request.url)
                return self.abandon(request, response)
            attente = min((demandee or self.attente_defaut) * 2 ** (self.successifs - 1), self.attente_max)
            attente = min(attente, max(self.attente_totale - self.cumul, 1))
            self.reprise_a = time.monotonic() + attente
            self.retenir_files()
            self.cumul += attente
            self.stats.inc_value("kit/attentes")
            self.stats.inc_value("kit/attente_s", int(attente))
            logger.info("code %s (Retry-After : %s) : exploration suspendue %d s, puis %s redemandée",
                        response.status, valeur.decode("latin-1") if valeur else "absent", attente, request.url)
        nouvelle = request.copy()
        nouvelle.meta["kit_attentes"] = tentatives + (0 if en_route else 1)   # en route : pas une tentative
        nouvelle.dont_filter = True
        return nouvelle
