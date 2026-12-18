# Reusable workflows Pawrise

CI centralisée pour toute l'organisation. Ces workflows sont écrits **une seule fois**
ici, et appelés par chaque repo avec un fichier appelant de quelques lignes
(`.github/workflows/ci.yml`). Corriger un bug de CI = 1 seul endroit.

> Prérequis : dans chaque repo appelant → *Settings → Actions → General →
> « Access » → Allow enterprise/organization repositories* pour autoriser l'appel
> des workflows de ce repo `.github`.

## Workflows disponibles

| Workflow | Pour | Étapes |
|---|---|---|
| `secret-scan.yml` | **tous** les repos | gitleaks (scan de secrets) |
| `python-ci.yml` | pawrise-data, pawrise-assistant | **auto-détecte uv / poetry / pip** · ruff (lint) · ruff format · pytest |
| `rust-ci.yml` | pawrise-backend | fmt · clippy · test · cargo audit |
| `node-ci.yml` | pawrise-api-core, pawrise-vet-portal | npm ci · lint · typecheck · build · migrations (option) · tests · **base PostgreSQL de test en option** |
| `veille-securite-qualite.yml` | l'organisation (planifié, pas appelé) | du mardi au vendredi à 9 h : nouvelles failles Dependabot graves, PR Dependabot, Quality Gate qui change, seulement s'il y a du nouveau · le lundi : point complet · salon Discord de veille (`DISCORD_VEILLE_WEBHOOK_URL`) · jeton `DEPENDABOT_READ_TOKEN` (lecture des alertes) |

> À venir quand les repos auront du code : `mobile` (Kotlin/Android, Swift/iOS)
> et `firmware` (C/Zephyr). CI plus spécialisée, on l'ajoutera le moment venu.

## Exemple d'appelant

Fichier `.github/workflows/ci.yml` dans le repo consommateur :

```yaml
name: CI
on:
  pull_request:
  push:
    branches: [main]

jobs:
  secret-scan:
    uses: Pawrise/.github/.github/workflows/secret-scan.yml@main

  python:
    uses: Pawrise/.github/.github/workflows/python-ci.yml@main
    with:
      python-version: "3.12"
```

> Le chemin `Pawrise/.github/.github/workflows/...` a bien un double `.github` :
> le 1er est le **nom du repo**, le 2ème le **dossier** des workflows.

### Node avec base de données (exemple : pawrise-api-core)

```yaml
jobs:
  node:
    uses: Pawrise/.github/.github/workflows/node-ci.yml@main
    with:
      node-version-file: .nvmrc
      postgres: true
      migrate-command: npx prisma migrate deploy
      test-command: npm run test:all
```

| Paramètre | Défaut | Rôle |
|---|---|---|
| `node-version` | `22` | Version de Node, ignorée si `node-version-file` est renseigné |
| `node-version-file` | vide | Lire la version depuis un fichier, ex. `.nvmrc` |
| `working-directory` | `.` | Dossier du projet Node |
| `postgres` | `false` | Démarre PostgreSQL et fournit `DATABASE_URL` (`postgresql://ci:ci@localhost:5432/app_test`) |
| `postgres-image` | `postgres:17-alpine` | Image de la base de test |
| `migrate-command` | vide | Lancée après le build, avant les tests |
| `test-command` | `npm test` | Commande de tests |
| `audit-level` | vide | `npm audit` signale sans bloquer ; avec `critical` ou `high`, échoue sur les dépendances de production |

Les scripts `lint`, `typecheck` et `build` doivent exister dans `package.json` :
s'il en manque un, la CI échoue au lieu de passer au vert sans rien vérifier.

## Politique actuelle (phase 1)

- Lint **bloquant**, format **non bloquant** (à durcir quand la base de code est alignée).
- Tests tolérants tant qu'il n'y en a pas encore.
- Pas encore de build Docker / push GHCR : ça viendra en **phase 2** (sur merge `main`),
  et se branchera sur ces mêmes workflows.
