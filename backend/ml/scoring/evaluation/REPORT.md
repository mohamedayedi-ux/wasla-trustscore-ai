# TrustScore — rapport de validation (S5c)

> **Données 100 % synthétiques.** Les métriques décrivent la simulation documentée dans
> `training/synthetic_data.py`, pas des emprunteurs réels. Elles servent à valider la
> méthode (pipeline, métriques, audit), jamais à affirmer une performance réelle.

Reproduire depuis `backend/` (dépendances `requirements-ai.txt`, inutiles à l'exécution de l'API) :

```bash
python ml/scoring/training/train_evaluate.py
```

Sorties : `evaluation/report.json` (toutes les valeurs) et `artifacts/logistic_challenger.json`
(coefficients du challenger, lisibles). Graine fixe `20261205`, 20 000 profils, 70/30
train/test stratifié.

## 1. Population simulée

- Micro-entrepreneurs informels de 4 secteurs : artisanat, commerce, agriculture et services.
  Revenu médian simulé : 1 500 DT par mois.
- Le défaut à 12 mois (13,4 %) dépend **uniquement** du comportement financier réel :
  marge, dettes, stabilité, régularité, épargne et historique.
- **Biais d'inclusion simulé.** Les femmes et les profils ruraux ont moins d'opérations
  vérifiées : 22 % contre 32 %. Leur risque réel est en revanche identique (13,3 % contre
  13,5 %).
- **Manipulation simulée.** 15 % de déclarants gonflent le revenu déclaré (× 1,1 à 1,5) et
  sous-déclarent leurs dépenses.
- 8 % de valeurs manquantes sur les champs optionnels.

> Les sections 2 à 5 documentent la **v1.2** (avant décision). Les résultats du moteur actuel
> **v1.3** figurent en section 7, et ceux de la grille **v2.0** (moteur actuel) en section 8.

## 2. Résultats v1.2 (jeu de test, 6 000 profils)

| Modèle | AUC | Gini | KS | Brier |
|---|---|---|---|---|
| **rules-v1.2** (moteur en production, poids manuels) | 0,896 | 0,792 | 0,639 | 0,076 (après étalonnage isotonique) |
| Régression logistique (7 sous-scores + indicateurs de manque) | 0,926 | 0,851 | 0,698 | 0,065 |
| XGBoost monotone (mêmes entrées) | 0,927 | 0,855 | 0,696 | 0,065 |

- La grille manuelle classe déjà bien les profils. Les modèles appris gagnent environ
  3 points d'AUC.
- La contrainte monotone de XGBoost garantit qu'améliorer un critère ne dégrade jamais le
  risque, ce qui préserve l'explicabilité.
- Couverture : 99,7 % des profils de test reçoivent un score. Stabilité train/test :
  PSI = 0,002, très stable.
- L'étalonnage par déciles est publié dans `report.json`. Le score étalonné reste un
  exercice : `estimated_default_probability` reste `null` dans l'API.

## 3. Importance des critères

| Critère | Poids manuel | Poids appris (logistique) | SHAP XGBoost (rang) |
|---|---|---|---|
| Régularité des paiements | 18 | 38,0 | 1 |
| Marge de trésorerie | 22 | 13,9 | 2 |
| Poids des dettes | 16 | 13,9 | 3 |
| Épargne | 10 | 16,3 | 4 |
| Stabilité des revenus | 18 | 15,8 | 5 |
| Historique | 6 | 2,2 | 6 |
| Opérations vérifiées | 10 | 0,0 | 7 (quasi nul) |

Le classement est cohérent avec la grille, sauf pour les opérations vérifiées. Ce résultat
est attendu ici, car la simulation ne rend pas la vérification prédictive du défaut. Il
reste à confirmer sur des données réelles.

## 4. Audit d'équité (genre et région ne sont jamais des variables)

