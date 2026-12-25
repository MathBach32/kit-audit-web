# Kit d'audit web libre

Une commande par audit, l'adresse du site en paramètre, les résultats rangés par site et par date,
et une synthèse PDF produite automatiquement. Les outils sont libres, à deux exceptions près : le
navigateur Google Chrome (s'il est préféré à Chromium) et le service PageSpeed Insights de Google
(facultatif). Les versions sont figées pour que deux audits soient comparables.

Origine : scripts écrits pour un audit réel de site (octobre 2026), puis généralisés.

## Installation

```bash
./installer.sh              # dépendances Node, Python et lychee (sans sudo) + vérification des prérequis
./installer.sh --verifier   # contrôle seulement
```

Dans une session graphique, l'installation ajoute aussi l'entrée **« Kit d'audit web »** au menu
des applications (catégorie Programmation sous Linux Mint) : c'est le point de départ d'un audit,
voir [Interface graphique](#interface-graphique).

Prérequis du système : Google Chrome ou Chromium (voir [Navigateur](#navigateur)), Node ≥ 22.19,
Python 3 avec `venv`, `curl`, `dig`, `openssl`. Facultatif : `docker buildx` (pour construire
l'image SEOnaut).

Node est celui du `PATH` s'il est assez récent, sinon une version installée par **nvm** (`NVM_DIR`,
sinon `~/.nvm`), la plus récente de la version de `.nvmrc` d'abord (`lib/kit.py`). nvm ne se charge
que dans un terminal : c'est ainsi que le kit lancé depuis le menu des applications, ou par cron,
trouve son Node. `./installer.sh` affiche le Node retenu. Avec un autre gestionnaire de versions
(fnm, Volta…), rendre `node` accessible hors d'un terminal, par exemple par le `PATH` de
`~/.profile`.

La clé PageSpeed Insights se range **hors du dépôt**, dans `~/.config/audit-kit/secrets.env`
(droits 600) : `PSI_API_KEY=…`. Elle est lue sans exécuter le fichier, et transmise dans un en-tête
HTTP : elle n'apparaît ni dans les URL, ni dans la liste des processus, ni dans les journaux. Les
signatures de robot reçues des propriétaires de sites (`bin/signature`, voir [Blocages, reprise et
diagnostic](#blocages-reprise-et-diagnostic)) sont à côté, dans `signatures.json` (droits 600).

## Navigateur

Le kit fonctionne avec **Google Chrome ou Chromium**, au choix. Ce sont deux logiciels distincts :
Chrome est construit par Google à partir de Chromium, mais n'installe pas de commande `chromium`.
L'un ou l'autre suffit.

Le navigateur est détecté automatiquement (`lib/kit.py`), dans cet ordre : `google-chrome-stable`,
`google-chrome`, `chromium`, `/snap/bin/chromium`, `chromium-browser`, `/usr/lib/chromium/chromium`,
`/opt/google/chrome/chrome`. Un candidat n'est retenu que s'il répond à `--version` par une version
de Chrome ou de Chromium : sur Ubuntu, `chromium-browser` peut n'être qu'un script qui propose
d'installer le snap, ou qui renvoie vers lui. `./installer.sh` affiche le navigateur retenu, et
`manifeste.json` (clé « Navigateur ») celui de chaque audit ; le Chromium du snap s'y signale par sa
version (« Chromium … snap »).

Pour en imposer un : `CHROME_PATH=/chemin/du/navigateur bin/tout exemple.fr`. Le chemin imposé est
utilisé tel quel : s'il n'est pas exécutable, ou s'il ne répond pas à `--version` comme Google Chrome
ou Chromium, les commandes s'arrêtent au lieu de se rabattre sur un autre navigateur. Pour un autre
navigateur de la famille Chromium (Brave, Microsoft Edge…), non testé avec le kit, ajouter
`KIT_NAVIGATEUR_LIBRE=1` : le chemin imposé est alors accepté sans contrôle de version.

Chromium en **snap** (Ubuntu) est confiné : il ne voit ni les dossiers cachés de `$HOME`, ni le
`/tmp` de l'hôte. Les captures et le PDF de synthèse, écrits par le navigateur lui-même, doivent donc
rester sous `$HOME`, hors dossier caché : c'est le cas par défaut quand le kit y est installé. Ne pas
diriger `KIT_AUDIT_RESULTATS` ni `--dossier` vers `/tmp`.

## Interface graphique

Depuis le menu des applications : entrée **« Kit d'audit web »**. Sinon, en ligne de commande :

```bash
bin/interface                     # ouvre l'interface dans une fenêtre du navigateur du kit
bin/interface --sans-navigateur   # affiche seulement l'adresse, à ouvrir soi-même
outils/lanceur.sh                 # ajoute (ou remet à jour) l'entrée du menu ; --retirer pour l'enlever
outils/lanceur.sh --allure prudente   # entrée du menu dont les audits partent à l'allure prudente
```

L'entrée du menu (`~/.local/share/applications/kit-audit-web.desktop`, norme freedesktop, donc aussi
GNOME, KDE…) lance `bin/interface --lanceur`. L'interface s'arrête alors quand on ferme sa dernière
fenêtre ; si un audit tourne, elle attend sa fin et la signale par une notification. Ses messages
vont dans `~/.cache/kit-audit-web/interface.log`, et une notification avertit si elle s'arrête sur une
erreur. L'entrée contient le chemin du kit : après un déplacement du kit, relancer
`outils/lanceur.sh` (ou `./installer.sh`).

Allure par défaut : `bin/interface --allure prudente` (ou `lente`) fait partir à cette allure les
audits des sites qui n'ont pas encore d'allure retenue ; le formulaire l'annonce (« Automatique
(celle retenue pour le site, sinon prudente) »). L'allure retenue pour un site prime toujours : un
site ralenti après un blocage n'est jamais audité plus vite. Pour l'entrée du menu, passer par
`outils/lanceur.sh --allure prudente`, que `./installer.sh` conserve ; ne pas modifier la commande
dans l'éditeur de menu, qui ajoute des clés traduites refusées par la norme.

Une seule interface tourne par compte : lancée de nouveau, depuis le menu ou un terminal, elle ouvre
une fenêtre de plus dans celle qui tourne déjà (`--sans-navigateur` démarre au contraire une
interface indépendante).

Une page locale pour lancer un audit (adresse, outils à cocher, nombre maximal de pages, domaines
voisins), suivre son avancement en direct (état et durée de chaque outil, journal), l'arrêter,
parcourir les audits passés (voyants de la synthèse, outils réussis ou en échec), ouvrir les
synthèses HTML et PDF, regénérer une synthèse, ouvrir le dossier d'un audit et vérifier l'installation
(navigateur, versions, clé PSI, `./installer.sh --verifier`). Elle fonctionne hors ligne, en clair
ou en sombre selon le réglage du poste, et sur un écran de téléphone.

Le serveur (`lib/interface.py`, Python sans dépendance) écoute sur une adresse de bouclage tirée au
hasard à chaque lancement (`127.x.y.z`, repli sur `127.0.0.1` si le système ne la permet pas),
port 8710 ou le suivant libre (`--port N` pour en choisir un autre). La fenêtre s'ouvre avec
`$CHROME_PATH --app` dans un profil dédié (`~/.cache/kit-audit-web/interface`), sinon avec
`xdg-open`. Lancée d'un terminal, `Ctrl+C`, `kill` ou la fermeture du terminal arrêtent l'interface,
et l'audit en cours s'il y en a un. La liste des outils vient de `bin/tout --liste-outils` ; les voyants, de
`synthese/voyants.json`, écrit par la synthèse.

Un seul audit à la fois par dossier d'audit, qu'il soit lancé depuis l'interface ou en ligne de
commande : `bin/tout` et `bin/synthese` prennent un verrou (`flock` sur `<dossier>/.verrou`), et
l'interface affiche « En cours hors de l'interface » sur la carte d'un audit lancé dans un
terminal. Le statut final tient compte des outils : « Terminé avec N échec(s) », ou « Échec :
synthèse non produite ». Une synthèse n'est remplacée que si le nouveau PDF a été produit.

Sécurité : l'adresse affichée contient un jeton propre à la session, échangé à l'ouverture contre
un cookie de session `HttpOnly` `SameSite=Strict` (valeur distincte). Comme un cookie ne tient pas
compte du port, l'adresse de bouclage dédiée l'empêche de partir vers les autres services de
`127.0.0.1` ou de `localhost`. Est refusée toute requête sans ce cookie, avec un en-tête `Host`
inattendu (contre le *DNS rebinding*), venue d'une autre page (`Origin`, `Sec-Fetch-Site`) ou,
pour une modification, sans l'en-tête `X-Jeton` (troisième valeur, écrite dans la page) et un
corps JSON. Les commandes sont lancées sans shell, avec des arguments validés ; seuls les fichiers
du dossier des résultats sont servis, sans exécuter de script. Ne pas partager l'adresse affichée :
elle donne accès à l'interface jusqu'à son arrêt.

## Utilisation

```bash
bin/tout https://exemple.fr/                       # audit complet + synthèse
bin/tout exemple.fr --sans psi,unlighthouse        # en sautant des étapes
bin/tout exemple.fr --allure lente                 # site qui bloque les robots trop rapides
bin/tout exemple.fr --reprendre                    # dernier audit du site : refaire seulement ce qui manque
bin/liens exemple.fr --max 200                     # une seule commande
bin/signature exemple.fr                           # boutique Shopify : coller la signature de robot reçue du propriétaire
bin/synthese exemple.fr                            # refaire la synthèse du jour (l'ancienne reste si elle échoue)
```

Chaque commande affiche son mode d'emploi avec `--help`. Options communes : `--dossier` (dossier
d'audit imposé), et selon les commandes `--pages FICHIER` (liste d'URL), `--max N` et `--reprendre`.
`bin/tout` finit en code 0 si tout est complet, 1 si un outil est incomplet ou en échec.

| Commande | Outil | Ce qu'elle produit |
|---|---|---|
| `entetes` | Python, openssl, dig, RDAP | en-têtes de sécurité, redirections, certificat, DNS (SPF, DMARC, DNSSEC, CAA), domaine |
| `seo` | advertools 0.18 | exploration du site (liens, redirections, pages du sitemap qu'aucun lien n'atteint), une quarantaine de contrôles SEO et le balisage sémantique de chaque page |
| `inventaire` | Python | contenus (API WordPress si disponible), métadonnées, liens, poids des images telles que les pages les demandent, vidéos YouTube |
| `liens` | lychee 0.24.2 | liens cassés ; les services anti-robots et les adresses d'envoi de formulaire sont listés à part, « à vérifier dans un navigateur » |
| `accessibilite` | pa11y-ci 5.0.0 + axe | problèmes WCAG 2.1 AA par page et par règle |
| `lighthouse` | Lighthouse 13.5.0 | mesures locales, mobile et ordinateur, sur 6 pages types |
| `psi` | API PageSpeed Insights | mêmes mesures chez Google, plus les données de vrais visiteurs (CrUX) si elles existent |
| `unlighthouse` | Unlighthouse 0.19.1 | Lighthouse sur toutes les pages, rapport consultable |
| `captures` | navigateur sans interface | captures ordinateur (1366 px) et mobile (390 px) des pages types |
| `synthese` | Python + navigateur | `synthese/synthese.html` et `synthese.pdf`, dont le balisage page par page et l'ergonomie sur téléphone |
| `signature` | Python | rien dans l'audit : garde sur le poste la signature de robot d'un site, que `entetes`, `seo`, `inventaire` et `liens` joignent à leurs requêtes |

Les pages types sont l'accueil, les quatre pages les moins profondes du sitemap et une page
profonde (un article, en général). Les commandes qui parcourent tout le site réutilisent la liste
des pages HTML trouvée par `seo` (`urls_html.txt` : l'accueil d'abord, puis par profondeur, les
pages orphelines à la fin), sinon le sitemap.

## Blocages, reprise et diagnostic

Certains hébergeurs bloquent un temps le poste qui envoie trop de requêtes (o2switch « Tiger
Protect » : page « HTTP 429 Ralentissez », puis négociation TLS refusée ; ailleurs 503, écran
interstitiel, redirections sans fin). Trois mécanismes évitent qu'un audit reste incomplet.

**Allure.** Toutes les requêtes vers le site suivent une allure (`lib/kit.py`, `ALLURES`) :

| | normale | prudente | lente |
|---|---|---|---|
| Exploration SEO (requêtes simultanées, délai) | 4, 0,25 s | 2, 1 s | 1, 3 s |
| Inventaire (requêtes simultanées, pause) | 4, — | 2, 0,5 s | 1, 2 s |
| Liens, lychee (par hôte) | 2, 250 ms | 1, 500 ms | 1, 1 s |
| Accessibilité (pages par lot de pa11y) | toutes | 20 | 5 |
| Unlighthouse (navigateurs simultanés) | 4 | 2 | 1 |
| Pause entre deux pages (Lighthouse, captures, lots) | — | 5 s | 15 s |
| Pause entre deux outils | — | 30 s | 2 min |

L'allure se choisit avec `--allure` (ou dans l'interface) ; sans choix, c'est celle retenue pour le
site, sinon l'allure par défaut (`KIT_ALLURE_DEFAUT`, réglée par `bin/interface --allure`), sinon la
normale. Une allure choisie devient celle retenue pour le site : `--allure normale`
y ramène un site ralenti (l'audit ralentira encore de lui-même au premier refus). Avant chaque page
mesurée par le navigateur, le kit vérifie qu'elle répond normalement (`attendre_acces`,
`lib/commun.sh`). Si le site entier refuse (l'accueil aussi), l'audit passe à l'allure suivante, la
retient pour les prochains audits du site dans `resultats/<domaine>/allure.txt` (allure, date,
raison), puis attend que le blocage cesse (1, 2, 4 puis 8 minutes, `KIT_PAUSES_ACCES`, ou davantage
si le serveur le demande par `Retry-After`). Si une page seule est en erreur alors que l'accueil
répond (maintenance, page trop lente), le kit ne ralentit pas (sauf pour un 429, qui demande de
ralentir) et n'attend qu'une fois. L'exploration SEO ralentit de même si des pages lui ont été
refusées en 429. Dans tous les cas, une page refusée est sautée, jamais mesurée telle quelle : elle
reste « à reprendre ». À l'allure lente, un audit complet dure nettement plus longtemps : compter
plusieurs heures pour un site d'une centaine de pages.

**Signature de robot.** Certaines plateformes limitent les robots inconnus à n'importe quelle
allure : Shopify leur répond 429 en demandant une signature (*Web Bot Auth*, en-tête
`Accept-Signature`), ou leur sert une page de vérification à la place de la vraie (403). Le
propriétaire de la boutique peut en créer une pour l'audit (Boutique en ligne > Préférences >
*Crawler access*) : trois valeurs, `Signature-Input`, `Signature` et `Signature-Agent`, valables de
15 à 90 jours pour un seul nom d'hôte (`exemple.fr` et `www.exemple.fr` en demandent deux). Lancer `bin/signature exemple.fr` et coller le message reçu, en
entier : la commande y trouve les trois valeurs et refuse une signature incomplète ou expirée ; pour
Shopify, elle en contrôle aussi l'authenticité avec la clé publique de la plateforme, sans rien
demander au site, et dit si elle n'a pas pu le faire. Le relevé des en-têtes, l'exploration, l'inventaire
et la vérification des liens la joignent ensuite à leurs requêtes vers cet hôte, et le journal de l'audit
le dit, ou dit pourquoi elle ne part pas (expirée, créée pour un autre nom). Si le site en redemande une malgré celle
envoyée, il ne la reconnaît sans doute pas : l'exploration renonce après deux attentes et le diagnostic
le signale. De rares refus parmi beaucoup de pages obtenues ne suffisent pas à le conclure. Les valeurs
ne paraissent ni à l'écran, ni dans les résultats, ni dans les journaux, ni dans la liste des processus.
`bin/signature --liste` donne les dates de fin, `--supprimer` oublie une signature.

**Bilan et reprise.** En fin d'audit, `lib/bilan.py` juge chaque outil sur ses résultats et non sur
son seul code de retour : *réussi*, *incomplet* (des pages ou des mesures manquent, listées) ou
*en échec* (`bilan.json`, et `etat` de chaque outil dans `manifeste.json`). Pour les liens, une page
dont au moins trois liens internes distincts ont reçu un 429 ou un 503 compte comme non vérifiée :
c'est le signe d'un blocage par le pare-feu, pas de liens cassés (une ressource isolée qui refuse
toujours les robots reste seulement « à vérifier »). Les outils restés incomplets pour une cause
passagère sont repris une fois, après une pause (`KIT_PAUSE_REPRISE`, 60 s), à l'allure suivante si
l'un d'eux a été bloqué par l'hébergeur ; `--sans-reprise` l'évite. Plus tard, `bin/tout URL
--reprendre` (ou le bouton « Reprendre ce qui manque » de l'interface) reprend le dernier audit du
site, ou celui de `--dossier`, avec le `--max` et les `--voisins` de l'audit d'origine : seuls les
outils incomplets ou en échec sont relancés, et ceux qui le savent (liens, accessibilité,
Lighthouse, PageSpeed Insights, Unlighthouse, captures) ne refont que ce qui leur manque ; l'exploration
SEO et l'inventaire, eux, sont refaits en entier. Si l'exploration SEO reprise trouve des pages
jusque-là refusées, les outils qui parcourent tout le site les traitent aussi, dans la limite de
`--max`. Les pages ajoutées par une reprise d'Unlighthouse figurent dans ses résumés et dans la
synthèse, pas dans son rapport consultable. `bin/tout` finit en code 1 si l'un des outils qu'il a
lancés reste incomplet ; ceux d'une exécution précédente, non relancés, sont seulement rappelés.

**Diagnostic.** S'il manque encore quelque chose, `lib/diagnostic.py` rapproche les journaux de la
dernière exécution de chaque outil d'un catalogue de causes connues (blocage par l'hébergeur, pages
en erreur alors que le site répond, Node introuvable, dépendance absente, clé PageSpeed Insights
limitée en adresse IP ou à court de quota, navigateur en panne, réseau modifié, DNS, délai dépassé,
certificat, disque, mémoire, robots.txt, interruption) et écrit
`diagnostic.md` : causes classées par indices, extraits des journaux, que faire, commande de
reprise, et une demande prête à coller dans une nouvelle session Claude Code pour enquêter et
corriger. L'interface l'affiche sur la carte de l'audit (« Causes probables et que faire », bouton
« Copier la demande pour Claude Code »). Ce document de travail ne figure pas dans la synthèse
remise au client, qui signale seulement les relevés incomplets.

`tests/reprise.sh` le vérifie avec le site témoin, qui répond 429 ou 503 sur commande : blocage qui
se lève (reprise automatique), page bloquée (sautée, diagnostic, allure retenue), page seule en
maintenance (sans ralentir), site entièrement bloqué, puis reprise qui ne refait que ce qui manque
(avec le `--max` d'origine), et débit de l'allure prudente. `tests/signature.sh` fait de même pour la
signature de robot : valable, refusée, expirée, créée pour un autre nom d'hôte, sans que ses valeurs
paraissent nulle part.

## Exploration et contrôles SEO

`bin/seo` explore le site depuis l'accueil en suivant les liens (respect de `robots.txt`, débit
modéré, environ 2 000 adresses par défaut, réglable avec `--max`). Les redirections sont
enregistrées (`seo/redirections.csv`) puis leurs destinations explorées ; les pages du sitemap
qu'aucun lien n'atteint sont téléchargées à leur tour : ce sont les pages orphelines.

Les adresses dont la seule ouverture déclenche une action (ajout au panier, achat immédiat,
déconnexion) sont listées dans [`config/adresses_action.txt`](config/adresses_action.txt) : ni
l'exploration, ni la vérification des liens, ni Unlighthouse quand il explore lui-même le site ne les
ouvrent. Sur une boutique Shopify, chacune remplirait un panier ou ouvrirait une page de paiement. La
vérification des liens et les listes de pages écartent aussi les adresses que l'exploration a vues
rediriger vers l'une d'elles, sous toutes les écritures qu'en ont les pages. S'il y en a trop pour
lychee, `bin/liens` s'arrête avant d'ouvrir quoi que ce soit et demande d'ajouter à cette liste une
expression qui les désigne toutes.

Chaque constat porte un code du catalogue [`config/problemes.csv`](config/problemes.csv) : libellé,
catégorie, gravité (haute, moyenne, basse), explication et correction en langage courant. La
synthèse reprend ce catalogue ; le détail page par page est dans `seo/problemes.csv`. Les contrôles
couvrent les codes de réponse et les soft 404, l'indexation (noindex en balise ou en en-tête,
canonique absente, ailleurs ou cassée, meta refresh, sitemap), les title et descriptions (absents,
en double, longueur en caractères et en pixels), les titres H1 et H2, le texte, les contenus
identiques ou presque, les images sans `alt`, les liens (sans texte, nofollow, vers des
redirections, sans protocole), la profondeur, la lenteur du serveur, les en-têtes de sécurité de
chaque page et la lisibilité des adresses.

