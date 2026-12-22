// SPDX-FileCopyrightText: 2026 SIM32 (EURL SERVICES INFORMATIQUES MIELAN 32) <https://sim32.fr>
// Sous licence EUPL v. 1.2 — dépôt d'origine : https://github.com/MathBach32/kit-audit-web
// SPDX-License-Identifier: EUPL-1.2
//
// Moteur axe de pa11y, sans deux sortes de faux défauts.
//
// Contraste des textes animés. Bien des thèmes (Shopify…) laissent un texte presque transparent tant qu'on n'a pas fait
// défiler la page jusqu'à lui : axe mesure alors sa couleur mêlée au fond et annonce un contraste de 1. Trois mesures,
// de la plus sûre à la plus prudente :
//   1. config/pa11y.json lance le navigateur comme pour un visiteur qui refuse les animations
//      (--force-prefers-reduced-motion) : les thèmes qui respectent ce réglage affichent tout ;
//   2. les animations sont menées à leur terme avant la mesure, sauf la disparition à venir d'un texte encore affiché ;
//   3. un contraste relevé sur un texte presque invisible juste avant la mesure (opacité inférieure à 10 %, celle de ses
//      parents comprise) est rendu « à vérifier » (runnerExtras.masque), pas en défaut : personne ne le lit dans cet état.
// Une transparence voulue et lisible (40 %…) reste un défaut si le contraste est insuffisant.
//
// Contenu de repli d'une vidéo ou d'un son (image sans alt, lien dans la balise video ou audio) : les navigateurs actuels
// ne l'affichent pas et ne le donnent pas aux lecteurs d'écran, axe l'examine pourtant. Ces constats sont écartés.
//
// Chargé par pa11y sous le nom « kit » (runners de config/pa11y.json), par NODE_PATH (bin/accessibilite).
'use strict';

const axe = require('pa11y/lib/runners/axe');

// Exécutée dans la page : ne peut rien employer d'extérieur à elle-même
const mesurer = async (options, pa11y, lancerAxe) => {
  const propre = e => parseFloat(getComputedStyle(e).opacity);
  const opacite = e => e ? propre(e) * opacite(e.parentElement) : 1;
  for (const animation of document.getAnimations()) {
    try {
      const {endTime, progress} = animation.effect.getComputedTiming();
      const cible = animation.effect.target, avant = opacite(cible), instant = animation.currentTime;
      if (instant === null) continue;   // liée au défilement d'une page qui ne défile pas : sans effet
      animation.currentTime = endTime;   // essai : à quoi mène-t-elle ?
      // pas commencée, ou liée au défilement (animation-timeline) : le texte est encore affiché
      const aDisparaitre = (!progress || animation.timeline !== document.timeline) && opacite(cible) < avant;
      animation.currentTime = instant;
      if (!aDisparaitre) animation.finish();
    } catch {
      // animation sans fin : laissée telle quelle
    }
  }
  // relevé avant la mesure, qui dure : un texte affiché peut avoir disparu à la fin, et inversement. L'intérieur des
  // composants web (shadow DOM) n'y est pas : pa11y ne sait en désigner que la balise
  const masques = new Set([...document.querySelectorAll('*')].filter(e => propre(e) < 1 && opacite(e) < 0.1));
  const masque = e => !!e && (masques.has(e) || masque(e.parentElement));
  const constats = (await lancerAxe(options, pa11y)).filter(c => !c.element?.parentElement?.closest('video, audio'));
  for (const constat of constats) {
    if (constat.code === 'color-contrast' && masque(constat.element)) {
      constat.runnerExtras = {...constat.runnerExtras, needsFurtherReview: true, masque: true};
    }
  }
  return constats;
};

// pa11y recopie dans la page le texte de run (toString) : celui-ci réunit la mesure ci-dessus et celle d'axe
module.exports = {...axe, run: {toString: () => `(options, pa11y) => (${mesurer})(options, pa11y, ${axe.run})`}};