| Groupe | Défaut observé | Score moyen | Taux favorable (≥ 60) | AUC |
|---|---|---|---|---|
| Femmes | 13,3 % | 59,4 | 50,6 % | 0,885 |
| Hommes | 13,5 % | 60,5 | 53,3 % | 0,904 |
| Rural | 12,9 % | 59,6 | 51,7 % | 0,886 |
| Urbain | 13,7 % | 60,2 | 52,3 % | 0,901 |

- Le ratio d'impact disparate est de 0,948 pour le genre et 0,989 pour la région. Les deux
  dépassent le seuil des 4/5 (0,8).
- À risque égal, les femmes ont pourtant 1,1 point de moins en moyenne. Cet écart est une
  **discrimination indirecte** : il passe par la part d'opérations vérifiées.

## 5. Ablation des règles liées à la preuve

| Variante | AUC | Écart H−F | Impact disparate genre | Prime des fraudeurs* |
|---|---|---|---|---|
| Actuelle (décote 80 % + critère vérifié) | 0,896 | +1,09 | 0,948 | +8,1 |
| Sans décote du revenu | 0,909 | +0,59 | 0,985 | +6,9 |
| Sans critère « opérations vérifiées » | 0,898 | +0,08 | 0,993 | +9,1 |
| Ni l'un ni l'autre | 0,909 | −0,47 | 0,969 | +7,8 |

\* Score moyen des déclarants qui gonflent leurs revenus, moins le score moyen de la population.

Lecture :
- Dans ce monde simulé, la décote uniforme de 80 % **réduit la précision et pèse
  davantage sur les femmes et les profils ruraux**.
- Elle ne cible pas mieux les fraudeurs, car elle touche tous les profils peu vérifiés,
  honnêtes compris.
- La lutte anti-fraude passe mieux par des signaux ciblés : alertes W8–W10, fiabilité des
  données, vérification humaine.

**Décision prise par le responsable du module (2026-12-05) : la preuve va à la fiabilité.**
La décote est retirée, et le critère « opérations vérifiées » quitte le score pour ne compter
que dans la fiabilité. Voir la section 7.

## 7. Moteur actuel rules-v1.3 (après décision)

| Modèle | AUC | Gini | KS | Brier |
|---|---|---|---|---|
| **rules-v1.3** (6 critères, poids manuels) | **0,914** | 0,828 | 0,663 | 0,067 (étalonnage isotonique) |
| Régression logistique | 0,929 | 0,857 | 0,700 | 0,063 |
| XGBoost monotone | 0,930 | 0,860 | 0,700 | 0,063 |

| Groupe | Défaut observé | Score moyen | Taux favorable (≥ 60) | AUC |
|---|---|---|---|---|
| Femmes | 13,3 % | 67,5 | 72,4 % | 0,906 |
| Hommes | 13,5 % | 67,0 | 69,8 % | 0,921 |
| Rural | 12,9 % | 67,6 | 71,6 % | 0,907 |
| Urbain | 13,7 % | 67,0 | 70,6 % | 0,918 |

- Impact disparate : 0,964 pour le genre et 0,986 pour la région. L'écart moyen H−F vaut
  −0,55 point et reste cohérent avec un risque réel identique.
- La grille manuelle se rapproche des modèles appris : 1,6 point d'AUC d'écart contre 3
  auparavant.
- PSI train/test : 0,0015.
- La couverture passe à 98,1 % : avec 6 critères, le seuil de 4 signaux disponibles exclut
  davantage de profils incomplets.
- Les fraudeurs simulés gardent une prime d'environ 8 points dans toutes les variantes.
  Aucune règle de score ne les isole. Il faut des contrôles dédiés : alertes W8–W10, données
  wallet vérifiées et revue humaine.

## 8. Moteur actuel grid-v2.0 : grille experte par tranches, et grille statistique

