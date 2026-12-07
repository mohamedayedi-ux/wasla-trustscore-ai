# Fiche modèle — TrustScore AI

| Élément | Valeur |
|---|---|
| Nom | TrustScore AI — score financier alternatif explicable |
| Version | `grid-v2.0-expert-unvalidated` (score, inchangé) · `affordability-v1` (capacité annuelle) · `seasonal-config-2026.1` (capacité saisonnière v3) |
| Propriétaire | Membre 1, équipe FINBRIDGE AI (hackathon FinAll) |
| Statut | **Prototype non validé**. Démonstration sur données fictives. Aucune décision automatique. |
| Code | `backend/app/modules/scoring/` · validation hors ligne `backend/ml/scoring/` |
| Critères détaillés | [SCORING_CRITERIA.md](SCORING_CRITERIA.md) · Validation : [evaluation/REPORT.md](evaluation/REPORT.md) |

## 1. Usage prévu

- **Pour qui :** micro-entrepreneurs informels sans historique bancaire, utilisateurs d'un
  wallet ou d'un établissement de paiement, par exemple des artisanes, commerçants ou agriculteurs.
- **Pour quoi :** documenter un profil financier de manière lisible, à partir des opérations
  du wallet et du journal déclaratif, et préparer un dossier de financement examiné par un
  humain (module OrderFund puis partenaire).
- **Utilisateurs :** le client lui-même, qui voit son score, ses facteurs et ses alertes, et
  l'agent du partenaire financier.

## 2. Hors périmètre (usages interdits)

- Accorder ou refuser un crédit automatiquement.
- Fixer un taux ou un plafond sans revue humaine.
- Présenter le score comme une probabilité de défaut : `estimated_default_probability` reste
  `null`.
- Noter une personne sur sa popularité, son réseau, son genre, son âge ou sa région.
- Tout usage sur des personnes réelles avant la validation décrite en §9.

## 3. Entrées

| Source | Contrat | Utilisation |
|---|---|---|
| Sawti Pay (wallet + journal) | `FinancialSummary` | Les 6 critères du score, la capacité et une partie de la fiabilité |
| TrustCircle | `TrustSummary` | La fiabilité (`evidence_confidence`) et l'alerte W5. **Jamais le score.** |
| Profil d'activité | `BusinessProfile.sector` | La couverture de la fiabilité seulement |

Règles :
- Montants en millimes entiers.
- Une valeur `null` signifie inconnue : elle n'est jamais remplacée par zéro.
- Les entrées mock sont signalées par `is_mock` et par l'alerte W7.

## 4. Sorties

- **`ScoreResult`** (contrat partagé), qui contient :
  - le score de 0 à 100 ou `null`, et la fiabilité de 0 à 1 ;
  - la trésorerie disponible ;
  - les facteurs dans cet ordre : synthèse (bande A–D), critères triés par contribution,
    preuves, alertes W1–W10 ;
  - le statut : `SIMULATED` ou `INSUFFICIENT_DATA`.
- **`AffordabilityResult`** (propre au module) : mensualité, endettement après crédit, stress
  test, montant maximal indicatif et niveau.

## 5. Logique

- **Grille experte par tranches** sur 6 caractéristiques (maximum de points) : marge 24,
  dettes 18, épargne 12, stabilité 20, régularité 20, historique 6.
- `Score = 100 × points ÷ points possibles` des caractéristiques disponibles.
- Les codes motifs donnent les deux plus grands écarts au maximum.
- L'orientation de revue R1–R3 combine bande, fiabilité et alertes.
- Méthode : METHODOLOGIE.md. Tranches : SCORING_CRITERIA.md §3 à §7.
- **Chemin de recalibrage :** une grille statistique (découpage WoE, IV, régression
  logistique, PDO 20) est déjà implémentée hors ligne, prête pour les défauts réels de l'établissement partenaire.

## 6. Performance (données synthétiques uniquement)

| Mesure | grid-v2.0 (expert) | Grille statistique WoE/PDO | XGBoost monotone (challenger) |
|---|---|---|
| AUC / Gini / KS | 0,922 / 0,844 / 0,688 | 0,918 / 0,836 / 0,684 | 0,928 / 0,855 / 0,702 |
| Brier (après étalonnage) | 0,066 | — | 0,064 |
| PSI train/test | 0,0008 | — | — |

Ces valeurs décrivent une population simulée (`training/synthetic_data.py`). **Elles ne prouvent
rien sur des emprunteurs réels.**

Panel mensuel 2024–2026 (REPORT §10) :
- AUC hors période de la grille experte : 0,904 ;
- PSI entre cohortes : 0,006 ;
- défaut du portefeuille orienté favorablement, avec l'échéancier saisonnier : −37 % pour les
  artisans, −34 % pour les oléiculteurs.

## 7. Équité

- Le genre et la région ne sont jamais des variables. Ils servent seulement à l'audit.
- v2.0 :
  - impact disparate de 0,984 pour le genre et 0,980 pour la région (seuil 0,8) ;
  - écart moyen hommes − femmes de −0,61 point à risque égal.
- La v1.2 pénalisait indirectement les femmes et les profils ruraux par la part d'opérations
  vérifiées. Ce critère a été retiré du score (REPORT §5 et §7).
- L'audit doit être refait à chaque version et sur les données réelles.

## 8. Supervision humaine et recours

1. Le client voit son score, chaque facteur avec ses points, et les alertes.
2. Il peut **corriger ses données** (journal Sawti Pay), **ajouter des preuves** (TrustCircle)
   et **demander un recalcul** (`POST /api/scoring/predict`).
