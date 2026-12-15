
# QueryMind AI — Sécurité du moteur SQL

## 1. Objectif

Garantir une exécution contrôlée et sécurisée des requêtes
SQL saisies par les utilisateurs ou générées par un LLM.

## 2. Architecture de sécurité

Utilisateur / LLM
    -> API FastAPI
    -> Authentification JWT
    -> Validation Pydantic
    -> SQL Guard
    -> Query Runner
    -> PostgreSQL

## 3. SQL Guard

Le SQL Guard constitue la première couche de protection.

Fonctionnalités :
- Analyse syntaxique SQL avec SQLGlot.
- Autorisation des requêtes SELECT.
- Contrôle des tables et des schémas autorisés.
- Blocage des instructions de modification.
- Blocage des requêtes multiples.
- Contrôle des fonctions SQL dangereuses.
- Limitation automatique à 1000 lignes.

## 4. Query Runner

Le Query Runner assure l'exécution contrôlée des requêtes.

Fonctionnalités :
- Connexion PostgreSQL avec SQLAlchemy et Psycopg.
- Utilisation du compte dédié qm_reader.
- Protection par transaction en lecture seule.
- Limitation du temps d'exécution.
- Sérialisation des résultats.
- Gestion des erreurs.
- Retour des métadonnées et du temps d'exécution.

## 5. Sécurité PostgreSQL

Le compte qm_reader ne possède pas les privilèges suivants :

- SUPERUSER
- CREATEDB
- CREATEROLE
- BYPASSRLS

Les mécanismes PostgreSQL de lecture seule et de timeout
ont été vérifiés directement avec succès.

Les permissions détaillées sur les tables et l'application
systématique des protections par Query Runner doivent
être confirmées avant la validation finale de sécurité.

## 6. Endpoints API

- POST /api/auth/login
- GET /api/schema
- POST /api/queries/validate
- POST /api/queries/execute

Les endpoints de consultation, de validation et d'exécution
sont protégés par authentification.

## 7. Tests automatisés

| Composant | Tests réussis |
|-----------|---------------|
| SQL Guard | 32 |
| Query Runner | 23 |
| FastAPI | 26 |
| Total | 81 |

Résultats observés :
- 81 tests réussis.
- 0 échec.
- Temps total : 4,20 secondes.
- 1 avertissement de dépréciation Starlette/httpx.

## 8. Limites actuelles

Les tables REES46 sont créées mais non alimentées
dans l'environnement local de développement.

L'ingestion des données est prise en charge par
l'autre membre de l'équipe.

Les tests analytiques et les tests de performance
sur les données réelles seront réalisés lors
de l'intégration finale.

Les résultats des tests complémentaires de sécurité
doivent également être consignés.

## 9. Prochaine étape

Intégration d'un LLM local avec Ollama pour la
génération automatique de requêtes Text-to-SQL.

Chaque requête générée devra obligatoirement passer
par le SQL Guard avant son exécution.