| Modèle | AUC | Gini | KS | Brier |
|---|---|---|---|---|
| **grid-v2.0** (experte, par tranches) | **0,922** | 0,844 | 0,688 | 0,066 (isotonique) |
| Grille statistique (WoE, IV ≥ 0,02, logistique, PDO 20, 600 pts pour une cote de 50:1) | 0,918 | 0,836 | 0,684 | — |
| Régression logistique (sous-scores) | 0,927 | 0,854 | 0,694 | 0,064 |
| XGBoost monotone | 0,928 | 0,855 | 0,702 | 0,064 |

**Valeur d'information (IV) par caractéristique**, d'après les seuils de Siddiqi :

| Caractéristique | IV | Lecture |
|---|---|---|
| Marge de trésorerie | 1,89 | Supérieure à 0,5 : « suspecte ». Attendu ici, car le défaut synthétique est généré à partir de cette variable. À revérifier sur données réelles. |
| Régularité des paiements | 1,58 | Idem |
| Poids des dettes | 1,03 | Idem |
| Épargne | 0,52 | Forte |
| Stabilité des revenus | 0,056 | Faible |
| Historique (mois / opérations) | 0,009 / 0,008 | Inférieure à 0,02 : écartée de la grille statistique |

**Lecture :**
- Les tranches expertes classent légèrement mieux que la v1.3 linéaire (0,922 contre 0,914). Les
  modèles appris restent un peu meilleurs.
- La grille statistique atteint presque la grille experte avec 5 caractéristiques seulement. C'est
  la méthode à réentraîner sur les défauts réels de l'établissement partenaire.
- Le faible IV de l'historique est un artefact de la simulation : la variable y pèse peu dans le
  défaut. Elle reste dans la grille experte, avec 6 points, par prudence.
- **Équité :**
  - genre : impact disparate de 0,984 (femmes 65,4, hommes 64,8, à risque égal) ;
  - région : impact disparate de 0,980.
- PSI = 0,0008. Couverture : 98,1 %.

## 9. Backtest saisonnier v3 (E10)

Script : `training/seasonal_backtest.py` → `evaluation/seasonal_report.json`. Population de
3 000 profils synthétiques. Prêt de 1,5 mois de revenu sur 12 mois à 25,7 %, octroyé le 15 avril
2026.

**Question :** parmi les prêts que le **modèle annuel** juge confortables (annuité ≤ 50 % du
disponible moyen), combien tombent **au moins un mois** où l'échéance fixe dépasse la trésorerie
réelle du mois ?

| Profil (calendrier v3) | Confortables selon le modèle annuel | Pris au piège au moins un mois | Récupérés par l'échéancier saisonnier |
|---|---|---|---|
| Artisanat / tourisme | 1 540 | **65 %** | 95 % |
| Oléiculture | 1 540 | **83 %** | 27 % |
| Santé | 1 540 | 37 % | 75 % |
| Commerce habillement | 1 540 | 9 % | 53 % (mensualité fixe : saisonnalité trop faible, voir §10) |
| Élevage ovin | 1 540 | **92 %** | 34 % |
| Salarié | 1 540 | 0 % | — |

**Lecture :**
- Le modèle annuel déclare « confortables » des prêts qui, pour les métiers saisonniers, laissent
  un ou plusieurs mois sans trésorerie suffisante. C'est la loi 1 de la conception : le défaut
  survient un mois donné.
- L'échéancier saisonnier couvre la majorité de ces cas (95 % pour l'artisanat).
- Pour les métiers très concentrés (olives, élevage), le moteur les signale. L'agent doit réduire
  le montant ou allonger la durée.
- Pour un salarié au revenu plat, aucun écart : c'est le contrôle de cohérence attendu.
- Les coefficients saisonniers sont des hypothèses (CONCEPTION §6.3). Le **sens** de l'effet est
  robuste, les pourcentages exacts dépendent de la calibration.

## 10. Panel mensuel 2024–2026, validation hors période et suivi