3. Toute décision de financement est prise par un agent du partenaire.
   - Les alertes W1–W10 orientent la revue, sans rejet automatique.
   - L'agent peut passer outre le score et doit motiver sa décision. Le taux de dérogation
     est suivi (§10).
4. En cas de refus réel, le motif communiqué au client s'appuie sur les facteurs négatifs les
   plus importants, avec des actions concrètes : épargne, régularité, preuves.

## 9. Conditions avant production chez un établissement partenaire

| Étape | Exigence |
|---|---|
| Données | Au moins 12 mois d'historique wallet et de résultats de remboursement réels, sur un échantillon représentatif. Repère usuel : quelques centaines de défauts observés au minimum. |
| Ré-estimation | Poids ré-appris (logistique ou XGBoost monotone), en gardant les contraintes de signe et l'explicabilité par facteur |
| Validation | Échantillon hors temps (backtesting), étalonnage de la probabilité de défaut, validation indépendante de l'équipe de développement |
| Équité | Audit par genre, région et âge sur données réelles, avec un ratio d'impact disparate ≥ 0,8 et une analyse des écarts à risque égal |
| Anti-fraude | Recoupement des revenus déclarés avec les flux wallet vérifiés, contrôles de vélocité et de doublons, contrôles W8–W10 calibrés |
| Conformité | Cadre BCT applicable (dont la Centrale des risques), KYC et lutte anti-blanchiment, consentement explicite et finalité déterminée (loi organique 2004-63, INPDP) |
| Gouvernance | Comité de validation, versionnage, journal des décisions, plan de retour arrière |
| **Outil** | `python ml/scoring/training/recalibrate.py --input export.csv` : seuils d'acceptation chiffrés et décision GO / NO-GO ; la probabilité de défaut n'est activée qu'après validation du comité (`pd_validated`) |

## 10. Suivi en production

| Indicateur | Fréquence | Seuil d'action |
|---|---|---|
| PSI de la distribution des scores (outil : `ml/scoring/monitoring.py`) | Mensuelle | ≥ 0,10 : analyse ; ≥ 0,25 : revalidation |
| AUC ou Gini sur les cohortes mûres | Trimestrielle | Baisse de plus de 5 points de Gini |
| Étalonnage (défaut observé / prévu par bande) | Trimestrielle | Écart de plus de 20 % relatif |
| Taux d'alertes W1–W10 et taux `INSUFFICIENT_DATA` | Mensuelle | Variation de plus de 50 % |
| Taux de dérogation des agents | Mensuelle | Plus de 20 % : revoir les critères |
| PSI du score et CSI de la fiabilité à partir des scores enregistrés (`python -m app.modules.scoring.monitor --reference AAAA-MM --recent AAAA-MM`, code de sortie 2 si revalidation) | Mensuelle | ≥ 0,10 : analyse ; ≥ 0,25 : revalidation |
| Recalcul de tous les scores (`python -m app.modules.scoring.refresh`) | Mensuelle, et après chaque annonce de l'hégire ou recalibrage | Tout échec est signalé (code de sortie 1) |
| Impact disparate (genre, région) | À chaque version et chaque trimestre | < 0,8 : blocage de la version |

## 11. Protection des données

- **Minimisation :** seuls les agrégats `FinancialSummary` et `TrustSummary` sont lus, aucune
  transaction brute.
- Pas de clé IA côté client. Pas de journalisation des montants ni des identités.
- **Conservation :** chaque score est historisé avec sa version
  (`financial_scores`, `score_explanations`). La durée de conservation est à fixer avec le
  délégué à la protection des données.
- **Droits :** le client peut accéder à son score et à ses facteurs, et faire rectifier ses
  données.

## 12. Historique des versions

| Version | Date | Changement |
|---|---|---|
| rules-v1 | 2026-12-05 | Moteur P0 : 7 critères, fiabilité séparée, persistance |
| rules-v1.1 | 2026-12-05 | Bandes A–D, synthèse, alertes W1–W7, gateway en lecture seule |
| rules-v1.2 | 2026-12-05 | Décote de 80 % sur le revenu déclaré, alertes de cohérence W8–W10 |
| rules-v1.3 | 2026-12-05 | La preuve va à la fiabilité : critère « vérifiées » et décote retirés du score, poids remis à l'échelle sur 100 |
| grid-v2.0 | 2026-12-05 | Grille experte par tranches (méthodologie CGAP/Siddiqi), codes motifs, orientation de revue R1–R3, grille statistique WoE/IV/PDO hors ligne |
| v3 saisonnier | 2026-12-05 | Profils, calendriers revenus/dépenses (Σ = 12), couche hégire, capacité DSCR mensuelle, échéancier saisonnier, moteur d'événements, produits adaptés, échelle, alertes W11–W16, vues client/agent. Le score est inchangé. |
| affordability-v1 | 2026-12-05 | Capacité de remboursement : annuité, endettement après crédit, stress test, montant maximal |

## 13. Capacité saisonnière (v3)

Les blocs C1 à C11 de [CONCEPTION.md](CONCEPTION.md) sont implémentés. Le score de profil reste
stable (approche « through-the-cycle ») et la capacité est calculée mois par mois.

Sur données synthétiques (REPORT §9), le modèle annuel laisse un mois ou plus sans couverture pour
65 % des artisans, 83 % des oléiculteurs et 92 % des éleveurs qu'il juge « confortables ».
L'échéancier saisonnier couvre 95 % des cas pour l'artisanat.