Ne sont pas des défauts, et ne sont donc pas signalés : un H1 fait d'un logo dont le texte de
remplacement donne le nom, l'image de repli d'une vidéo sans `alt`, les pages 2 et suivantes d'une
liste dont la première page est connue (`?page=2`, `/page/2/`) et les pages de recherche du site qui
reprennent le titre, la description ou le H1 d'une autre page. Une première page redonnée sous une
seconde adresse (`?page=1`) l'est toujours.

Le **balisage sémantique** de chaque page en 200 est relevé dans `seo/semantique.csv` : title,
description, H1, langue, viewport, canonique, Open Graph (`og:title`, `og:description`,
`og:image`), carte Twitter, données structurées (types JSON-LD, y compris en `@graph`, microdonnées,
RDFa), repères `header`, `nav`, `main` et `footer` (ou leurs rôles ARIA ; un `header` placé dans un
`article` ou un `main` n'en est pas un), et la liste des champs manquants. L'Open Graph et les données
structurées ne sont attendus que sur les pages indexables. La synthèse en tire une section
« Balisage sémantique » avec le tableau des champs manquants page par page.

Deux explorations d'un site inchangé donnent les mêmes fichiers, aux temps de réponse près (et donc
au constat « réponse lente ») : les pages sont triées par adresse dès leur réunion, et les contenus
presque identiques sont comparés avec un hachage stable (CRC32), là où `hash()` de Python change à
chaque processus.

