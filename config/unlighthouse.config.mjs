// SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
// Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
// SPDX-License-Identifier: EUPL-1.2
//
// Configuration d'Unlighthouse pour bin/unlighthouse (https://unlighthouse.dev/).
// Navigateur du poste : CHROME_PATH, défini par lib/commun.sh (Google Chrome ou Chromium), sinon la
// détection de chrome-launcher, sans téléchargement. Mesures mobiles avec bridage réseau et processeur
// (comme PageSpeed Insights), aucun échantillonnage des routes dynamiques : toutes les pages de la
// liste sont mesurées. Sans liste, Unlighthouse explore lui-même le site : les adresses qui agissent dès
// qu'on les ouvre (ajout au panier, déconnexion) en sont écartées, comme des autres outils.
import { readFileSync } from 'node:fs'

const actions = readFileSync(new URL('./adresses_action.txt', import.meta.url), 'utf8')
  .split('\n').map(ligne => ligne.trim()).filter(ligne => ligne && !ligne.startsWith('#')).map(motif => new RegExp(motif))

export default {
  chrome: { useSystem: true, useDownloadFallback: false },
  puppeteerOptions: {
    executablePath: process.env.CHROME_PATH || undefined,
    args: ['--no-sandbox'],
  },
  // navigateurs simultanés selon l'allure de l'audit (lib/kit.py, ALLURES) : 4, 2 ou 1
  puppeteerClusterOptions: { maxConcurrency: Math.max(1, Number(process.env.KIT_ALLURE_UNLIGHTHOUSE_SIMULTANEES || 4)) },
  lighthouseOptions: { locale: 'fr' },
  scanner: {
    device: 'mobile',
    throttle: true,
    samples: 1,
    dynamicSampling: false,
    exclude: actions,
    maxRoutes: Number(process.env.UNLIGHTHOUSE_MAX_ROUTES || 500),
  },
  ci: { buildStatic: true, reporter: 'jsonExpanded' },
}
