# TrustScore AI

Mission complète : [membre 1](../../../../docs/modules/MEMBER_1_SCORING.md).

`router.py` : API ; `schemas.py` : DTO ; `models.py` : SQL ; `repository.py` : persistance ;
`service.py` : moteur réel ; `mocks.py` : contrats fictifs ; `ai_engine.py` : moteur de règles.

## Moteur — `grid-v2.0-expert-unvalidated`

Grille experte **par tranches de points**, déterministe et explicable. C'est la méthode de
démarrage standard sans historique (CGAP). **Ce n'est pas un modèle entraîné ni validé.**
Fondements : [METHODOLOGIE.md](../../../ml/scoring/METHODOLOGIE.md). Tranches exactes :
[SCORING_CRITERIA.md](../../../ml/scoring/SCORING_CRITERIA.md) §3.

| Caractéristique (FinancialSummary) | Max points |
|---|---|
| Marge de trésorerie (revenu − charges − dettes) / revenu | 24 |
| Poids des dettes / revenu | 18 |
| Épargne en mois de dépenses | 12 |
| Stabilité des revenus | 20 |
| Régularité des paiements | 20 |
| Profondeur d'historique (mois + nombre d'opérations) | 6 |

- Score = 100 × points obtenus ÷ points possibles des caractéristiques **disponibles**.
  Un signal manquant n'est jamais compté comme zéro ; il apparaît comme facteur neutre.
- Pas de score (`INSUFFICIENT_DATA`) si revenu inconnu ou moins de 4 signaux.
- `contribution` d'un facteur = points par rapport à une base neutre de 50 ; la somme
  des contributions + 50 = score.
- `data_confidence` = 40 % couverture des champs (dont secteur du BusinessProfile),
  20 % opérations vérifiées, 20 % historique, 20 % `evidence_confidence` TrustCircle.
  Le parrainage n'augmente jamais le score, seulement la fiabilité des données.
- Ordre des facteurs : `Synthèse · Bande A–D` (avec axes d'amélioration = codes motifs),
  `Orientation · R1|R2|R3` (bande × fiabilité × alertes), critères notés
  triés par |contribution|, preuves TrustCircle, puis alertes `W1`–`W10`
  (`"<CODE> · <titre>"`, neutres, sans effet sur le score). Voir
  [SCORING_CRITERIA.md](../../../ml/scoring/SCORING_CRITERIA.md) §6–§7.
- `estimated_default_probability` reste `null`. `is_mock` = vrai si une entrée est un mock.

- v1.3 : la qualité de la preuve (part vérifiée, attestations) ne compte que dans `data_confidence`,
  jamais dans le score (audit d'équité S5c, `ml/scoring/evaluation/REPORT.md`).
- Alertes de cohérence W8–W10 (activité faible, épargne inhabituelle, dépenses sous-déclarées).
- `POST /api/scoring/affordability` : mensualité, endettement après crédit, stress test, montant max.

Baya (entrées mock wallet/trust) : 79/100 (bande B), orientation R1, fiabilité 0,77, disponible
850 DT/mois ; axes d'amélioration : épargne (−10 pts), marge (−5 pts).

## Persistance et API

- `POST /api/scoring/predict` : recalcule et enregistre (`financial_scores` +
  `score_explanations`, statut/cashflow/facteurs stockés dans le JSON `factors`).
- `GET /api/scoring/{user_id}` : dernier score de la version courante du moteur, sinon calcul
  + enregistrement. Les lignes d'une autre version (seed mock) sont ignorées.
- `module_gateway.get_score_result` (OrderFund, autres modules) : **lecture seule**, jamais
  d'écriture. Il renvoie le dernier score enregistré, sinon calcule sans persister. Écrire depuis une
  seconde session pendant la transaction du module appelant verrouillait la base.
- `POST /api/scoring/simulate` : score non persisté + facteur de capacité indicative
  (montant demandé / trésorerie mensuelle). Aucune décision.
- `USE_MOCK_SCORING=true` : comportement mock inchangé. `false` : moteur réel.
  Une erreur d'un module amont (ex. 501) remonte telle quelle, jamais remplacée par un mock.

Tests : `python -m pytest tests/scoring -q`.

## v3 — capacité saisonnière par profil ([CONCEPTION.md](../../../ml/scoring/CONCEPTION.md))

| Fichier | Rôle |
|---|---|
| `config/seasonal.json` | Paramètres sourcés, calendriers par profil (Σ = 12), dates de l'hégire, effets, événements |
| `seasonal_calendar.py` | Calendrier de base, couche hégire au prorata des jours, renormalisation, dépenses ponctuelles |
| `profiles.py` | Profil (micro-entrepreneur et métier, salarié, étudiant, sans emploi), confirmé par les flux |
| `seasonal_capacity.py` | Trésorerie mensuelle, DSCR 1,25, échéancier saisonnier (plancher, lissage), stress tests |
| `events.py` | Déclencheurs par profil : fenêtre de financement, épargne, protection, produit adapté, surveillance |
| `products.py` | Crédit saisonnier, crédit allégé, avance d'événement, avance sur bourse, épargne d'abord |
| `behaviour.py` | Score comportemental, défaut à 30 jours de retard, échelle 300 / 700 / 1 500 / 3 000 DT |
| `views.py` | Vue client (expurgée), plan client, `agent_view()` pour OrderFund via le gateway |

API (propriétaire uniquement) :
- `GET /api/scoring/{user_id}/client-view` (moteur réel) ;
- `POST /api/scoring/seasonal-plan`.
- `GET /api/scoring/{user_id}/history` : versions successives (mise à jour par empreinte, voir CONCEPTION §12.2).
- `GET /api/scoring/audit` (PARTNER / ADMIN) : vue régulateur et auditeur, sans données personnelles.

Les routes existantes renvoient un `ScoreResult` **expurgé** : sans points, tranches, alertes ni
orientation. Le gateway renvoie la version complète pour OrderFund.

## Validation et suivi (hors exécution de l'API)

Depuis `backend/`, avec `requirements-ai.txt` :
- `python ml/scoring/training/train_evaluate.py` : modèles sur données transversales, WoE/IV/PDO,
  SHAP, équité ;
- `python ml/scoring/training/seasonal_backtest.py` : modèle annuel contre capacité saisonnière ;
- `python ml/scoring/training/monthly_panel.py` : panel 2024–2026, défaut mensuel, validation hors
  période ;
- `python ml/scoring/monitoring.py ref.json recent.json` : PSI/CSI et niveau d'action.
- `python ml/scoring/training/recalibrate.py --input export.csv` : recalibrage sur données réelles, décision GO / NO-GO.
- `python -m app.modules.scoring.monitor --reference AAAA-MM --recent AAAA-MM` : suivi depuis les scores enregistrés.

