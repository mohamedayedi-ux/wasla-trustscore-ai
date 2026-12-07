# TrustScore AI — critères du système de scoring

Version : **v2.0 — grille experte par tranches** (S1, révisée après S5c et la méthodologie
[METHODOLOGIE.md](METHODOLOGIE.md)). Proposition à valider par l'équipe.
Moteur associé : `grid-v2.0-expert-unvalidated` (`backend/app/modules/scoring/ai_engine.py`).
Capacité saisonnière, profils, événements et produits (v3) : voir [CONCEPTION.md](CONCEPTION.md).
Statut : prototype de hackathon. Données fictives. Aucun modèle validé, aucune décision automatique.

## 1. Objectif et limites

TrustScore documente le profil financier d'une personne sans historique bancaire (ex. Baya,
artisane) à partir de ses opérations déclarées ou vérifiées. Il produit :

1. un **score financier** 0–100 qui résume le comportement financier observé ;
2. une **fiabilité des données** 0–1 qui dit à quel point ce score repose sur des données
   complètes, vérifiées et documentées ;
3. des **facteurs explicatifs** lisibles et des **alertes** pour la revue humaine.

Le score **n'est pas** une probabilité de défaut, une note de solvabilité ni une décision de
crédit. `estimated_default_probability` reste `null` tant qu'aucun modèle n'est validé sur des
données réelles de remboursement. La décision appartient toujours à un agent humain (OrderFund
→ partenaire).

Contexte : en Tunisie, environ 36–38 % des adultes ont un compte bancaire ou postal, et moins
de 30 % des femmes selon certaines sources. La microfinance atteint environ 805 000
bénéficiaires, à un TEG moyen de 25,7 %. Les sources sont citées au §11. Le scoring alternatif
vise ce public, sans reproduire ses biais.

## 2. Principes de conception