La section **« Ergonomie sur téléphone »** de la synthèse reprend, pour les pages types, les critères
que Lighthouse mesure sur téléphone (zones à toucher, contraste, liens et boutons nommés, champs
étiquetés, images, stabilité de la mise en page, réactivité, erreurs signalées par le navigateur) et la présence de
liens `tel:` et `mailto:`. Elle ne remplace pas un avis d'ergonomie rédigé en parcourant le site.

Le dossier `tests/site-temoin` contient un petit site dont les défauts sont connus : il déclenche
chacun des contrôles du catalogue. `tests/verifier.sh` le sert sur un port libre, lance un audit
complet (sans PageSpeed Insights) et compare les résultats aux défauts attendus
(`tests/attendus.py`), puis `tests/reprise.sh` (blocages, reprise, diagnostic et débit). L'audit
tourne comme depuis le menu des applications : le `node` du `PATH`
est hors service, et les commandes doivent retrouver le vrai par nvm. Il vérifie aussi la recherche
de Node (`tests/node.sh`) et, sans écran ni vrai navigateur, l'entrée du menu et le mode lanceur de
l'interface (`tests/lanceur.sh`). À lancer après chaque mise à jour du kit ou de ses dépendances.

## Résultats

```
resultats/<domaine>/<AAAA-MM-JJ>/
├── site.txt, urls_sitemap.txt, urls_html.txt, journal.txt, manifeste.json, bilan.json
├── refus.tsv, diagnostic.md et diagnostic.json (s'il y a lieu)
├── entetes/  seo/  inventaire/  liens/  accessibilite/
├── lighthouse/  psi/  unlighthouse/  captures/
└── synthese/synthese.pdf
```