Script : `training/monthly_panel.py` → `evaluation/seasonal_panel_report.json`. **Données
synthétiques**, ancrées sur des références tunisiennes :
- dates officielles de l'hégire 2024–2026 (Mufti) ;
- inflation INS (7,0 % en 2024, 5,3 % en 2025) ;
- coût du mouton et de la rentrée.

**Panel :** 7 profils × 700 clients × 36 mois.
- **Défaut mensuel :** impayé ≥ 30 jours (PAR30).
- **Comportements simulés :** lissage de la consommation, épargne avant les grosses dépenses,
  transferts familiaux pour les étudiants (comptés dans la trésorerie, jamais dans le score).
- **Charges :** 70 % de charges variables.
- **Cohortes :** observation 2024 → prêt 2025 (entraînement), observation 2025 → prêt 2026
  (test hors période).

### 10.1 Échéance fixe ou échéancier v3, sur le portefeuille orienté favorablement (bande A/B, fiabilité non faible)

| Profil | Part orientée favorablement | Défaut, échéance fixe | Défaut, échéancier v3 | Baisse |
|---|---|---|---|---|
| Artisanat / tourisme | 60 % | 16,4 % | **10,3 %** | **−37 %** |
| Oléiculture | 51 % | 12,0 % | **7,9 %** | **−34 %** |
| Santé | 67 % | 9,4 % | 7,7 % | −18 % |
| Élevage ovin | 48 % | 1,9 % | 1,6 % | −15 % |
| Salarié (mois chargés : mouton, rentrée) | 94 % | 11,5 % | 10,2 % | −11 % |
| Commerce habillement | 72 % | 8,9 % | 8,9 % | 0 % (mensualité fixe) |
| Étudiant | 62 % | 1,3 % | 1,3 % | 0 % |

**Règle produit déduite du panel :** l'échéancier saisonnier ne s'applique **que** si le profil
l'autorise et si la capacité varie réellement (coefficient de variation ≥ 0,40). Sans cette règle,
l'habillement, à saisonnalité faible, perdait 5 %. Avec elle, aucun profil n'est dégradé.

Sur l'ensemble de la population, sans sélection, les taux sont plus élevés (de 5 à 48 %), car le
panel prête à tous les clients. Seul le portefeuille sélectionné est comparable à une pratique
réelle.

### 10.2 Stabilité brute ou corrigée de la saisonnalité

| Mesure | AUC (défaut avec l'échéancier v3) | Score moyen : saisonniers / revenu plat |
|---|---|---|
| Stabilité brute (1 − CV) | 0,893 | 56,9 / 67,4 (écart de 10,5 points) |
| **Stabilité corrigée de la saisonnalité** | **0,904** | 63,9 / 70,2 (écart de 6,4 points) |

Étalonnage par groupe, dans la bande 70–80 :
- avec la stabilité brute, les profils saisonniers font défaut à 2,7 % contre 17,6 % pour les
  profils plats. Ils sont donc **sous-notés** ;
- avec la stabilité corrigée, les taux passent à 5,4 % contre 11,4 % : l'écart est divisé par
  deux.

Dans la bande 60–70, la correction surnote légèrement les profils saisonniers (23,1 % contre
11,1 %).

**Étude du poids de mélange** (stabilité = brute + poids × (saisonnière − brute)) :

| Poids | AUC | Écart de défaut saisonniers / plats, bandes ≥ 60 (pondéré) |
|---|---|---|
| 0 (brute) | 0,889 | 6,0 points |
| 0,25 | 0,890 | 6,8 points |
| 0,5 | 0,891 | 6,4 points |
| 0,75 | 0,895 | 6,1 points |
| **1,0 (saisonnière)** | **0,899** | **5,2 points** |

Le poids 1,0 est retenu : sur l'ensemble des bandes, il est meilleur sur les deux critères. Un
étalonnage par groupe de profils reste à faire sur données réelles.

### 10.3 Le système sait se calibrer à partir des données

- **Coefficients saisonniers ré-estimés** à partir des séries (rapport à la moyenne mobile centrée
  2×12, méthode classique de désaisonnalisation). L'écart absolu moyen avec la configuration est
  de 0,011 pour l'artisanat, 0,017 pour l'oléiculture, 0,014 pour la santé et 0,039 pour
  l'habillement.
- **Effet du Ramadan sur les dépenses des ménages**, estimé par régression : ×1,173. La valeur
  attendue est ×1,177, car le Ramadan (×1,10) chevauche la préparation de l'Aïd el-Fitr (×1,10 sur
  21 jours).

