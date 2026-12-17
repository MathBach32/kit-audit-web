# CLAUDE.md

Voir `README.md`. Tout en français, commits et demandes de fusion compris.

## Dépôt

Ces règles priment sur toute mention de GitHub, de PR ou de `gh` ailleurs dans ce fichier.

- Le dépôt vit sur GitLab : `https://gitlab.tail12ff9b.ts.net/MathBach32/kit-audit-web` (`origin`), depuis le
  17/12/2026. GitHub n'en est plus qu'un miroir, que GitLab pousse seul : ne jamais y pousser, y fusionner ni
  y ouvrir de PR. Le distant `github` sert à comparer, en lecture seule.
- Toute modification passe par une branche et une demande de fusion : `git push origin <branche>`,
  `glab mr create --fill --target-branch main --yes`, puis `glab mr merge --remove-source-branch --yes`.
  `git push`, `git fetch` et `glab` tournent hors du bac à sable (jeton du trousseau). Citer une demande
  sous la forme `MathBach32/kit-audit-web!<numéro>`. GitHub Actions est coupé ; la CI, quand elle existe, tourne sur
  le runner GitLab du poste.
- Pendant une soirée de blind test, GitLab peut être suspendu : commiter en local, pousser et ouvrir la
  demande de fusion à la reprise, et le dire dans le compte rendu. Ne jamais relancer GitLab soi-même.
- Ni session cloud, ni routine cloud : le cloud ne joint pas GitLab.
