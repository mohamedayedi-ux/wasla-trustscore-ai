# TrustScore AI · Wasla

Score de crédit **explicable** et **adapté aux revenus saisonniers**, pour les micro-entrepreneurs tunisiens sans historique bancaire.

**Hackathon FinAll · Esprit School of Business (ESB), Tunisie, décembre 2026 · équipe FINBRIDGE AI · finaliste**

`Python` · `FastAPI` · `Pydantic` · `scikit-learn` · `XGBoost` · `SHAP` · `pytest`

![Écran TrustScore d'une cliente fictive : score 52/100, bande C, fiabilité des données 59 %, calendrier financier](docs/images/trustscore-client.png)

---

## Le contexte

Wasla est la plateforme de notre équipe. Elle aide les artisans, agriculteurs et commerçants à documenter leur activité et à préparer un dossier de financement pour un partenaire (institution de microfinance). Elle compte quatre modules d'IA : Sawti Pay (wallet vocal), TrustCircle (preuves confirmées par les clients et fournisseurs), **TrustScore** et OrderFund (financement de commandes).

**Mon rôle :** j'ai conçu et développé **TrustScore AI**, le module de scoring. Ce dépôt en est la vitrine : le moteur, ses règles, sa validation ML et sa documentation.

Le problème est simple : ces entrepreneurs gagnent leur vie, mais **en espèces et par saison**. Un score bancaire classique ne les voit pas, ou les pénalise pendant leur saison creuse.

## Ce que fait TrustScore

**Un score sur 100, calculé avec une grille de 6 critères :**

| Critère | Points max |
|---|---:|
| Marge de trésorerie | 24 |
| Stabilité des revenus (corrigée de la saison) | 20 |
| Régularité des paiements | 20 |
| Poids des dettes | 18 |
| Épargne de précaution | 12 |
| Profondeur de l'historique | 6 |

- **Une donnée inconnue n'est jamais comptée zéro.** Le critère est retiré et le score est renormalisé : `score = 100 × points obtenus ÷ points possibles des critères connus`.
- **Pas assez de données, pas de score.** En dessous de 4 critères connus, la plateforme affiche « Données insuffisantes » au lieu d'inventer un chiffre.
- **Bandes de lecture :** A ≥ 80 · B ≥ 60 · C ≥ 40 · D.
- **Fiabilité des données**, affichée à côté du score : `0,4 × couverture + 0,2 × part d'opérations vérifiées + 0,2 × profondeur d'historique + 0,2 × preuves TrustCircle`.
- **Saisonnalité :** un calendrier par métier, plus Ramadan et les Aïds. Il dit quand épargner et quand emprunter. La saison ne change jamais les points.
- **Capacité de remboursement mois par mois :** le défaut arrive un mois donné, pas en moyenne sur l'année. Les échéances suivent donc la saison.

![Profil sans assez de données : la plateforme affiche un tiret et « Données insuffisantes pour un score »](docs/images/donnees-insuffisantes.png)

## Les garde-fous

- **L'algorithme calcule, l'humain décide.** Aucun octroi automatique, aucune probabilité de défaut affichée.
- **Le client voit des mots et des conseils, jamais les points.** L'agent du partenaire voit tout ; l'auditeur voit la méthode.
- **Aucune donnée sensible dans le score :** ni genre, ni âge, ni région, ni religion, ni réseau. Le nombre de parrains n'y entre pas non plus : la popularité n'est pas une capacité de remboursement.
- **17 alertes (W1 à W17) pour l'agent.** Elles peuvent relever l'orientation de la revue (R1 → R2 → R3), jamais changer le score.

![Page d'audit du partenaire : principes, grille de points, bandes, orientation et catalogue des alertes](docs/images/audit-partenaire.png)

## Validation hors ligne (données synthétiques)

La grille a été confrontée à des modèles statistiques sur **20 000 profils synthétiques** : graine 20261205, découpage 70/30 stratifié, taux de défaut de 13,4 %.

| Modèle (jeu de test, 6 000 profils) | AUC | Gini | KS | Brier |
|---|---:|---:|---:|---:|
| **Grille experte (production)** | **0,922** | **0,844** | **0,688** | **0,066** |
| Scorecard WoE / IV (PDO 20) | 0,918 | 0,836 | 0,684 | — |
| Régression logistique | 0,927 | 0,854 | 0,694 | 0,064 |
| XGBoost à contraintes monotones | 0,928 | 0,855 | 0,702 | 0,064 |

- La grille, lisible par un humain, reste à moins d'un point d'AUC des modèles appris.
- **SHAP** (XGBoost) confirme l'ordre d'importance : marge, régularité, dettes, épargne, stabilité, historique.
- **Équité :** ratio d'impact disparate de 0,984 (genre) et 0,980 (région). La règle des 4/5 est respectée. Genre et région existent seulement dans les données de test ; ce ne sont pas des entrées du score.
- **Limite assumée :** ces chiffres valident la cohérence de la méthode, pas une performance réelle. La grille sera recalibrée sur un historique réel de remboursements avant tout usage en production.

## Lancer le code

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cd backend

# Reproduit la validation ML (quelques secondes). Réécrit ml/scoring/evaluation/report.json.
python ml/scoring/training/train_evaluate.py

# 73 tests autonomes : calendrier saisonnier, recalibrage, monitoring
pytest
```

Ce dépôt est un extrait. Le module complet (API, vues client et partenaire, base de données) tourne dans la plateforme Wasla, qui est un dépôt d'équipe privé. Les autres fichiers de `backend/tests/scoring/` s'exécutent là-bas, dans la suite backend de la plateforme.

## Structure

```text
backend/
├── app/modules/scoring/        moteur TrustScore (grille, saisons, capacité, vues, API)
│   ├── ai_engine.py            grille de points, renormalisation, fiabilité, bandes
│   ├── seasonal_calendar.py    calendriers par métier, Ramadan et Aïds
│   ├── seasonal_capacity.py    capacité de remboursement saisonnière
│   └── config/seasonal.json    coefficients saisonniers et leurs sources
├── app/shared/contracts.py     version minimale des contrats partagés de la plateforme
├── ml/scoring/
│   ├── training/               données synthétiques, scorecard WoE, logistique, XGBoost, SHAP
│   ├── evaluation/             rapports de validation (JSON et Markdown)
│   ├── SCORING_CRITERIA.md     critères et barèmes
│   ├── METHODOLOGIE.md         justification des choix et sources
│   └── MODEL_CARD.md           fiche modèle
└── tests/scoring/              tests du module
docs/
├── formules-et-sources.pdf     toutes les formules, avec le fichier et la ligne de code, et les sources officielles
└── images/                     captures réelles de la plateforme (données fictives)
```

## Crédits

Projet d'équipe **FINBRIDGE AI**. Le socle commun de la plateforme et les modules Sawti Pay, TrustCircle et OrderFund sont le travail de mes coéquipiers. Quelques fichiers de ce module partent de ce socle : le modèle de données, les données de démonstration et le squelette du routeur. `backend/app/shared/contracts.py` est une version minimale des contrats partagés de l'équipe.

Toutes les personnes, tous les montants et tous les dossiers visibles dans les captures sont **fictifs**.

---

### In English

TrustScore AI is the explainable credit-scoring module of **Wasla**, a financial-inclusion platform built by team FINBRIDGE AI at the FinAll hackathon, held at Esprit School of Business (ESB) in Tunisia in December 2026. The team was a **finalist**. The module scores micro-entrepreneurs without a banking history on 6 transparent criteria. It handles seasonal income and the Islamic calendar. It never counts missing data as zero and refuses to score when fewer than 4 criteria are known. It never decides alone: a human partner agent always makes the decision. On 20,000 synthetic profiles, the expert grid reaches AUC 0.922, close to logistic regression (0.927) and monotone XGBoost (0.928). These figures validate the method only, not real-world performance.