`resultats/<domaine>/allure.txt` garde l'allure retenue pour le site après un blocage. Le dossier
`resultats/` n'est **jamais versionné** (données des sites audités). On peut le placer
ailleurs avec `KIT_AUDIT_RESULTATS=/chemin`. Relancer une commande le même jour remplace son
sous-dossier.

## Réglages

- `config/lychee.toml` : courtoisie (requêtes simultanées, délais) et **faux positifs anti-robots**
  (Facebook, Instagram, LinkedIn, X, HelloAsso, `wordpress.com/log-in`, `?share=`). Ajouter ici les
  nouveaux cas rencontrés.
- `config/exclusions_pages.txt` : adresses qui ne sont pas des pages (administration, flux,
  partage) ; utilisé par `seo`.
- `config/adresses_action.txt` : adresses qui agissent dès qu'on les ouvre (panier, achat immédiat,
  déconnexion), que ni `seo`, ni `liens`, ni `unlighthouse` ne demandent. Y ajouter celles d'un autre
  logiciel de boutique.
- `config/problemes.csv` : catalogue des constats SEO (libellés, gravités, explications).
- `config/pa11y.json` : norme, moteur, une page à la fois (plus stable que deux). Le moteur `kit`
  ([`lib/pa11y-runner-kit.js`](lib/pa11y-runner-kit.js)) est axe, moins les faux défauts des textes
  qui n'apparaissent qu'au défilement (contraste mesuré sur un texte encore transparent) et du
  contenu de repli des vidéos.