| # | Principe | Conséquence concrète |
|---|---|---|
| P1 | Capacité avant popularité | Le score mesure les flux financiers, jamais le nombre de parrains ou de contacts. |
| P2 | Inconnu ≠ zéro | Une donnée manquante est exclue du calcul et signalée ; elle baisse la fiabilité, pas le score. |
| P3 | Explicabilité totale | Chaque point du score est attribué à un critère : 50 + Σ contributions = score. |
| P4 | Pas de critère sensible | Genre, âge, état civil, région, religion, nationalité, handicap, réseau social : exclus. |
| P5 | La preuve va à la fiabilité | Les preuves (attestations TrustCircle, part d'opérations vérifiées) augmentent la fiabilité, jamais le score. Une anomalie déclenche une revue, sans pénalité ni accusation. |
| P6 | Déterminisme et traçabilité | Mêmes entrées → même score. Version du moteur stockée avec chaque résultat. |
| P7 | Humain dans la boucle | Le score informe un dossier ; il n'accorde ni ne refuse rien. |

Ces principes suivent les principes de la Banque mondiale et de l'ICCR sur l'usage responsable
de la technologie et des données alternatives en crédit : équité, éthique, redevabilité,
transparence, sécurité et robustesse. Ils respectent aussi la loi organique tunisienne
n° 2004-63 sur la protection des données personnelles : minimisation et finalité déterminée.

## 3. Les quatre piliers du score financier (poids total 100)

Chaque caractéristique est découpée en **tranches de points**, comme dans une grille de score
bancaire. Les tranches sont monotones : une meilleure valeur ne rapporte jamais moins de points.
Le maximum de points de chaque caractéristique est son poids.

| Pilier | Caractéristique | Mesure | Tranches → points | Max |
|---|---|---|---|---|
| **A. Capacité** (42) | A1 Marge de trésorerie | (revenu − charges pro − dépenses perso − dettes) / revenu | ≥ 50 % : 24 · 40–50 % : 22 · 30–40 % : 19 · 20–30 % : 15 · 10–20 % : 10 · 0–10 % : 5 · négative : 0 | 24 |
| | A2 Poids des dettes | dettes / revenu | aucune : 18 · ≤ 10 % : 15 · ≤ 20 % : 11 · ≤ 30 % : 7 · ≤ 40 % : 3 · > 40 % : 0 | 18 |
| **B. Comportement** (40) | B1 Stabilité des revenus | income_stability | ≥ 90 % : 20 · 80–90 % : 16 · 70–80 % : 12 · 60–70 % : 8 · 50–60 % : 4 · < 50 % : 0 | 20 |
| | B2 Régularité des paiements | payment_regularity | mêmes tranches que B1 | 20 |
| **C. Résilience** (12) | C1 Épargne de précaution | épargne / (charges pro + dépenses perso), en mois | ≥ 3 : 12 · 2–3 : 10 · 1–2 : 7 · 0,5–1 : 4 · > 0 : 2 · 0 : 0 | 12 |
| **D. Historique** (6) | D1 Profondeur | mois + opérations | mois ≥ 12 : 3 · 6–11 : 2 · 3–5 : 1 ; opérations ≥ 48 : 3 · 24–47 : 2 · 12–23 : 1 ; aucune opération : non noté | 6 |

Une caractéristique inconnue est retirée du total possible : `score = 100 × points ÷ points
possibles`. Les **codes motifs** sont les deux plus grands écarts entre les points obtenus et le
maximum. Ils sont affichés comme « axes d'amélioration ».

**Changement v2.0.** Les sous-scores linéaires de la v1.3 sont remplacés par la grille à
tranches. Sur données synthétiques, l'AUC passe de 0,914 à 0,922 et l'impact disparate genre de
0,964 à 0,984. Voir REPORT §8.

**Changement v1.3 (décision du responsable module, après l'audit S5c).** Deux règles de la v1.2
quittent le score, parce qu'elles mesurent la qualité de la preuve et non le comportement :

- le critère « opérations vérifiées » (10 points) ;
- la décote de 80 % sur les revenus déclarés.

La part vérifiée reste dans la **fiabilité** (§5) et dans l'alerte W6. Sur données
synthétiques, ces deux règles faisaient baisser l'AUC de 0,909 à 0,896. Elles pénalisaient aussi
les femmes et les profils ruraux, qui ont moins d'opérations vérifiées à risque égal, sans
mieux cibler les fraudeurs. Voir `evaluation/REPORT.md`. Les poids restants ont été remis à
l'échelle sur 100.

La fraude déclarative est traitée par des signaux ciblés : alertes W8–W10, fiabilité pondérée
par la preuve, revue humaine et, en production, vérification par les données wallet de l'établissement partenaire.

Justification des seuils :

- **Marge 50 %.** Une marge nette de 50 % ou plus du revenu vaut le maximum. Elle laisse de la
  place à une échéance.
- **Dettes 40 %.** C'est une pratique bancaire tunisienne courante (quotité d'environ 40 % du
  revenu, ABF), **pas un plafond réglementaire BCT** : aucun texte en ce sens n'a été trouvé. Le
  40 % de la circulaire BCT 2024-01 est une pondération de risque. À aligner sur la politique du
  prêteur partenaire.
- **Épargne 3 mois.** Coussin de sécurité standard face à un choc de revenu.
- **Historique 12 mois et 48 opérations.** Un cycle annuel complet couvre la saisonnalité de
  l'artisanat et de l'agriculture, avec environ 4 opérations par mois.

Ces poids ont été **fixés à la main pour la démonstration**. Le sprint S5c les a comparés aux
poids appris sur données synthétiques : la régularité des paiements y pèse davantage (25,5 %, contre 20 % dans la grille).
Ils seront ré-estimés sur l'historique réel de remboursement avant tout usage en production.

## 4. Calcul

```
signaux disponibles S = {critères dont le sous-score n'est pas null}
si revenu = null ou |S| < 4  → financial_score = null, status = INSUFFICIENT_DATA
sinon score = 100 × Σ_{i∈S} points_i / Σ_{i∈S} max_i                     (borné 0–100, 1 décimale)
contribution_i = 100 × (points_i − max_i / 2) / Σ_{S} max                  (points vs base 50)
codes motifs   = 2 plus grands (max_i − points_i) > 0
available_monthly_cashflow = revenu − charges pro − dépenses perso − dettes  (null si un terme est null)
```

Les poids sont renormalisés sur les signaux disponibles, ce qui évite de pénaliser une donnée
absente. La perte d'information se retrouve dans la fiabilité.

## 5. Fiabilité des données (`data_confidence`, 0–1)

| Composante | Poids | Mesure |
|---|---|---|
| Couverture | 0,40 | Part des 9 champs renseignés : 8 champs FinancialSummary + secteur du BusinessProfile |
| Vérification | 0,20 | verified_transactions_ratio (0 si inconnu) |
| Historique | 0,20 | 0,5 × min(mois/12, 1) + 0,5 × min(opérations/24, 1) |
| Preuves documentaires | 0,20 | evidence_confidence de TrustCircle (0 si null) |

Niveaux affichés : **élevée** ≥ 0,70 ; **moyenne** de 0,40 à moins de 0,70 ; **faible** < 0,40.
Une fiabilité faible n'empêche pas d'afficher le score. Elle déclenche l'alerte W4.

Le nombre de parrains n'intervient jamais. Seule la confiance documentaire calculée par
TrustCircle compte, conformément à `docs/INTEGRATION_GUIDE.md`.

## 6. Bandes d'interprétation (affichage, pas décision)

| Score | Bande | Libellé utilisateur |
|---|---|---|
| 80–100 | A | Profil solide et documenté |
| 60–79,9 | B | Profil favorable, points à surveiller |
| 40–59,9 | C | Profil fragile, accompagnement conseillé |
| 0–39,9 | D | Profil sous tension, priorité à la consolidation |
| null | — | Données insuffisantes pour un score |

Les libellés ne promettent jamais d'obtenir un financement. Ils sont toujours affichés avec le
niveau de fiabilité. Le premier facteur de chaque résultat est la synthèse :
`Synthèse · Bande X` ou `Synthèse · Données insuffisantes`, avec les axes d'amélioration.

### 6 bis. Orientation de revue (facteur `Orientation · R1|R2|R3`)

| | Fiabilité élevée | Fiabilité moyenne | Fiabilité faible |
|---|---|---|---|
| Bande A ou B | R1 Revue standard | R2 Revue approfondie | R3 Compléter le dossier |
| Bande C | R2 | R2 | R3 |
| Bande D ou pas de score | R3 | R3 | R3 |

Une alerte W1, W2 ou W5 relève R1 en R2. C'est une orientation pour l'agent, jamais une décision.
Voir METHODOLOGIE §7.

## 7. Alertes pour la revue humaine (implémentées en S2)

| Code | Condition | Message |
|---|---|---|
| W1_HIGH_DEBT | dettes / revenu > 0,40 | Endettement supérieur au repère prudentiel de 40 %. |
| W2_NEGATIVE_CASHFLOW | trésorerie disponible ≤ 0 | Aucune capacité mensuelle disponible selon les données déclarées. |
| W3_SHORT_HISTORY | period_months < 3 ou transaction_count < 12 | Historique trop court pour une tendance fiable. |
| W4_LOW_CONFIDENCE | data_confidence < 0,40 | Score peu fiable : données incomplètes ou peu vérifiées. |
| W5_TRUST_ANOMALY | anomaly_flags non vide | Incohérence documentaire signalée : revue recommandée, sans accusation. |
| W6_MOSTLY_DECLARED | verified_transactions_ratio < 0,20 | Données majoritairement déclaratives. |
| W8_LOW_ACTIVITY_FOR_INCOME | revenu > 0 et opérations < 2 × mois | Activité faible au regard des revenus déclarés. |
| W9_UNUSUAL_SAVINGS | épargne > 24 × revenu mensuel | Épargne inhabituelle : justificatif recommandé. |
| W10_EXPENSES_UNDERSTATED | (charges pro + perso) < 10 % du revenu | Dépenses possiblement sous-déclarées. |
| W7_MOCK_INPUT | une entrée a `is_mock = true` | Résultat calculé sur des données de démonstration (toujours en dernier). |

Transport : chaque alerte devient un `ScoreFactor` nommé `"<CODE> · <titre>"` avec `impact="neutral"`,
`contribution=null` et un nom préfixé du code. Cette solution n'oblige pas à modifier le
contrat. OrderFund peut les recopier dans `FundingAssessment.warnings`.

## 8. Critères exclus (et pourquoi)

| Exclu | Raison |
|---|---|
| Genre, âge, état civil, religion, nationalité, handicap | Discrimination, interdit par principe (P4) |
| Gouvernorat ou zone rurale/urbaine | Proxy géographique de discrimination ; conservé seulement pour un audit d'équité (S5) |
| Nombre de parrains, taille du réseau, contacts téléphoniques | Popularité sociale ≠ capacité (P1) |
| Secteur d'activité dans le score | Risque de proxy ; utilisé uniquement pour la couverture de la fiabilité |
| Montant demandé | N'influence pas le score ; traité à part par `/simulate` (capacité indicative) |

## 9. Définitions des entrées à confirmer par l'équipe

### Membre 3 — Sawti Pay (FinancialSummary)

| Champ | Définition proposée | Point ouvert |
|---|---|---|
| period_months | Nombre de mois calendaires entre la 1re et la dernière opération confirmée, minimum 1 | — |
| monthly_income_millimes | Σ INCOME confirmés (espèces + wallet) / period_months ; null si aucune opération | — |
| monthly_business_expenses_millimes | Σ EXPENSE professionnels / period_months | **La table `transactions` n'a pas de catégorie pro/perso.** Proposition : catégorie issue de l'intention IA, ou règle temporaire. Nécessite une migration si on la persiste. |
| monthly_personal_expenses_millimes | Σ EXPENSE personnels / period_months | Même question |
| existing_monthly_debt_millimes | Échéances de dettes déclarées ; **0 seulement si l'utilisateur déclare n'avoir aucune dette**, sinon null | Source de la donnée ? |
| savings_millimes | Solde wallet simulé, plus épargne déclarée le cas échéant | Inclure les espèces ? |
| income_stability | max(0, 1 − CV), où CV = écart-type / moyenne des revenus mensuels ; null si moins de 2 mois | — |
| payment_regularity | Part des mois de la période avec au moins une sortie enregistrée et aucun retard déclaré ; null si moins de 2 mois | Définition à valider |
| verified_transactions_ratio | opérations `VERIFIED` / opérations confirmées | — |
| transaction_count | Nombre d'opérations confirmées sur la période | — |

### Membre 2 — TrustCircle (TrustSummary)

- `evidence_confidence` : qualité documentaire des attestations, entre 0 et 1. Vaut **null** s'il
  n'y a aucune preuve. Ne doit pas croître mécaniquement avec le nombre de parrains.
- `anomaly_flags` : codes stables, par exemple `SELF_SPONSORSHIP`, `DUPLICATE_SPONSOR`,
  `UNUSUAL_CYCLE`, `INCONSISTENT_DATES`. TrustScore n'affiche que leur nombre, sans pénalité.

### Membre 4 — OrderFund (consommateur de ScoreResult)

- Lire `financial_score`, `data_confidence`, `available_monthly_cashflow_millimes`, `status` et
  `factors`.
- `status` vaut `SIMULATED` ou `INSUFFICIENT_DATA`. Si `financial_score` est null, afficher un
  avertissement et ne jamais inventer de valeur.
- Recopier les facteurs dont le nom commence par `W` dans `warnings`.
- Pour comparer le besoin à la capacité, `POST /api/scoring/simulate` avec
  `requested_funding_millimes`.

## 10. Exemple de référence : Baya (entrées mock)

| Caractéristique | Valeur | Tranche | Points | Contribution |
|---|---|---|---|---|
| A1 Marge | 850 / 2 200 DT = 38,6 % | 30–40 % | 19 / 24 | +7,0 |
| A2 Dettes | 0 % | aucune dette | 18 / 18 | +9,0 |
| B1 Stabilité | 82 % | 80–90 % | 16 / 20 | +6,0 |
| B2 Régularité | 90 % | ≥ 90 % | 20 / 20 | +10,0 |
| C1 Épargne | 650 / 1 350 = 0,48 mois | < 0,5 mois | 2 / 12 | −4,0 |
| D1 Historique | 6 mois, 24 opérations | 6–11 mois ; 24–47 opérations | 4 / 6 | +1,0 |
| **Score** | | | **79 / 100** | **bande B** |
| **Fiabilité** | 0,4×1 + 0,2×0,25 + 0,2×0,75 + 0,2×0,85 | | | **0,77 (élevée)** |

- **Orientation :** R1, revue standard.
- **Axes d'amélioration :** épargne de précaution (−10 points) et marge de trésorerie (−5 points).
- **Alerte :** W7 (entrées mock).
- **Exemple d'action :** passer à un mois d'épargne (1 350 DT) rapporte +5 points et donne un
  score de 84, en bande A.

`docs/DEMO_SCENARIO.md` (72/100, 78 %) décrit le mock. Le pitch doit utiliser les valeurs du
moteur réel.

## 11. Sources

- IFC (2026), *Cracking the Credit Code: Alternative Data and AI for Financial Inclusion* —
  https://www.ifc.org/content/dam/ifc/doc/2026/cracking-the-credit-code-alternative-data-and-ai-for-financial-inclusion-summary.pdf
- Banque mondiale / ICCR (2022), *Responsible Use of Technology in Credit Reporting* —
  https://openknowledge.worldbank.org/entities/publication/121c8dcd-6313-5612-b302-cd140d11ff41
- Banque mondiale / ICCR (2018), *Use of Alternative Data to Enhance Credit Reporting* —
  https://documents1.worldbank.org/curated/en/099456306092223565/pdf/P1664751f1dbc00a61b05214df08ab11ac3.pdf
- GPFI / Banque mondiale, *Data Protection and Privacy for Alternative Data* —
  https://www.gpfi.org/sites/default/files/documents/Data_Protection_and_Privacy_for_Alternative_Data_WBG.pdf
- McKinsey, *New credit-risk models for the unbanked* —
  https://www.mckinsey.com/capabilities/risk-and-resilience/our-insights/new-credit-risk-models-for-the-unbanked
- Bancarisation en Tunisie (36–38 %) — https://www.tunisienumerique.com/inclusion-financiere-en-tunisie-avancee-de-la-bancarisation/ ;
  https://www.tuniscope.com/article/444276/actualites/tunisie/compte-bancaire-102509
- Microfinance Tunisie (TEG 25,7 %) — https://fr.allafrica.com/stories/202506300322.html ;
  BCT, comité macroprudentiel 2025 — https://www.webmanagercenter.com/2025/10/09/553278/comite-macro-prudentiel-la-bct-salue-la-resilience-du-systeme-financier-tunisien-en-2025/
- Loi organique n° 2004-63 du 27 juillet 2004 portant sur la protection des données à caractère personnel (Tunisie).

## 13. Capacité de remboursement (`POST /api/scoring/affordability`, S5a)

Moteur `affordability-v1` (`backend/app/modules/scoring/affordability.py`). Il est distinct du
score. Il répond à une question précise : « ce montant, sur cette durée et à ce taux, est-il
absorbable par la trésorerie observée, aujourd'hui et en cas de choc ? »

| Étape | Règle |
|---|---|
| Mensualité | Annuité constante, taux / 12 par mois, arrondie au millime supérieur (jamais sous-estimée) |
| Taux par défaut | 25,7 % : TEG moyen de la microfinance tunisienne (hypothèse modifiable, jamais une offre) |
| Endettement après financement | (dettes existantes + mensualité) / revenu ≤ 40 % |
| Niveau | COMFORTABLE si mensualité ≤ 50 % de la trésorerie disponible ; TIGHT si ≤ 100 % ; UNAFFORDABLE sinon ou si endettement > 40 % ; UNKNOWN si une donnée manque |
| Stress test | Revenus −20 %, charges inchangées : la trésorerie doit encore couvrir la mensualité |
| Montant maximal indicatif | Plus grand capital dont la mensualité ≤ min(40 % × revenu − dettes ; 50 % × trésorerie) |
| Durée recommandée | Plus courte durée parmi 3, 6, 9, 12, 18, 24 et 36 mois respectant ces limites |

Baya, 1 200 DT sur 12 mois à 25,7 % : mensualité 114,462 DT, intérêts 173,544 DT, 13 % de la
trésorerie, endettement après financement 5 %, stress test réussi (trésorerie 410 DT), montant
maximal indicatif 4 456 DT, niveau COMFORTABLE.

## 12. Validation de l'équipe

| Membre | Sujet | Décision | Date |
|---|---|---|---|
| 1 — TrustScore | Critères, poids, seuils, bandes, alertes | Proposé | 2026-12-05 |
| 2 — TrustCircle | §9 evidence_confidence, codes d'anomalies | En attente | |
| 3 — Sawti Pay | §9 définitions FinancialSummary, catégorie pro/perso | En attente | |
| 4 — OrderFund | §9 consommation du score et des alertes | En attente | |
