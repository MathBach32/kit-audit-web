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

L'exploration renonce à attendre (les pages encore refusées restent « à reprendre », comme avant) :
- après KIT_REFUS_MAX refus d'affilée malgré les attentes (blocage durable) ;
- pour une page refusée KIT_REFUS_MAX fois alors que les autres passent (page bloquée à part) ;
- quand le total des attentes atteint KIT_ATTENTE_TOTALE secondes.

Un 503 sans Retry-After est une page en erreur : il suit le chemin ordinaire (RetryMiddleware). Le 429
est retiré de RETRY_HTTP_CODES par seo_advertools : ce middleware s'en charge seul, sans renvoi en
rafale une fois qu'il a renoncé.
"""
import logging
import time

from kit import attente_demandee

logger = logging.getLogger(__name__)


class AttenteRetryAfter:
    def __init__(self, stats, refus_max=6, attente_max=600.0, attente_totale=10800.0, attente_defaut=60.0):
        self.stats = stats
        self.refus_max = max(int(refus_max), 1)
        self.attente_max = float(attente_max)
        self.attente_totale = float(attente_totale)
        self.attente_defaut = float(attente_defaut)
        self.reprise_a = 0.0       # heure (monotone) avant laquelle aucune requête ne part
        self.successifs = 0        # refus d'affilée de requêtes parties après la dernière attente
        self.cumul = 0.0           # secondes d'attente demandées en tout
        self.renonce = False

    @classmethod
    def from_crawler(cls, crawler):
        s = crawler.settings
        return cls(crawler.stats, s.getint("KIT_REFUS_MAX", 6), s.getfloat("KIT_ATTENTE_MAX", 600),
                   s.getfloat("KIT_ATTENTE_TOTALE", 10800), s.getfloat("KIT_ATTENTE_DEFAUT", 60))

    async def process_request(self, request, spider=None):
        # attente en cours : la requête part à sa fin (prolongée si un refus survient entre-temps)
        while (reste := self.reprise_a - time.monotonic()) > 0:
            from scrapy.utils.defer import maybe_deferred_to_future
            from twisted.internet import reactor   # celui que Scrapy a installé (import tardif)
            from twisted.internet.task import deferLater
            await maybe_deferred_to_future(deferLater(reactor, reste))
        request.meta["kit_envoi"] = time.monotonic()
        return None

    def process_response(self, request, response, spider=None):
        if response.status not in (429, 503):
            self.successifs = 0   # le serveur répond (même par une erreur) : il ne refuse plus
            return response
        valeur = response.headers.get(b"Retry-After")
        demandee = attente_demandee({"Retry-After": valeur.decode("latin-1") if valeur else ""}, maxi=int(self.attente_max))
        if response.status == 503 and not demandee:
            return response
        if self.renonce:
            return response
        # requête partie avant la fin de la dernière attente (déjà en route au premier refus) : pas
        # un nouveau refus, seulement à redemander une fois l'attente finie
        en_route = request.meta.get("kit_envoi", 0) < self.reprise_a
        if not en_route:
            self.successifs += 1
        tentatives = request.meta.get("kit_attentes", 0)
        if self.successifs > self.refus_max or self.cumul >= self.attente_totale:
            self.renonce = True
            logger.warning("refus persistants (code %s, %d d'affilée, %d s d'attente en tout) : l'exploration "
                           "n'attend plus, pages refusées à reprendre", response.status, self.successifs, self.cumul)
            self.stats.set_value("kit/renonce", True)
            return response
        if tentatives >= self.refus_max:
            logger.warning("page toujours refusée après %d attentes (code %s) : %s", tentatives, response.status, request.url)
            return response
        if not en_route:
            attente = min((demandee or self.attente_defaut) * 2 ** (self.successifs - 1), self.attente_max)
            attente = min(attente, max(self.attente_totale - self.cumul, 1))
            self.reprise_a = time.monotonic() + attente
            self.cumul += attente
            self.stats.inc_value("kit/attentes")
            self.stats.inc_value("kit/attente_s", int(attente))
            logger.info("code %s (Retry-After : %s) : exploration suspendue %d s, puis %s redemandée",
                        response.status, valeur.decode("latin-1") if valeur else "absent", attente, request.url)
        nouvelle = request.copy()
        nouvelle.meta["kit_attentes"] = tentatives + 1
        nouvelle.dont_filter = True
        return nouvelle