- `config/unlighthouse.config.mjs` : mobile avec bridage, aucun échantillonnage des pages.

## Limites connues

- Les tests automatiques d'accessibilité ne trouvent qu'une partie des problèmes. pa11y mesure les pages
  comme pour un visiteur qui refuse les animations (réglage *prefers-reduced-motion*) : un défaut propre
  à une animation lui échappe. Un texte encore presque transparent après une seconde, sans doute parce
  qu'un script ne l'affiche qu'au défilement, est « à vérifier » : son contraste une fois affiché n'est
  pas mesuré. À l'intérieur d'un composant web (*shadow DOM*), que pa11y ne désigne que par sa balise,
  un tel texte reste compté en défaut. Lighthouse et Unlighthouse ont leur propre moteur axe, sans cette
  précaution : leur note d'accessibilité peut rester trop basse sur un thème aux textes animés.
- Poids des images : celui de l'adresse `src` (sinon celle du chargement différé, sinon la plus grande
  de `srcset`), à la plus grande taille demandée par les pages, dans le format envoyé à un navigateur.
  Avec `srcset`, un écran peut en charger une autre, plus petite ou plus grande. Les images que seul
  le sitemap déclare sont pesées à part, dans leur fichier d'origine. Les pixels de mesure d'audience
  ne sont ni demandés ni comptés ; un flux sans fin (webcam) compte pour une image sans poids.