Ces résultats montrent que la méthode retrouve les paramètres. Avec les séries réelles de
l'établissement, la même procédure remplacera les hypothèses.

### 10.4 Validation hors période et suivi

- **AUC hors période** (entraînement sur la cohorte 2025, test sur la cohorte 2026) : grille
  experte **0,904** ; régression logistique sur les sous-scores **0,939**.
- **Stabilité entre cohortes** : PSI du score 0,006 ; CSI de la marge 0,002 et de la stabilité
  0,001. Niveau **STABLE** (seuils 0,10 et 0,25). Outil : `ml/scoring/monitoring.py`.

## 11. Pipeline de recalibrage sur données réelles (démonstration synthétique)

Script : `training/recalibrate.py --input export.csv`. Ici lancé avec `--synthetic` sur le panel.
Sorties : `evaluation/recalibration_report.json` et `artifacts/candidate_config.json`.

**Étapes du pipeline :**
1. contrôle de qualité ;
2. découpage hors période par cohorte ;
3. grille experte et grille statistique WoE ;
4. probabilité de défaut par bande, avec intervalle de Wilson à 95 % ;
5. contrôle d'étalonnage ;
6. PSI ;
7. équité ;
8. écart par groupe de profils ;
9. ré-estimation des coefficients saisonniers ;
10. **décision GO / NO-GO selon des seuils**.

| Seuil d'acceptation | Valeur requise | Panel synthétique |
|---|---|---|
| Lignes / défauts | ≥ 1 000 / ≥ 100 | 9 800 / 2 656 ✓ |
| Découpage hors période | ≥ 2 cohortes | 2025 → 2026 ✓ |
| Gini hors période (grille experte) | ≥ 0,40 | 0,804 ✓ |
| PSI entraînement / test | < 0,10 | 0,006 ✓ |
| Étalonnage par bande | écart ≤ max(2 points, 20 % relatif) | A 1,8 → 2,0 % ; B 11,2 → 12,7 % ; C 50,5 → 48,7 % ; D 90,9 → 91,1 % ✓ |
| Écart de défaut saisonniers / plats | ≤ 5 points | 4,7 points ✓ |
| Impact disparate (si genre ou région fournis) | ≥ 0,80 | non fourni dans le panel |

- Coefficients saisonniers ré-estimés, comparés au calendrier complet de l'année (base + hégire) :
  écart absolu moyen de 0,001 à 0,036 selon le profil.
- **Décision sur le panel : GO, pour la démonstration uniquement.** La proposition
  (`candidate_config.json`) n'est **jamais appliquée automatiquement**. Le comité valide, puis
  renseigne `pd_by_band` et `pd_validated: true` dans la configuration. Le moteur remplit alors
  `estimated_default_probability`, qui reste vide aujourd'hui.

## 6. Limites

- Les données sont simulées, avec des hypothèses choisies par l'équipe. Les conclusions
  dépendent de ces hypothèses.
- Aucune donnée de remboursement réelle n'a été utilisée. Aucune validation externe,
  aucun backtesting temporel.
- Avant tout usage par un établissement partenaire :
  - réentraîner sur l'historique réel ;
  - faire valider le modèle de façon indépendante ;
  - suivre le PSI chaque mois ;
  - refaire l'audit d'équité à chaque version ;
  - respecter le cadre BCT et la loi 2004-63.