- Liens cassés : le code d'erreur d'une adresse d'envoi de formulaire (POST), que `lychee` ouvre comme
  un simple lien, ne dit rien du formulaire, et un site tiers qui refuse un robot (401, 403, 406) peut
  s'ouvrir dans un navigateur : les deux sont « à vérifier ». Restent des liens cassés un refus du site
  audité à ses propres pages, un formulaire dont le serveur ne répond pas du tout, et le 403 d'un
  hébergement de fichiers (Amazon S3, CloudFront…), qui vaut pour tout le monde.
- Blocages par les hébergeurs : voir [Blocages, reprise et diagnostic](#blocages-reprise-et-diagnostic).
  Les refus sont consignés dans `refus.tsv` (date, outil, raison, levé ou persistant, adresse), et
  la synthèse signale en tête les relevés incomplets. `bin/liens` garde les cookies des protections
  anti-robots et classe leurs refus « à vérifier » plutôt que « cassés » ; s'il est interrompu, il
  réessaie une minute plus tard, plus lentement, puis page par page (pages refusées dans
  `liens/pages_non_verifiees.txt`). pa11y ne voit pas le code de réponse des pages : un lot de
  pages pendant lequel le site s'est mis à refuser l'accès est écarté et reste à reprendre, mais
  une page isolée qui renverrait une erreur sans que l'accueil soit bloqué serait testée telle
  quelle. Les captures et le PDF partent d'un profil de navigateur vierge, jamais de celui de
  l'utilisateur.
- Liens refusés : une page dont trois liens internes ou plus ont reçu un 429 ou un 503 est
  revérifiée une fois, page par page, à une requête par seconde. Si ces liens sont encore refusés,
  ce sont des ressources qui refusent toujours les robots : elles restent « à vérifier » dans un
  navigateur, sans relancer de reprise. Certains pare-feu (o2switch) comptent aussi le volume de
  requêtes dans la durée, pas seulement le débit : un long relevé peut être bloqué même à l'allure
  lente. Les débits des allures n'ont pas été mesurés face à ce seuil ; en cas de blocage répété,
  reprendre plus tard (`--reprendre`) plutôt que relancer tout l'audit. Une page du sitemap en
  erreur (404 d'une page supprimée, 500) interrompt lychee, qui passe alors page par page ; cette
  page, sans liens à vérifier, est notée dans `liens/journal.txt` et ne rend pas le relevé incomplet.
  Une page qui répond normalement mais dont le relevé a échoué reste, elle, à reprendre.
- Page de vérification servie aux robots (Cloudflare, Shopify : code 403, en-tête `cf-mitigated`) :
  `bin/entetes` ne la prend pas pour la page d'accueil. Les en-têtes de sécurité sont alors « non
  relevés », jamais « absents », et le relevé reste à reprendre. Une signature de robot ne vaut que pour
  un nom d'hôte exact : la réponse de l'autre variante, avec ou sans `www.`, reste inconnue, et la
  synthèse le dit.
- Signature de robot : les outils fondés sur Chrome (accessibilité, Lighthouse, Unlighthouse,
  captures) et PageSpeed Insights ne l'envoient pas ; un site qui la demanderait aussi à un vrai
  navigateur leur resterait fermé. lychee garde les en-têtes d'un hôte en
  suivant une redirection : si une adresse du site renvoie vers un autre site, celui-ci reçoit la
  signature, qui lui permettrait de passer le même limiteur jusqu'à sa date de fin. Il les joint aussi à
  tous les ports de cet hôte ; un lien en `http://` vers un hôte signé est vérifié en `https://`, pour que
  la signature ne parte pas en clair. Le relevé des en-têtes, l'exploration et l'inventaire, eux, ne
  l'envoient qu'à l'hôte exact, en https, redirections comprises.
- `bin/seo` lit le HTML envoyé par le serveur, sans exécuter le JavaScript : un site entièrement
  construit dans le navigateur doit être audité avec les outils fondés sur Chrome (Lighthouse,
  Unlighthouse, pa11y). Il en va de même du balisage sémantique : une page qui remplit son titre ou
  son H1 par JavaScript est relevée telle que le serveur l'envoie.
- Ne pas créer ni supprimer de réseaux Docker (`docker compose up/down`) pendant un audit :
  le navigateur interrompt alors ses chargements (`ERR_NETWORK_CHANGED`), ce qui fausse Lighthouse,
  Unlighthouse et pa11y.
- La règle axe `frame-tested` est classée « à vérifier » : elle signale une iframe (vidéo,
  publicité) que le test n'a pas pu analyser, pas un défaut.
- Dépendances : `package.json` force des versions corrigées de `basic-ftp` et `esbuild`, et fait
  utiliser Lighthouse 13 par `@lhci/utils`, qu'Unlighthouse embarque encore avec Lighthouse 12 et
  Puppeteer 24 (`overrides`) ; cela retire `extract-zip`, abandonné et vulnérable. Pour régénérer
  `package-lock.json`, retirer d'abord ses entrées `node_modules/@lhci/utils/node_modules/*`,
  sinon npm n'applique pas ce réglage. Restent deux alertes sans effet sur le kit, vérifiées en
  supprimant les paquets : `node-forge` ne sert qu'au serveur interactif d'Unlighthouse
  (`listhen`, certificats de test), alors que le kit n'utilise que le mode CI ; `sprintf-js`
  n'est chargé que par l'outil en ligne de commande de `js-yaml` 3, jamais appelé.
- Les voyants de la synthèse sont calculés selon des seuils usuels : ils orientent, ils ne
  remplacent pas la lecture des détails.
- Interface graphique : l'adresse passée au navigateur figure dans sa ligne de commande, lisible par
  les autres comptes du poste (`ps`) ; son jeton est à usage unique et ne sert plus une fois la
  fenêtre ouverte. L'interface est prévue pour un poste personnel. Un audit lancé en ligne de
  commande n'apparaît pas dans le suivi en direct, seulement dans les audits passés (« En cours hors
  de l'interface »). Le verrou ne concerne que `bin/tout` et `bin/synthese` : une commande isolée
  (`bin/lighthouse`…) lancée à la main n'en tient pas compte. Si l'interface est tuée net
  (`kill -9`), `bin/tout` s'arrête aussitôt, mais l'outil en cours ne s'arrête qu'à sa prochaine
  écriture. Les rapports Lighthouse et Unlighthouse, qui ont besoin de JavaScript, ne s'ouvrent pas
  depuis l'interface (scripts bloqués dans les fichiers servis) : les ouvrir depuis le dossier de
  l'audit.

## Vérification et mises à jour automatiques

- **Vérification** (`.github/workflows/verification.yml`) : à chaque proposition de modification,
  à chaque mise à jour de `main` et chaque lundi, la CI installe le kit, lance `tests/verifier.sh`
  avec Google Chrome puis avec Chromium, et construit puis démarre l'image SEOnaut. Toute la
  logique est dans les scripts du dépôt : le fichier de CI n'en est qu'une enveloppe, à transposer
  telle quelle vers GitLab CI ou Forgejo Actions.
- **Mises à jour** (`renovate.json`, `.github/workflows/renovate.yml`) : Renovate, logiciel libre
  auto-hébergé dans la CI, propose le 1er de chaque mois les nouvelles versions (outils Node,
  Python, lychee, actions GitHub, images Docker, commit de SEOnaut), une fois qu'elles ont au moins
  7 jours. Les petites mises à jour sont intégrées automatiquement si la vérification passe ; les
  versions majeures, MariaDB, SEOnaut et les changements de version de Python ou de Node attendent
  une relecture. Le même `renovate.json` sert sur GitLab avec le gabarit officiel
  `renovate-runner`. Renovate utilise le secret `RENOVATE_TOKEN` (jeton personnel classique, droits
  `public_repo` et `workflow`).
- **Après une mise à jour du dépôt local** (`git pull`) : relancer `./installer.sh`, puis
  `tests/verifier.sh` pour vérifier le kit avec le navigateur du poste.

## SEOnaut

Le dossier [`seonaut/`](seonaut/README.md) déploie SEOnaut (crawler SEO avec interface web) en
Docker, avec des garde-fous mémoire pour un petit serveur, faciles à lever.

## Licence

Kit d'audit web — Copyright © 2026 **SIM32** — EURL SERVICES INFORMATIQUES MIELAN 32
(SIRET 991 597 311 00018) — <https://sim32.fr>
Sous licence EUPL — dépôt d'origine : <https://github.com/MathBach32/kit-audit-web>

Le kit est distribué sous la **Licence publique de l'Union européenne (EUPL) v. 1.2**. Texte
officiel en français : [`docs/EUPL-1.2-fr.txt`](docs/EUPL-1.2-fr.txt) ; en anglais :
[`LICENSE`](LICENSE). Toutes les versions linguistiques ont la même valeur (article 13).

Vous pouvez l'utiliser, le modifier et le redistribuer, y compris à des fins commerciales, aux
conditions de la licence, notamment :

- **conserver intactes les mentions** du fichier [`NOTICE`](NOTICE) et des en-têtes de fichiers
  (citation de SIM32 et adresse du dépôt d'origine), et les joindre avec la licence à chaque
  copie (article 5, droit d'attribution) ;
- indiquer dans toute œuvre dérivée qu'elle a été modifiée, avec la date de la modification
  (article 5) ;
- distribuer ou communiquer les œuvres dérivées sous la même licence, en fournissant le code
  source (article 5, clause copyleft) ; la mise à disposition en ligne des fonctions du logiciel
  compte comme une communication (article 1).

Le fichier `seonaut/Dockerfile.croise` est adapté de SEOnaut (licence MIT) : voir
[`LICENCES-TIERCES.md`](LICENCES-TIERCES.md), qui liste aussi les licences des outils appelés.

## Où vit ce dépôt

Sur le GitLab du VPS, joignable par le tailnet seulement :
`https://gitlab.tail12ff9b.ts.net/MathBach32/kit-audit-web` (`origin`). GitHub n'en garde qu'un miroir, que GitLab
pousse seul : ne jamais y pousser ni y ouvrir de PR.

Bascule faite le 17/12/2026 à 17 h 11, miroir n° 29.
